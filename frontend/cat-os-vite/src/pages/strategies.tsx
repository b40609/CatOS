import { createFileRoute, Link } from "@tanstack/react-router";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, Cpu, Layers, Lock, Play, Radio } from "lucide-react";
import { AppShell, PageHead, Panel } from "@/components/catos/shell";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { DemoInstancePanel } from "@/components/catos/demo-instance-panel";
import { MyStrategiesSection } from "@/components/catos/my-strategies-section";
import { LightweightAreaChart } from "@/components/catos/lightweight-svg-charts";
import { useInstances, useSingleBot } from "@/state/instancesStore";
import { ReplayPanel } from "@/components/catos/replay-panel";
import { RiskCalculatorPanel } from "@/components/catos/risk-calculator-panel";
import { BOT_STATE_LABEL } from "@/components/catos/v0-bot-table";
import { useCatStore } from "@/state/catStore";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { StateAdapter } from "@/state/stateAdapter";
import { fetchDemoBotDeployable, getCachedDemoBotDeployable } from "@/adapters/demo-bot-api-adapter";

const LazyDemoDeployDrawer = lazy(() =>
  import("@/components/catos/demo-deploy-drawer").then((m) => ({ default: m.DemoDeployDrawer })),
);
const LazyDemoBotContent = lazy(() =>
  import("@/pages/demo-bot").then((m) => ({ default: m.DemoBotContent })),
);
const LazyBotsContent = lazy(() =>
  import("@/pages/bots").then((m) => ({ default: m.BotsContent })),
);
import { researchApi, type ResearchStrategyMeta } from "@/adapters/research-api-adapter";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { getShowcaseBacktestBundle } from "@/adapters/showcase-fixtures";
import type { DemoBotDeployableDTO, RegisteredStrategyDTO } from "@/contracts";
import { formatDecimal, formatTimeframe, shortId, toPlotNumber } from "@/lib/format";
import {
  filterResearchCatalog,
  paramLabel,
  paramSpecs,
  strategyArchetype,
  type ResearchOriginFilter,
} from "@/lib/research-strategies";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/strategies")({
  head: () => ({
    meta: [
      { title: "策略中心 — catOS 量化策略庫" },
      {
        name: "description",
        content: "catOS 策略中心：manifest 登錄策略的版本、預設參數、製品雜湊與綁定實例，以及本次模擬 run 的權益。",
      },
      { property: "og:title", content: "策略中心 — catOS 量化策略庫" },
      {
        property: "og:description",
        content: "檢視登錄策略的版本、參數、製品驗證與綁定實例。",
      },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary_large_image" },
    ],
  }),
  component: StrategyCenter,
});

const keyOf = (s: RegisteredStrategyDTO) => `${s.strategy_id}@${s.version}`;

const APPROVAL_LABEL: Record<string, string> = { approved: "已核准", pending: "待核准", revoked: "已撤銷" };

function Row({ label, value, title }: { label: string; value: string; title?: string }) {
  return (
    <div className="flex items-start justify-between gap-3 border-b border-border/60 py-1.5 text-xs last:border-0">
      <dt className="num shrink-0 text-muted-foreground">{label}</dt>
      <V2Tooltip label={title ?? ""} disabled={!title} side="top">
        <dd className="num min-w-0 break-all text-right text-primary">{value}</dd>
      </V2Tooltip>
    </div>
  );
}

/** 主從版面的「主」：一列一個策略（取代每個策略一張大卡），選中列用左側色條標示。 */
function StrategyListItem({
  s,
  boundCount,
  active,
  onSelect,
}: {
  s: RegisteredStrategyDTO;
  boundCount: number;
  active: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={active}
      className={cn(
        "relative w-full cursor-pointer px-4 py-3 text-left transition-colors",
        active ? "bg-white/[0.04]" : "hover:bg-white/[0.025]",
      )}
    >
      {active && <span className="absolute inset-y-0 left-0 w-0.5 bg-primary" />}
      <span className="flex items-start justify-between gap-3">
        <span className="min-w-0">
          <span className={cn("block text-t4 font-semibold", active ? "text-primary" : "text-foreground")}>{s.name}</span>
          <span className="mt-0.5 block break-all font-mono text-t1 text-muted-foreground">{s.version}</span>
        </span>
        <span
          className={cn(
            "shrink-0 rounded border px-1.5 py-0.5 text-t1 font-semibold",
            s.approval_state === "approved" ? "border-up/40 text-up" : "border-warn/40 text-warn",
          )}
        >
          {APPROVAL_LABEL[s.approval_state] ?? s.approval_state}
        </span>
      </span>
      {s.description && <span className="mt-1.5 block line-clamp-2 text-t2 text-muted-foreground">{s.description}</span>}
      <span className="mt-1.5 block font-mono text-t1 text-muted-foreground">
        預熱 {s.defaults.warmup_bars} 根 · 參數 {Object.keys(s.defaults.parameters).length} 個 · 綁定 Bot {boundCount}
      </span>
    </button>
  );
}

export type StrategyHubTab = "catalog" | "demo" | "local";

export function normalizeStrategyHubTab(input?: string | null): StrategyHubTab {
  if (input === "demo" || input === "local") return input;
  return "catalog";
}

export const STRATEGY_TABS: { id: StrategyHubTab; label: string; icon: typeof Layers }[] = [
  { id: "catalog", label: "策略庫", icon: Layers },
  { id: "demo", label: "OKX 模擬盤", icon: Radio },
  { id: "local", label: "本機模擬盤", icon: Cpu },
];

export function StrategyCenter({ initialTab }: { initialTab?: StrategyHubTab | string } = {}) {
  const envMode = useV2WorkspaceStore((s) => s.envMode);
  const setEnvMode = useV2WorkspaceStore((s) => s.setEnvMode);
  const pendingStrategyTab = useV2WorkspaceStore((s) => s.pendingStrategyTab);
  const setPendingStrategyTab = useV2WorkspaceStore((s) => s.setPendingStrategyTab);
  const [tab, setTab] = useState<StrategyHubTab>(() => {
    if (pendingStrategyTab) return normalizeStrategyHubTab(pendingStrategyTab);
    if (initialTab !== undefined) return normalizeStrategyHubTab(initialTab);
    return envMode === "local" ? "local" : "catalog";
  });
  const prevEnvRef = useRef(envMode);
  useEffect(() => {
    if (pendingStrategyTab) {
      setTab(normalizeStrategyHubTab(pendingStrategyTab));
      setPendingStrategyTab(null);
      return;
    }
    if (initialTab !== undefined) {
      setTab(normalizeStrategyHubTab(initialTab));
    }
  }, [initialTab, pendingStrategyTab, setPendingStrategyTab]);
  // 頂欄環境切換即時聯動：在策略頁切換 虛擬 ↔ OKX 模擬 時自動對應分頁
  useEffect(() => {
    const prev = prevEnvRef.current;
    prevEnvRef.current = envMode;
    if (prev === envMode) return;
    if (envMode === "local") {
      setTab("local");
    } else if (envMode === "demo") {
      setTab((curr) => (curr === "local" ? "catalog" : curr));
    }
  }, [envMode]);
  const instances = useInstances(15000);
  const singleBot = useSingleBot();
  const strategies = useCatStore((s) => s.strategies);
  const bots = useCatStore((s) => s.bots);
  const events = useCatStore((s) => s.events);
  const connection = useCatStore((s) => s.connection);
  const { enabled: showcaseEnabled } = useShowcaseMode();
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [researchStrategies, setResearchStrategies] = useState<ResearchStrategyMeta[]>(() =>
    showcaseEnabled ? getShowcaseBacktestBundle().catalog.strategies : (researchApi.getCachedCatalog()?.strategies ?? []),
  );
  const [catalogLoading, setCatalogLoading] = useState(() => !showcaseEnabled && !researchApi.getCachedCatalog());
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [originFilter, setOriginFilter] = useState<ResearchOriginFilter>("all");
  const [deployable, setDeployable] = useState<DemoBotDeployableDTO | null>(() =>
    showcaseEnabled ? null : (getCachedDemoBotDeployable() ?? null),
  );
  const [deployDrawerStrategy, setDeployDrawerStrategy] = useState<string | null>(null);
  const [deployDrawerOpen, setDeployDrawerOpen] = useState(false);

  const reloadDeployable = useCallback(() => {
    if (showcaseEnabled) {
      setDeployable(null);
      return;
    }
    void fetchDemoBotDeployable().then((res) => {
      if (res.ok) setDeployable(res.data);
    });
  }, [showcaseEnabled]);

  useEffect(() => {
    if (showcaseEnabled) {
      setDeployable(null);
      return;
    }
    const controller = new AbortController();
    void fetchDemoBotDeployable(controller.signal).then((res) => {
      if (!controller.signal.aborted && res.ok) setDeployable(res.data);
    });
    return () => controller.abort();
  }, [showcaseEnabled]);

  const deployableById = useMemo(
    () => new Map((deployable?.strategies ?? []).map((s) => [s.strategy_id, s])),
    [deployable],
  );

  useEffect(() => {
    if (showcaseEnabled) {
      const bundle = getShowcaseBacktestBundle();
      setResearchStrategies(bundle.catalog.strategies);
      setCatalogError(null);
      setCatalogLoading(false);
      return;
    }
    const controller = new AbortController();
    if (!researchApi.getCachedCatalog()) setCatalogLoading(true);
    setCatalogError(null);
    researchApi.getCatalog(controller.signal)
      .then((cat) => {
        if (!controller.signal.aborted) {
          setResearchStrategies(cat.strategies);
          setCatalogLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        const msg = err instanceof Error ? err.message : "無法載入研究目錄";
        setCatalogError(msg);
        setResearchStrategies([]);
        setCatalogLoading(false);
      });
    return () => controller.abort();
  }, [showcaseEnabled]);

  const filteredCatalog = useMemo(
    () => filterResearchCatalog(researchStrategies, originFilter),
    [researchStrategies, originFilter],
  );
  const folderCount = useMemo(
    () => researchStrategies.filter((s) => s.origin === "folder").length,
    [researchStrategies],
  );
  const builtinCount = researchStrategies.length - folderCount;

  const active = strategies.find((s) => keyOf(s) === activeKey) ?? strategies[0] ?? null;
  const boundOf = (s: RegisteredStrategyDTO) =>
    bots.filter((b) => b.strategy_id === s.strategy_id && b.strategy_version === s.version);
  const bound = active ? boundOf(active) : [];
  const boundTotal = bots.filter((b) =>
    strategies.some((s) => s.strategy_id === b.strategy_id && s.version === b.strategy_version),
  ).length;
  const runBot = bound.find((b) => b.current_run_id) ?? null;
  const runId = runBot?.current_run_id ?? null;

  // 圖形座標用 toPlotNumber；提示框顯示原始 Decimal 字串
  const curve = useMemo(
    () =>
      StateAdapter.equityCurve(events, runId).map((p, i) => ({ i, v: toPlotNumber(p.equity), equity: p.equity })),
    [events, runId],
  );

  const emptyText =
    connection.status === "mode_not_open" ? "此模式未開放（demo/live 不在 v1 範圍）"
    : connection.status === "unavailable" ? `模擬服務不可用：${connection.detail ?? "unknown"}`
    : connection.status === "error" ? `無法連線：${connection.detail ?? "network_error"}`
    : "等待模擬服務…";

  return (
    <AppShell>
      {/* 頁內三分頁：策略庫 · OKX 模擬盤 · 本機模擬盤（移除無確認字組合預設套用分頁） */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="策略中心分頁">
          {STRATEGY_TABS.map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => {
                  setTab(t.id);
                  if (t.id === "local" && envMode !== "local") {
                    prevEnvRef.current = "local";
                    setEnvMode("local");
                  } else if (t.id === "demo" && envMode === "local") {
                    prevEnvRef.current = "demo";
                    setEnvMode("demo");
                  }
                }}
                className={cn(
                  "inline-flex min-h-[34px] items-center gap-1.5 rounded-full border px-3.5 text-t2 font-medium transition-colors cursor-pointer",
                  active
                    ? "border-primary/60 bg-primary/15 text-primary font-semibold"
                    : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground",
                )}
              >
                <Icon className="size-3.5" />
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>

        <span
          data-testid="strategies-env-indicator"
          className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-1 text-t1 text-muted-foreground"
        >
          <span
            className="size-1.5 rounded-full shrink-0"
            style={{
              background:
                envMode === "live"
                  ? "var(--v2-down)"
                  : envMode === "demo"
                  ? "var(--v2-up)"
                  : "var(--v2-accent)",
            }}
          />
          <span>
            {envMode === "live"
              ? "頂欄環境：OKX 實盤（程式層硬鎖）"
              : envMode === "local"
              ? "頂欄環境：虛擬（本機合成模擬）"
              : "頂欄環境：OKX 模擬盤"}
          </span>
        </span>
      </div>

      {envMode === "live" && (
        <div
          data-testid="strategies-live-lock-banner"
          className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-down/35 bg-down/[0.08] px-3.5 py-2.5 text-t2"
        >
          <div className="flex items-center gap-2 min-w-0">
            <Lock className="size-3.5 shrink-0 text-down" />
            <span className="font-semibold text-foreground">OKX 實盤 · 程式層硬鎖保護中</span>
            <span className="text-muted-foreground">
              尚未開放實盤策略部署或送單，下方維持檢視研究庫與模擬盤狀態。
            </span>
          </div>
          <Link
            to="/live"
            className="inline-flex items-center gap-1 rounded-md border border-down/40 bg-down/15 px-2.5 py-1 text-t1 font-medium text-down hover:bg-down/25 shrink-0"
          >
            <span>前往實盤檢核</span>
            <ArrowUpRight className="size-3" />
          </Link>
        </div>
      )}

      {envMode === "local" && tab !== "local" && (
        <div
          data-testid="strategies-local-hint-banner"
          className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/30 bg-primary/[0.06] px-3.5 py-2 text-t2"
        >
          <span className="text-muted-foreground">
            目前頂欄環境為 <strong className="text-foreground">虛擬（本機模擬）</strong>；下方「我的策略」顯示的是 OKX 模擬盤組合。
          </span>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setTab("local")}
              className="rounded-md border border-primary/45 bg-primary/15 px-2.5 py-1 text-t1 font-medium text-primary hover:bg-primary/25 cursor-pointer"
            >
              切至本機模擬盤
            </button>
            <button
              type="button"
              onClick={() => setEnvMode("demo")}
              className="rounded-md border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 text-t1 text-muted-foreground hover:text-foreground cursor-pointer"
            >
              改切 OKX 模擬
            </button>
          </div>
        </div>
      )}

      {tab === "demo" && (
        <Suspense fallback={<div className="py-6 text-center text-t2 text-muted-foreground">載入 OKX 模擬盤中…</div>}>
          <LazyDemoBotContent />
        </Suspense>
      )}
      {tab === "local" && (
        <Suspense fallback={<div className="py-6 text-center text-t2 text-muted-foreground">載入本機模擬盤中…</div>}>
          <LazyBotsContent />
        </Suspense>
      )}
      {tab === "catalog" && (
        <>
      <PageHead
        code="module / strategy-center"
        title="策略中心"
        desc="獨立策略啟停與來源雜湊驗證"
        right={
          <span className="num text-t3 text-muted-foreground">
            登錄 <span className="text-primary font-semibold">{strategies.length}</span> · 綁定 Bot{" "}
            <span className="text-primary font-semibold">{boundTotal}</span>
          </span>
        }
      />

      <MyStrategiesSection data={instances.data} error={instances.error} onChanged={() => void instances.reload()} singleBot={singleBot.run} />

      <div className="mb-3 mt-6 flex flex-wrap items-baseline gap-2">
        <h2 className="text-base font-semibold text-foreground">策略庫與研究</h2>
        <span className="text-t2 text-muted-foreground">
          本機登錄 {strategies.length} 個 · 綁定本機 Bot {boundTotal} 個 · Agent 寫進 strategies/ 的策略在這裡驗證與核准
        </span>
      </div>

      {active && <DemoInstancePanel strategyId={active.strategy_id} />}

      {!active ? (
        <Panel title="已登錄策略">
          <p className="py-8 text-center font-mono text-xs text-muted-foreground">{emptyText}</p>
        </Panel>
      ) : (
        <div className="grid gap-3 xl:grid-cols-[22rem_1fr]">
          <Panel title="已登錄策略" meta={<span className="label-xs">{strategies.length} 個</span>} className="[&>div]:p-0">
            <div className="divide-y divide-white/[0.05]">
              {strategies.map((s) => (
                <StrategyListItem
                  key={keyOf(s)}
                  s={s}
                  boundCount={boundOf(s).length}
                  active={keyOf(s) === keyOf(active)}
                  onSelect={() => setActiveKey(keyOf(s))}
                />
              ))}
            </div>
          </Panel>

          <div className="flex min-w-0 flex-col gap-3">
            {/* 策略四問決策總覽（清楚回答：做什麼、怎麼觸發、誰核准、怎麼防爆） */}
            <Panel
              title={`策略摘要 · ${active.name}`}
              meta={<span className="font-mono text-t1 text-primary">{active.strategy_id}@{active.version}</span>}
            >
              <dl className="divide-y divide-border/50 text-xs">
                <div className="grid grid-cols-1 gap-1 py-1.5 sm:grid-cols-[9rem_1fr]">
                  <dt className="font-mono text-t2 text-muted-foreground">1. 定位與允許模式</dt>
                  <dd className="text-foreground">
                    {active.description || "已收盤 K 線（Closed Bar）策略"} · 允許模式：
                    <span className="ml-1 font-mono text-primary">{active.allowed_modes.join(" / ")}</span>
                  </dd>
                </div>
                <div className="grid grid-cols-1 gap-1 py-1.5 sm:grid-cols-[9rem_1fr]">
                  <dt className="font-mono text-t2 text-muted-foreground">2. 預設參數與預熱</dt>
                  <dd className="font-mono text-foreground">
                    {Object.entries(active.defaults.parameters).map(([k, v]) => `${k}=${String(v)}`).join(" · ")}
                    <span className="ml-2 text-muted-foreground">（預熱 {active.defaults.warmup_bars} 根，不計績效；v1 參數不可修改）</span>
                  </dd>
                </div>
                <div className="grid grid-cols-1 gap-1 py-1.5 sm:grid-cols-[9rem_1fr]">
                  <dt className="font-mono text-t2 text-muted-foreground">3. 核准與版本指紋</dt>
                  <dd className="font-mono text-foreground">
                    狀態 <span className="text-up font-semibold">{APPROVAL_LABEL[active.approval_state] ?? active.approval_state}</span> · 製品{" "}
                    <span className="text-primary">{shortId(active.artifact_hash, 12)}</span> · 載入前核對 sha256，不符即拒絕載入
                  </dd>
                </div>
                <div className="grid grid-cols-1 gap-1 py-1.5 sm:grid-cols-[9rem_1fr]">
                  <dt className="font-mono text-t2 text-muted-foreground">4. 執行與風控邊界</dt>
                  <dd className="text-foreground">
                    目前已綁定 <strong className="font-mono text-primary">{bound.length}</strong> 個實例；上線受單幣 0.5x 曝險、Soft 5% / Hard 10% 鎖存與交易所端保底停損保護。
                  </dd>
                </div>
              </dl>
            </Panel>

            {curve.length > 0 && (
            <Panel
              title={`模擬 run 權益 · ${runBot?.bot_id ?? active.strategy_id}`}
              meta={
                <span className="num text-t3 text-muted-foreground">
                  {runId ? `${curve.length} 點 · run ${shortId(runId)}` : "無 run"}
                </span>
              }
            >
              <LightweightAreaChart
                data={curve.map((pt) => ({
                  xLabel: `#${pt.i + 1}`,
                  value: pt.v,
                  displayValue: formatDecimal(pt.equity, { prefix: "$" }),
                }))}
                height={208}
                color="var(--color-primary)"
                valueLabel=""
                showAxes={false}
              />
            </Panel>
            )}

            <Panel title="版本驗證與綁定 Bot" className="flex-1" meta={<span className="label-xs">{curve.length === 0 ? "尚無模擬 run 權益" : `${curve.length} 點權益`}</span>}>
              <div className="grid gap-x-6 gap-y-4 lg:grid-cols-2 lg:divide-x lg:divide-white/[0.06]">
                <div className="min-w-0">
                  <dl className="space-y-px">
                    <Row label="進入點" value={active.entry} />
                    <Row label="類型" value={active.kind} />
                    <Row label="製品雜湊" value={shortId(active.artifact_hash, 16)} title={active.artifact_hash} />
                    <Row label="來源檔案" value={active.source_files.join(", ")} title={active.source_files.join("\n")} />
                  </dl>
                  <p className="mt-2 text-t2 text-muted-foreground">載入前核對來源檔案的 sha256，不符即拒絕載入（fail-closed）。</p>
                </div>
                <div className="min-w-0 lg:pl-6">
                  {bound.length === 0 ? (
                    <p className="py-4 text-center font-mono text-xs text-muted-foreground">尚無綁定實例</p>
                  ) : (
                    <dl className="space-y-px">
                      {bound.map((b) => (
                        <div key={b.bot_id} className="border-b border-border/60 py-1.5 text-xs last:border-0">
                          <div className="flex items-center justify-between gap-2">
                            <span className="num font-semibold text-foreground">{b.bot_id}</span>
                            <span className="num text-primary">{BOT_STATE_LABEL[b.state] ?? b.state}</span>
                          </div>
                          <div className="num mt-0.5 flex flex-wrap gap-x-3 text-t2 text-muted-foreground">
                            <span>{b.inst_id ?? "不適用"} · {formatTimeframe(b.timeframe_ms)}</span>
                            <span>run {b.run_count} 次</span>
                            <span>成交 {b.fills}</span>
                            <span>權益 {formatDecimal(b.equity, { prefix: "$" }, "未啟動")}</span>
                          </div>
                        </div>
                      ))}
                    </dl>
                  )}
                </div>
              </div>
            </Panel>
          </div>
        </div>
      )}

      <div className="mt-3 space-y-3">
        <Panel
          title="研究與官方範例策略庫"
          meta={
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="num mr-1 text-t2 text-muted-foreground">
                共 {researchStrategies.length} 個（範例與資料夾 {folderCount} · 內建研究 {builtinCount}）
              </span>
              {(
                [
                  { key: "all", label: "全部" },
                  { key: "folder", label: "範例與資料夾" },
                  { key: "builtin", label: "內建研究" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setOriginFilter(tab.key)}
                  className={cn(
                    "min-h-[36px] rounded-full border px-2.5 py-1 text-t2 transition-colors sm:min-h-0",
                    originFilter === tab.key
                      ? "border-primary/70 bg-primary/15 text-primary font-semibold"
                      : "border-white/[0.08] text-muted-foreground hover:text-foreground",
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          }
        >
          {catalogLoading ? (
            <p className="py-6 text-center font-mono text-xs text-muted-foreground">正在載入研究策略目錄…</p>
          ) : catalogError ? (
            <p className="py-6 text-center font-mono text-xs text-down">研究目錄載入失敗：{catalogError}</p>
          ) : filteredCatalog.length === 0 ? (
            <p className="py-6 text-center font-mono text-xs text-muted-foreground">此篩選條件下尚無策略</p>
          ) : (
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {filteredCatalog.map((item) => {
                const archetype = strategyArchetype(item);
                const specs = paramSpecs(item);
                const isFolder = item.origin === "folder";
                const deployMeta = deployableById.get(item.id);
                const isRunningDemo =
                  deployable?.active_run?.strategy_id === item.id &&
                  (deployable.active_run.verdict === "alive" || deployable.active_run.verdict === "starting");
                const hasApproval = (deployMeta?.active_approvals.length ?? 0) > 0;
                const canDeploy = Boolean(deployMeta) && !showcaseEnabled;
                return (
                  <article
                    key={`${item.id}@${item.version}`}
                    className="flex min-w-0 flex-col justify-between rounded-md border border-white/[0.07] bg-white/[0.02] p-3.5"
                  >
                    <div className="min-w-0">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="label-xs truncate">{item.id}</p>
                          <h3 className="mt-0.5 break-words text-sm font-semibold leading-snug text-foreground">{item.name}</h3>
                        </div>
                        <span className="shrink-0 rounded-full border border-primary/40 bg-primary/10 px-2 py-0.5 text-t1 font-medium text-primary">
                          {archetype.label}
                        </span>
                      </div>

                      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-t1 text-muted-foreground">
                        <span>{isFolder ? "strategies/ 資料夾" : "內建研究庫"}</span>
                        <span>·</span>
                        <span className={cn(isRunningDemo ? "text-up font-semibold" : hasApproval ? "text-primary" : "")}>
                          {isRunningDemo
                            ? "OKX 模擬盤運行中"
                            : hasApproval
                              ? "已核准（可直接啟用）"
                              : deployMeta
                                ? "可部署至 OKX 模擬盤"
                                : "僅供回測研究"}
                        </span>
                        <span>·</span>
                        <span>{shortId(item.sha256, 8)}</span>
                      </div>

                      {item.description && (
                        <p className="mt-2 line-clamp-3 text-t2 text-muted-foreground">{item.description}</p>
                      )}
                    </div>

                    <div className="mt-3 border-t border-white/[0.06] pt-2.5 text-t2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <V2Tooltip label={specs.map((p) => `${p.name}: ${p.min}~${p.max}`).join(", ")} disabled={specs.length === 0} side="top">
                          <span className="num min-w-0 break-words text-muted-foreground">
                            參數：{specs.map((p) => paramLabel(p.name)).join(" / ") || "無"} · 預熱 {paramLabel(item.warmup.covers)}
                          </span>
                        </V2Tooltip>
                        <div className="flex shrink-0 items-center gap-2">
                          <Link
                            to="/backtest"
                            className="font-medium text-muted-foreground hover:text-foreground hover:underline"
                          >
                            回測
                          </Link>
                          {canDeploy && (
                            <button
                              type="button"
                              onClick={() => {
                                setDeployDrawerStrategy(item.id);
                                setDeployDrawerOpen(true);
                              }}
                              className={cn(
                                "inline-flex min-h-[34px] items-center gap-1 rounded-lg border px-2.5 py-1 text-t2 font-medium transition-colors cursor-pointer",
                                isRunningDemo
                                  ? "border-up/40 bg-up/10 text-up hover:bg-up/20"
                                  : "border-primary/50 bg-primary/12 text-primary hover:bg-primary/20",
                              )}
                            >
                              <Play className="size-3" />
                              <span>{isRunningDemo ? "檢視部署" : "啟用模擬盤"}</span>
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </Panel>

        <RiskCalculatorPanel />
        <ReplayPanel onRevoked={reloadDeployable} />
      </div>

      {deployDrawerOpen && (
        <Suspense fallback={null}>
          <LazyDemoDeployDrawer
            open={deployDrawerOpen}
            initialStrategyId={deployDrawerStrategy}
            showcaseBlocked={showcaseEnabled}
            onClose={() => setDeployDrawerOpen(false)}
            onChanged={reloadDeployable}
          />
        </Suspense>
      )}
        </>
      )}
    </AppShell>
  );
}
