import { createFileRoute, Link } from "@tanstack/react-router";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Area, AreaChart, ResponsiveContainer, Tooltip, YAxis } from "recharts";
import { Play } from "lucide-react";
import { AppShell, PageHead, Panel } from "@/components/catos/shell";
import { DemoInstancePanel } from "@/components/catos/demo-instance-panel";
import { MyStrategiesSection } from "@/components/catos/my-strategies-section";
import { useInstances, useSingleBot } from "@/components/catos/instance-widgets";
import { DemoDeployDrawer } from "@/components/catos/demo-deploy-drawer";
import { ReplayPanel } from "@/components/catos/replay-panel";
import { RiskCalculatorPanel } from "@/components/catos/risk-calculator-panel";
import { BOT_STATE_LABEL } from "@/components/catos/v0-bot-table";
import { useCatStore } from "@/state/catStore";
import { StateAdapter } from "@/state/stateAdapter";
import { fetchDemoBotDeployable } from "@/adapters/demo-bot-api-adapter";
import { researchApi, type ResearchStrategyMeta } from "@/adapters/research-api-adapter";
import { getShowcaseBacktestBundle, useShowcaseMode } from "@/adapters/showcase-mode";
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

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <p className="label-xs">{label}</p>
      <p className="num mt-0.5 truncate text-sm text-foreground/90">{value}</p>
    </div>
  );
}

function Row({ label, value, title }: { label: string; value: string; title?: string }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-border/60 py-1.5 text-xs last:border-0">
      <dt className="num shrink-0 text-muted-foreground">{label}</dt>
      <dd className="num truncate text-primary" title={title}>{value}</dd>
    </div>
  );
}

function StrategyCard({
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
    <div
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect();
        }
      }}
      className={cn(
        "panel w-full cursor-pointer px-4 py-3.5 text-left transition-colors",
        active ? "border-primary/70 bg-surface-raised" : "hover:border-primary/40",
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="label-xs">{s.strategy_id}</p>
          <h3 className="mt-0.5 text-base text-primary font-semibold">{s.name}</h3>
          <p className="mt-0.5 text-t3 text-muted-foreground">
            {s.version} · {s.allowed_modes.join(" / ")}
          </p>
        </div>
        <span className="shrink-0 rounded border border-up/40 px-1.5 py-0.5 font-mono text-t1 font-semibold text-up">
          {s.approval_state}
        </span>
      </div>
      {s.description && <p className="mt-2 line-clamp-2 text-t3 text-muted-foreground">{s.description}</p>}

      <div className="mt-3 grid grid-cols-4 gap-2 border-t border-border pt-3">
        <Metric label="預熱" value={`${s.defaults.warmup_bars} bars`} />
        <Metric label="參數" value={`${Object.keys(s.defaults.parameters).length} 個`} />
        <Metric label="綁定 Bot" value={String(boundCount)} />
        <Metric label="製品" value={shortId(s.artifact_hash)} />
      </div>
    </div>
  );
}

function StrategyCenter() {
  const instances = useInstances(15000);
  const singleBot = useSingleBot();
  const strategies = useCatStore((s) => s.strategies);
  const bots = useCatStore((s) => s.bots);
  const events = useCatStore((s) => s.events);
  const connection = useCatStore((s) => s.connection);
  const { enabled: showcaseEnabled } = useShowcaseMode();
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [researchStrategies, setResearchStrategies] = useState<ResearchStrategyMeta[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [originFilter, setOriginFilter] = useState<ResearchOriginFilter>("all");
  const [deployable, setDeployable] = useState<DemoBotDeployableDTO | null>(null);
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
    setCatalogLoading(true);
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
      <PageHead
        code="module / strategy-center"
        title="策略中心"
        desc="四大策略各自獨立啟停 · manifest 登錄策略載入前核對來源 sha256"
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
          <div className="grid content-start gap-3">
            {strategies.map((s) => (
              <StrategyCard
                key={keyOf(s)}
                s={s}
                boundCount={boundOf(s).length}
                active={keyOf(s) === keyOf(active)}
                onSelect={() => setActiveKey(keyOf(s))}
              />
            ))}
          </div>

          <div className="space-y-3">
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
                    <span className="ml-2 text-muted-foreground">（預熱 {active.defaults.warmup_bars} 根，不計績效）</span>
                  </dd>
                </div>
                <div className="grid grid-cols-1 gap-1 py-1.5 sm:grid-cols-[9rem_1fr]">
                  <dt className="font-mono text-t2 text-muted-foreground">3. 核准與版本指紋</dt>
                  <dd className="font-mono text-foreground">
                    狀態 <span className="text-up font-semibold">{active.approval_state}</span> · artifact{" "}
                    <span className="text-primary">{shortId(active.artifact_hash, 12)}</span> · 載入前 fail-closed 核對 sha256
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

            <Panel
              title={`run 權益 · ${runBot?.bot_id ?? active.strategy_id}`}
              meta={
                <span className="num text-t3 text-muted-foreground">
                  {runId ? `${curve.length} 點 · run ${shortId(runId)}` : "無 run"}
                </span>
              }
            >
              {curve.length === 0 ? (
                <p className="py-10 text-center font-mono text-xs text-muted-foreground">
                  尚無 run 權益 · 在實例監控頁啟動模擬 run 後顯示
                </p>
              ) : (
                <div className="h-[13rem]">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={curve} margin={{ top: 6, right: 4, bottom: 0, left: 0 }}>
                      <defs>
                        <linearGradient id="run-equity" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="var(--color-primary)" stopOpacity={0.35} />
                          <stop offset="100%" stopColor="var(--color-primary)" stopOpacity={0} />
                        </linearGradient>
                      </defs>
                      <YAxis hide domain={["dataMin", "dataMax"]} />
                      <Tooltip
                        cursor={{ stroke: "var(--color-border)" }}
                        content={({ active: hovered, payload }) => {
                          if (!hovered || !payload?.length) return null;
                          const point = payload[0].payload as { i: number; equity: string };
                          return (
                            <div className="rounded border border-border bg-surface-raised px-2 py-1 font-mono text-t2">
                              #{point.i + 1} · {formatDecimal(point.equity, { prefix: "$" })}
                            </div>
                          );
                        }}
                      />
                      <Area
                        type="monotone"
                        dataKey="v"
                        stroke="var(--color-primary)"
                        strokeWidth={1.5}
                        fill="url(#run-equity)"
                        isAnimationActive={false}
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              )}
            </Panel>

            <div className="grid gap-3 lg:grid-cols-[1fr_1.4fr_1fr]">
              <Panel title="預設參數" meta={<span className="label-xs">v1 不可修改</span>}>
                <dl className="space-y-px">
                  {Object.entries(active.defaults.parameters).map(([key, value]) => (
                    <Row key={key} label={key} value={String(value)} />
                  ))}
                  <Row label="warmup_bars" value={String(active.defaults.warmup_bars)} />
                </dl>
              </Panel>

              <Panel title="版本驗證">
                <dl className="space-y-px">
                  <Row label="entry" value={active.entry} />
                  <Row label="kind" value={active.kind} />
                  <Row label="artifact_hash" value={shortId(active.artifact_hash, 16)} title={active.artifact_hash} />
                  <Row label="source_files" value={active.source_files.join(", ")} title={active.source_files.join("\n")} />
                </dl>
                <p className="mt-2 text-t2 text-muted-foreground">
                  載入前核對 source_files 的 sha256，不符即拒絕載入（fail-closed）。
                </p>
              </Panel>

              <Panel title="使用此策略的 Bot">
                {bound.length === 0 ? (
                  <p className="py-4 text-center font-mono text-xs text-muted-foreground">尚無綁定實例</p>
                ) : (
                  <dl className="space-y-px">
                    {bound.map((b) => (
                      <div key={b.bot_id} className="border-b border-border/60 py-1.5 text-xs last:border-0">
                        <div className="flex items-center justify-between">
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
              </Panel>
            </div>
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
                    className="flex min-w-0 flex-col justify-between rounded-xl border border-white/[0.07] bg-white/[0.02] p-3.5"
                  >
                    <div className="min-w-0">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="label-xs truncate">{item.id}</p>
                          <h3 className="mt-0.5 truncate text-sm font-semibold text-foreground">{item.name}</h3>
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
                        <span className="num truncate text-muted-foreground" title={specs.map((p) => `${p.name}:${p.min}~${p.max}`).join(", ")}>
                          參數：{specs.map((p) => paramLabel(p.name)).join(" / ") || "無"} · 預熱 {paramLabel(item.warmup.covers)}
                        </span>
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

      <DemoDeployDrawer
        open={deployDrawerOpen}
        initialStrategyId={deployDrawerStrategy}
        showcaseBlocked={showcaseEnabled}
        onClose={() => setDeployDrawerOpen(false)}
        onChanged={reloadDeployable}
      />
    </AppShell>
  );
}
