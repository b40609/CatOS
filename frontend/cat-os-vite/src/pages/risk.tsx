import { positionSide } from "@/lib/format";
import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useMemo, useRef, useState } from "react";
import { Lock, OctagonX, ScrollText, ShieldCheck, Unlock } from "lucide-react";
import { AppShell, PageHead, Panel } from "@/components/catos/shell";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { StatStrip, type StatItem } from "@/components/catos/stat-strip";
import { CorePortfolioRiskActionsPanel } from "@/components/catos/core-portfolio-panels";
import { OkxDemoPortfolioRiskPanel } from "@/components/catos/okx-demo-risk-panel";
import { KillSwitchPanel } from "@/components/catos/kill-switch-panel";
import { LiveGateContent } from "@/pages/live";
import { LogsContent } from "@/pages/logs";
import { RISK_STATUS_META } from "@/components/catos/v0-bot-table";
import { eventTitle } from "@/components/catos/unified-incident-activity-card";
import { useCatStore } from "@/state/catStore";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import type { DecimalString, EventLevel } from "@/contracts";
import {
  compareDecimal,
  formatClock,
  formatDateTime,
  formatDecimal,
  formatRatioPct,
  shortId,
  signOf,
  toPlotNumber,
  toneOf,
} from "@/lib/format";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/risk")({
  head: () => ({
    meta: [
      { title: "帳戶風控系統 — catOS" },
      {
        name: "description",
        content: "catOS 帳戶風控系統：Kill-Switch、R1 風控期間基準、鎖存狀態、實盤檢核與系統事件日誌。",
      },
    ],
  }),
  component: RiskManagement,
});

export type RiskHubTab = "overview" | "live" | "logs";

const RISK_TABS: { id: RiskHubTab; label: string; icon: typeof ShieldCheck }[] = [
  { id: "overview", label: "風控總覽", icon: ShieldCheck },
  { id: "live", label: "實盤檢核", icon: Lock },
  { id: "logs", label: "事件日誌", icon: ScrollText },
];

/** 弧形填色比例（value / limit，夾在 0～100），只作圖形幾何；文字一律用後端 Decimal 字串。 */
function fillPct(value: DecimalString | null | undefined, limit: DecimalString | null | undefined): number {
  const v = toPlotNumber(value);
  const l = toPlotNumber(limit);
  if (!Number.isFinite(v) || !Number.isFinite(l) || l <= 0) return 0;
  return Math.min(100, Math.max(0, (v / l) * 100));
}

/** 用量條（取代圓弧儀表：圓弧內塞金額會和弧線重疊、窄卡會被切）。比例只作圖形，文字一律用後端 Decimal 字串。 */
function Meter({ fill, limitText, hot, mark }: { fill: number; limitText: string; hot: boolean; mark?: number }) {
  return (
    <span className="mt-1.5 block">
      <span className="relative block h-1.5 overflow-hidden rounded-full bg-white/[0.07]">
        <span
          className={cn("absolute inset-y-0 left-0 rounded-full", hot ? "bg-down" : fill >= 80 ? "bg-warn" : "bg-gold")}
          style={{ width: `${fill}%` }}
        />
        {mark !== undefined && <span className="absolute inset-y-0 w-px bg-foreground/50" style={{ left: `${mark}%` }} />}
      </span>
      <span className="mt-1 block">上限 {limitText}</span>
    </span>
  );
}

const MODE_LABEL: Record<string, string> = { RUN: "正常運行", NO_INCREASE: "禁增倉", FLAT: "清倉" };
const HEALTH_LABEL: Record<string, string> = { RECONCILING: "對帳中", HEALTHY: "健康", DEGRADED: "降級" };
const PHASE_LABEL: Record<string, string> = { IDLE: "閒置", WORKING: "下單中", VERIFY: "核對中", WAIT: "等待", DONE: "完成" };
const HALT_LABEL: Record<string, string> = { soft_loss: "Soft 日損", hard_loss: "Hard 日損", manual_kill: "手動 Kill" };

function Row({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="flex items-center justify-between border-b border-border/40 py-1.5 last:border-0">
      <span className="text-muted-foreground">{label}</span>
      <span className={cn("font-semibold", tone ?? "text-foreground")}>{value}</span>
    </div>
  );
}

const ALERT_TONE: Record<EventLevel, string> = {
  ERROR: "border-down/60 text-down",
  WARN: "border-warn/60 text-warn",
  INFO: "border-border text-muted-foreground",
};

// risk.Snapshot 事實旗標（fail-closed：未宣告即為 false）
const FACTS = [
  { key: "valuation_known", label: "估值已知" },
  { key: "flows_known", label: "資金流已知" },
  { key: "margin_ok", label: "保證金正常" },
  { key: "position_verified", label: "部位已核對" },
] as const;

const RISK_EVENT_LIMIT = 50;

function qty(value: DecimalString | null | undefined): string {
  return value === null || value === undefined ? "不適用" : formatDecimal(value, { digits: 0 }, value);
}

export function RiskManagement({ initialTab }: { initialTab?: RiskHubTab } = {}) {
  const envMode = useV2WorkspaceStore((s) => s.envMode);
  const setEnvMode = useV2WorkspaceStore((s) => s.setEnvMode);
  const [tab, setTab] = useState<RiskHubTab>(() => {
    if (initialTab !== undefined) return initialTab;
    return envMode === "live" ? "live" : "overview";
  });
  const prevEnvRef = useRef(envMode);
  useEffect(() => {
    if (initialTab !== undefined) {
      setTab(initialTab);
    }
  }, [initialTab]);
  // 頂欄環境切換即時聯動：切 OKX 實盤自動開啟實盤檢核；切回虛擬／OKX 模擬回到風控總覽並重排主角
  useEffect(() => {
    const prev = prevEnvRef.current;
    prevEnvRef.current = envMode;
    if (prev === envMode) return;
    if (envMode === "live") {
      setTab("live");
    } else {
      setTab((curr) => (curr === "live" ? "overview" : curr));
    }
  }, [envMode]);
  const risk = useCatStore((s) => s.risk);
  const bots = useCatStore((s) => s.bots);
  const events = useCatStore((s) => s.events);
  const connection = useCatStore((s) => s.connection);

  const statusMeta = risk ? RISK_STATUS_META[risk.derived.status] : null;
  const latched = risk?.derived.status === "soft_latch" || risk?.derived.status === "hard_latch";
  const derived = risk?.derived;
  const limits = risk?.limits;
  const basis = risk?.basis ?? null;
  const obs = risk?.snapshot ?? null;

  const instById = useMemo(() => {
    const map = new Map<string, string>();
    for (const bot of bots) if (bot.inst_id) map.set(bot.bot_id, bot.inst_id);
    return map;
  }, [bots]);

  // 風控類與 WARN／ERROR 事件，最新在前
  const riskEvents = useMemo(
    () =>
      events
        .filter((e) => e.category === "RISK" || e.level !== "INFO")
        .sort((a, b) => b.seq - a.seq)
        .slice(0, RISK_EVENT_LIMIT),
    [events],
  );

  const ratio = derived?.period_pnl_ratio ?? null;
  const lossMagnitude = ratio !== null && signOf(ratio) === "negative" ? ratio.replace(/^-/, "") : "0";

  const emptyText =
    connection.status === "mode_not_open" ? "此模式未開放（demo/live 不在 v1 範圍）"
    : connection.status === "unavailable" ? `模擬服務不可用：${connection.detail ?? "unknown"}`
    : connection.status === "error" ? `無法連線：${connection.detail ?? "network_error"}`
    : "尚無風控觀測 · 在實例監控頁啟動模擬 run 後顯示";

  const r1Items: StatItem[] =
    risk && derived && limits
      ? [
          {
            label: "起算時間",
            value: basis ? formatDateTime(basis.period_start_ms) : "尚無基準",
            sub: basis ? `${basis.day} · 證據 ${shortId(basis.evidence_id)}` : "首次合格觀測後建立",
          },
          {
            label: "期間基準權益",
            value: formatDecimal(basis?.equity, { prefix: "$" }, "尚無基準"),
            sub: "同日不因虧損或入金替換",
          },
          {
            label: "風控期間損益",
            value: formatDecimal(derived.period_pnl, { sign: true, prefix: "$" }),
            tone: toneOf(derived.period_pnl),
            sub: formatRatioPct(derived.period_pnl_ratio),
          },
          {
            label: "鎖存狀態",
            value: (
              <span className="inline-flex items-center gap-1.5">
                {derived.status === "normal" ? <Unlock className="size-4" /> : <Lock className="size-4" />}
                {statusMeta?.label ?? derived.status}
              </span>
            ),
            tone: derived.status === "normal" ? "text-up" : latched ? "text-down" : "text-muted-foreground",
            sub:
              (derived.can_increase ? "允許增倉" : "禁增倉") +
              (risk.reasons.length ? ` · ${risk.reasons.map((r) => HALT_LABEL[r] ?? r).join("、")}` : ""),
          },
          {
            label: "部位價值 / 總額度",
            value: formatDecimal(derived.notional, { prefix: "$" }),
            tone: compareDecimal(derived.notional, derived.exposure_budget) === 1 ? "text-down" : undefined,
            sub: (
              <Meter
                fill={fillPct(derived.notional, derived.exposure_budget)}
                limitText={formatDecimal(derived.exposure_budget, { prefix: "$", digits: 0 })}
                hot={compareDecimal(derived.notional, derived.exposure_budget) === 1}
              />
            ),
            title: "含掛單的最大部位價值，對照帳戶總曝險額度（有效槓桿上限 × 風控權益）",
          },
          {
            label: "帳戶有效槓桿",
            value: formatDecimal(derived.effective_leverage, { digits: 2, suffix: "x" }),
            tone: compareDecimal(derived.effective_leverage, limits.leverage) === 1 ? "text-down" : undefined,
            sub: (
              <Meter
                fill={fillPct(derived.effective_leverage, limits.leverage)}
                limitText={formatDecimal(limits.leverage, { digits: 1, suffix: "x" })}
                hot={compareDecimal(derived.effective_leverage, limits.leverage) === 1}
              />
            ),
          },
          {
            label: "部位價值 / 單幣額度",
            value: formatDecimal(derived.notional, { prefix: "$" }),
            tone: compareDecimal(derived.notional, derived.symbol_budget) === 1 ? "text-down" : undefined,
            sub: (
              <Meter
                fill={fillPct(derived.notional, derived.symbol_budget)}
                limitText={formatDecimal(derived.symbol_budget, { prefix: "$", digits: 0 })}
                hot={compareDecimal(derived.notional, derived.symbol_budget) === 1}
              />
            ),
            title: "含掛單的最大部位價值，對照單幣額度（總額度 × 單幣預算占比）",
          },
          {
            label: "期間虧損 / Hard 日損",
            value: formatRatioPct(ratio),
            tone: latched ? "text-down" : toneOf(ratio),
            sub: (
              <Meter
                fill={fillPct(lossMagnitude, limits.hard_loss)}
                mark={fillPct(limits.soft_loss, limits.hard_loss)}
                limitText={`Soft ${formatRatioPct(limits.soft_loss, { sign: false })} · Hard ${formatRatioPct(limits.hard_loss, { sign: false })}`}
                hot={latched}
              />
            ),
            title: "白線是 Soft 門檻位置；滿格即 Hard 日損",
          },
        ]
      : [];

  const okxDemoRiskBlocks = (
    <div data-testid="risk-okx-demo-section" className="mt-3 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 px-0.5">
        <div className="flex items-center gap-2">
          <span
            className="size-1.5 rounded-full shrink-0"
            style={{ background: envMode === "demo" ? "var(--v2-up)" : "var(--v2-muted)" }}
          />
          <span className="text-t2 font-semibold text-foreground">
            OKX 模擬盤四大策略組合風控
          </span>
          {envMode === "demo" && (
            <span className="rounded-full border border-up/40 bg-up/12 px-2 py-0.5 text-t1 font-medium text-up">
              當前環境焦點
            </span>
          )}
        </div>
        {envMode !== "demo" && (
          <button
            type="button"
            onClick={() => setEnvMode("demo")}
            className="text-t1 text-primary hover:underline cursor-pointer"
          >
            切換至 OKX 模擬並置頂
          </button>
        )}
      </div>
      <OkxDemoPortfolioRiskPanel />
      <CorePortfolioRiskActionsPanel />
    </div>
  );

  const localR1RiskBlocks = (
    <div data-testid="risk-local-r1-section" className="mt-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 px-0.5">
        <div className="flex items-center gap-2">
          <span
            className="size-1.5 rounded-full shrink-0"
            style={{ background: envMode === "local" ? "var(--v2-accent)" : "var(--v2-muted)" }}
          />
          <span className="text-t2 font-semibold text-foreground">
            本機合成模擬 · R1 風控期間與曝險
          </span>
          {envMode === "local" && (
            <span className="rounded-full border border-primary/45 bg-primary/12 px-2 py-0.5 text-t1 font-medium text-primary">
              當前環境焦點
            </span>
          )}
        </div>
        {envMode !== "local" && (
          <button
            type="button"
            onClick={() => setEnvMode("local")}
            className="text-t1 text-primary hover:underline cursor-pointer"
          >
            切換至虛擬環境並置頂
          </button>
        )}
      </div>

      {/* ==================== R1 風控期間＋曝險：同一張面板、同一條欄線 ==================== */}
      {risk && derived && limits ? (
        <StatStrip
          head="R1 風控期間與曝險"
          meta={<span className="font-mono text-t2 text-muted-foreground">台北 00:00 切日 · 鎖存只能人工恢復</span>}
          items={r1Items}
          footer={
            <span className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 font-mono">
              <span>
                門檻：<strong className="text-foreground">Soft {formatRatioPct(limits.soft_loss, { sign: false })}</strong>（禁增倉）·{" "}
                <strong className="text-foreground">Hard {formatRatioPct(limits.hard_loss, { sign: false })}</strong>（清倉＋熔斷）
              </span>
              <span>
                {MODE_LABEL[risk.mode] ?? risk.mode} · {HEALTH_LABEL[risk.health] ?? risk.health} · {PHASE_LABEL[risk.phase] ?? risk.phase} · 觀測 seq {risk.seq} · {formatClock(risk.time_ms)}
              </span>
            </span>
          }
        />
      ) : (
        <Panel title="R1 風控期間與曝險">
          <p className="py-6 text-center font-mono text-xs text-muted-foreground">{emptyText}</p>
        </Panel>
      )}

      <div className="mt-3 grid gap-3 xl:grid-cols-[1.5fr_1fr]">
        <Panel
          title="風控參數與最後一次觀測"
          meta={
            <span className="font-mono text-t2 text-muted-foreground">
              {risk ? `觀測 seq ${risk.seq} · ${formatClock(risk.time_ms)}` : "尚無觀測"}
            </span>
          }
        >
          {risk && derived && limits ? (
            <div className="grid gap-x-6 font-mono text-t2 md:grid-cols-2">
              <div>
                <Row label="有效槓桿上限" value={formatDecimal(limits.leverage, { digits: 1, suffix: "x" })} />
                <Row label="單幣預算占比" value={formatRatioPct(limits.symbol_share, { sign: false })} />
                <Row
                  label="Soft / Hard 日損"
                  value={`${formatRatioPct(limits.soft_loss, { sign: false })} / ${formatRatioPct(limits.hard_loss, { sign: false })}`}
                />
                <Row label="總額度上限" value={formatDecimal(derived.exposure_budget, { prefix: "$" })} />
                <Row label="單幣預算上限" value={formatDecimal(derived.symbol_budget, { prefix: "$" })} />
                <Row label="風控 epoch" value={String(risk.epoch)} />
              </div>
              <div>
                <Row label="風控權益 E_risk" value={formatDecimal(obs?.risk_equity, { prefix: "$" })} />
                <Row label="帳戶權益" value={formatDecimal(obs?.equity, { prefix: "$" })} />
                <Row label="方向 / 標記價" value={`${positionSide(obs?.position)} / ${formatDecimal(obs?.mark, { prefix: "$" })}`} />
                <Row label="在途 買 / 賣" value={`${qty(obs?.pending_buy)} / ${qty(obs?.pending_sell)}`} />
                <Row
                  label="外部淨資金流"
                  value={formatDecimal(obs?.external_net, { sign: true, prefix: "$" })}
                  tone={toneOf(obs?.external_net)}
                />
                <Row
                  label="減倉衝突"
                  value={obs ? (obs.reduction_conflict ? "有" : "無") : "不適用"}
                  tone={obs?.reduction_conflict ? "text-down" : undefined}
                />
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-1.5 md:col-span-2">
                {FACTS.map((f) => {
                  const ok = obs ? obs[f.key] : null;
                  return (
                    <span
                      key={f.key}
                      className={cn(
                        "rounded border px-1.5 py-0.5 text-t1 font-semibold",
                        ok === null
                          ? "border-border text-muted-foreground"
                          : ok
                            ? "border-up/40 text-up"
                            : "border-down/50 text-down",
                      )}
                    >
                      {f.label}：{ok === null ? "不適用" : ok ? "是" : "否"}
                    </span>
                  );
                })}
                <span className="text-t1 text-muted-foreground">未宣告即視為未知（fail-closed）</span>
              </div>
            </div>
          ) : (
            <p className="py-6 text-center font-mono text-xs text-muted-foreground">{emptyText}</p>
          )}
        </Panel>

        <Panel
          title="風控事件"
          meta={<span className="label-xs">{riskEvents.length} 筆 · 風控與 WARN／ERROR</span>}
        >
          <div className="max-h-[22rem] overflow-y-auto pr-1">
            {riskEvents.length === 0 ? (
              <p className="py-6 text-center font-mono text-xs text-muted-foreground">尚無風控事件</p>
            ) : (
              <ol className="relative space-y-3 border-l border-border pl-4">
                {riskEvents.map((ev) => (
                  <V2Tooltip key={ev.seq} label={ev.kind} side="top">
                    <li className="relative">
                    <span
                      className={cn(
                        "absolute -left-[1.32rem] top-1.5 size-1.5 rounded-full",
                        ev.level === "ERROR" ? "bg-down" : ev.level === "WARN" ? "bg-warn" : "bg-muted-foreground",
                      )}
                    />
                    <div className="flex items-center gap-2">
                      <span className="num font-mono text-t3 text-muted-foreground">{formatClock(ev.wall_time_ms)}</span>
                      <span
                        className={cn(
                          "num border px-1.5 py-0.5 font-mono text-t2 font-semibold uppercase",
                          ALERT_TONE[ev.level],
                        )}
                      >
                        {ev.level}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-foreground/85">
                      {eventTitle(ev, instById.get(ev.bot_id) ?? "合約")}
                    </p>
                    </li>
                  </V2Tooltip>
                ))}
              </ol>
            )}
          </div>
        </Panel>
      </div>
    </div>
  );

  return (
    <AppShell>
      {/* 頁內三分頁：風控總覽 · 實盤檢核 · 事件日誌 */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="帳戶風控系統分頁">
          {RISK_TABS.map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTab(t.id)}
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
          data-testid="risk-env-indicator"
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
              ? "頂欄環境：虛擬（本機 R1 置頂）"
              : "頂欄環境：OKX 模擬盤（組合風控置頂）"}
          </span>
        </span>
      </div>

      {tab === "live" && <LiveGateContent />}
      {tab === "logs" && <LogsContent />}
      {tab === "overview" && (
        <>
      <PageHead
        code="guardian // risk-engine"
        title="帳戶風控系統"
        desc="台北 00:00 日基準 · Soft／Hard 與 Kill 鎖存人工解除"
        right={
          statusMeta && risk ? (
            <span className={cn("rounded border px-2 py-0.5 font-mono text-t2 font-bold", statusMeta.className)}>
              {statusMeta.label} · {risk.derived.can_increase ? "可增倉" : "禁增倉"}
            </span>
          ) : (
            <span className="rounded border border-border/80 bg-secondary/80 px-2 py-0.5 font-mono text-t2 text-muted-foreground">
              尚無風控觀測
            </span>
          )
        }
      />

      {envMode === "live" && (
        <div
          data-testid="risk-live-lock-banner"
          className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-down/35 bg-down/[0.08] px-3.5 py-2.5 text-t2"
        >
          <div className="flex items-center gap-2 min-w-0">
            <Lock className="size-3.5 shrink-0 text-down" />
            <span className="font-semibold text-foreground">OKX 實盤 · 程式層硬鎖保護中</span>
            <span className="text-muted-foreground">實盤連線與下單未開放，可前往「實盤檢核」檢視放行條件。</span>
          </div>
          <button
            type="button"
            onClick={() => setTab("live")}
            className="rounded-md border border-down/40 bg-down/15 px-2.5 py-1 text-t1 font-medium text-down hover:bg-down/25 cursor-pointer shrink-0"
          >
            切至實盤檢核
          </button>
        </div>
      )}

      {/* ==================== Kill-Switch（工作包 B） ==================== */}
      <Panel
        title={
          <div className="flex items-center gap-2">
            <OctagonX className="size-4 text-red-400" />
            <span>Kill-Switch 總開關</span>
          </div>
        }
        meta={<span className="font-mono text-t2 text-muted-foreground">觸發任何人可按 · 解除只限你本人</span>}
      >
        <KillSwitchPanel />
      </Panel>

      {/* 依頂欄環境動態排位：虛擬置頂本機 R1；OKX 模擬置頂組合風控（兩區始終保留可查） */}
      {envMode === "local" ? (
        <>
          {localR1RiskBlocks}
          {okxDemoRiskBlocks}
        </>
      ) : (
        <>
          {okxDemoRiskBlocks}
          {localR1RiskBlocks}
        </>
      )}
        </>
      )}
    </AppShell>
  );
}
