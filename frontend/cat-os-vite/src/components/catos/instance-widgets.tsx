import { positionValueUsdt } from "@/lib/format";
/**
 * Strategy-instance widgets for 總覽 / 策略 / 帳戶 (2026-12-03 IA redesign).
 * Data: /api/portfolio/instances (local ledger + cached OKX Demo account view, no OKX call per page load).
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Area, AreaChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Loader2, Pause, Play, RefreshCw, Square } from "lucide-react";
import { toast } from "sonner";
import { Link } from "@/lib/router";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  STATE_LABEL,
  STRATEGY_COLOR,
  STRATEGY_SHORT,
  instanceStatus,
  instancesApi,
  isoMs,
  type InstancePreview,
  type InstancesResponse,
  type StopMode,
  type StrategyInstance,
} from "@/adapters/strategy-instances-adapter";
import { fetchDemoBotOverview } from "@/adapters/demo-bot-api-adapter";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { buildShowcaseInstances } from "@/adapters/showcase-instances";
import type { DemoBotRunSummaryDTO } from "@/contracts";
import { formatDateTime, formatDecimal, toPlotNumber } from "@/lib/format";
import { cn } from "@/lib/utils";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

// ------------------------------------------------------------------ data hooks

export function useInstances(pollMs = 15000) {
  const { enabled: showcase } = useShowcaseMode();
  const [data, setData] = useState<InstancesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const reload = useCallback(async () => {
    // 預覽資料模式只回假資料，不讀真帳本；寫入另由 showcase-write-guard 擋下
    if (showcase) {
      setData(buildShowcaseInstances());
      setError(null);
      setLoading(false);
      return;
    }
    try {
      const res = await instancesApi.list();
      setData(res);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [showcase]);
  useEffect(() => {
    void reload();
    const t = window.setInterval(() => void reload(), pollMs);
    return () => window.clearInterval(t);
  }, [reload, pollMs]);
  return { data, error, loading, reload, showcase };
}

export function useSingleBot(pollMs = 30000) {
  const [run, setRun] = useState<DemoBotRunSummaryDTO | null>(null);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let alive = true;
    const load = async () => {
      const res = await fetchDemoBotOverview();
      if (!alive) return;
      if (res.ok) setRun(res.data.current ?? res.data.runs[0] ?? null);
      setReady(true);
    };
    void load();
    const t = window.setInterval(() => void load(), pollMs);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [pollMs]);
  return { run, ready };
}

// ------------------------------------------------------------------ small atoms

export function Card({
  title,
  meta,
  className,
  bodyClassName,
  children,
}: {
  title?: ReactNode;
  meta?: ReactNode;
  className?: string;
  bodyClassName?: string;
  children: ReactNode;
}) {
  return (
    <section className={cn("min-w-0 overflow-hidden rounded-md border border-border bg-surface", className)}>
      {(title || meta) && (
        <header className="flex min-h-10 flex-wrap items-center justify-between gap-2 border-b border-border/80 px-4 py-2">
          <div className="flex min-w-0 items-center gap-2 text-t4 font-semibold tracking-tight text-foreground">{title}</div>
          {meta && <div className="flex flex-wrap items-center gap-1.5">{meta}</div>}
        </header>
      )}
      <div className={cn("min-w-0 p-3.5", bodyClassName)}>{children}</div>
    </section>
  );
}

const TONE_CLASS = {
  ok: "bg-ok/12 text-ok border-ok/30",
  warn: "bg-warn/12 text-warn border-warn/30",
  bad: "bg-bad/12 text-bad border-bad/35",
  muted: "bg-white/[0.04] text-muted-foreground border-white/[0.1]",
  info: "bg-primary/12 text-primary border-primary/30",
} as const;

export function Pill({ tone, children, dot }: { tone: keyof typeof TONE_CLASS; children: ReactNode; dot?: boolean }) {
  return (
    <span className={cn("inline-flex h-5 items-center gap-1.5 whitespace-nowrap rounded border px-1.5 font-mono text-t1 font-medium", TONE_CLASS[tone])}>
      {dot && <span className="size-1.5 rounded-xs bg-current" />}
      {children}
    </span>
  );
}

export function EnvBadge({ env }: { env: "demo" | "paper" | "live" }) {
  const map = {
    demo: { label: "OKX 模擬盤", cls: "text-sky-300 border-sky-400/35 bg-sky-400/10" },
    paper: { label: "本機", cls: "text-zinc-300 border-zinc-400/30 bg-zinc-400/10" },
    live: { label: "實盤（鎖）", cls: "text-bad border-bad/40 bg-bad/10" },
  }[env];
  return <span className={cn("inline-flex h-5 items-center whitespace-nowrap rounded-md border px-1.5 text-t1 font-medium", map.cls)}>{map.label}</span>;
}

export function StatusPill({ instance }: { instance: StrategyInstance }) {
  const s = instanceStatus(instance);
  return (
    <Pill tone={s.tone} dot={s.tone === "ok"}>
      {s.label}
    </Pill>
  );
}

function signTone(v: string | null | undefined): string {
  const n = toPlotNumber(v ?? null);
  if (!Number.isFinite(n) || n === 0) return "text-foreground";
  return n > 0 ? "text-up" : "text-down";
}

export function Money({ value, sign, digits = 2, className }: { value: string | null | undefined; sign?: boolean; digits?: number; className?: string }) {
  return (
    <span className={cn("font-mono tabular-nums", sign && signTone(value), className)}>
      {formatDecimal(value ?? null, { digits, sign }, "—")}
    </span>
  );
}

export function KpiTile({
  label,
  value,
  sub,
  spark,
  sparkColor = "var(--primary)",
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  spark?: number[];
  sparkColor?: string;
}) {
  return (
    <div className="relative min-w-0 overflow-hidden rounded-md border border-border bg-surface px-3.5 py-3 sm:px-4">
      <div className="text-t2 text-muted-foreground">{label}</div>
      <div className="mt-1 text-lg sm:text-xl font-semibold leading-tight tracking-tight text-foreground">{value}</div>
      {sub && <div className="mt-0.5 text-t2 text-muted-foreground">{sub}</div>}
      {spark && spark.length > 1 && (
        <div className="pointer-events-none mt-2 h-6 w-full opacity-80 sm:absolute sm:bottom-2 sm:right-3 sm:mt-0 sm:h-9 sm:w-28">
          <Sparkline points={spark} color={sparkColor} />
        </div>
      )}
    </div>
  );
}

export function Sparkline({ points, color = "var(--primary)" }: { points: number[]; color?: string }) {
  const valid = points.filter((p) => Number.isFinite(p));
  if (valid.length < 2) return null;
  const min = Math.min(...valid);
  const max = Math.max(...valid);
  const span = max - min || 1;
  const w = 100;
  const h = 30;
  const d = valid
    .map((p, i) => `${i === 0 ? "M" : "L"}${((i / (valid.length - 1)) * w).toFixed(2)},${(h - ((p - min) / span) * (h - 4) - 2).toFixed(2)}`)
    .join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="h-full w-full overflow-visible">
      <path d={d} fill="none" stroke={color} strokeWidth={1.6} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  );
}

export function useNow(intervalMs = 30000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(t);
  }, [intervalMs]);
  return now;
}

export function untilText(iso: string | null | undefined, now: number): string {
  const t = isoMs(iso);
  if (t === null) return "—";
  const diff = t - now;
  if (diff <= 60_000) return "即將執行";
  const h = Math.floor(diff / 3_600_000);
  const m = Math.floor((diff % 3_600_000) / 60_000);
  return h > 0 ? `${h} 時 ${m} 分後` : `${m} 分後`;
}

export function shareNotional(inst: StrategyInstance, marks?: Record<string, string>): number {
  let total = 0;
  for (const [k, q] of Object.entries(inst.last_qty ?? {})) {
    const px = toPlotNumber(marks?.[k] ?? inst.last_marks?.[k] ?? null);
    const qty = toPlotNumber(q);
    if (Number.isFinite(px) && Number.isFinite(qty)) total += Math.abs(qty * px);
  }
  return total;
}

function fmtUsd(n: number, digits = 0): string {
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

function coinOf(inst: string): string {
  return inst.replace("-USDT-SWAP", "").replace("-USDT", " 現貨");
}

// ------------------------------------------------------------------ charts

type SeriesPoint = [string, string];

export function EquityAreaChart({ points, height = 220, color = "var(--primary)", valueLabel = "權益" }: { points: SeriesPoint[]; height?: number; color?: string; valueLabel?: string }) {
  const rows = useMemo(
    () =>
      points
        .map(([ts, v]) => ({ t: isoMs(ts) ?? 0, v: toPlotNumber(v) }))
        .filter((r) => r.t > 0 && Number.isFinite(r.v)),
    [points],
  );
  if (rows.length < 2) {
    return (
      <div style={{ height }} className="flex items-center justify-center text-t3 text-muted-foreground">
        還在累積資料（每 5 分鐘一點）
      </div>
    );
  }
  const gid = `eq-${valueLabel}`;
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id={gid} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.28} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke="rgba(255,255,255,0.05)" vertical={false} />
          <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(t) => formatDateTime(t)} tick={{ fontSize: 10, fill: "var(--muted-foreground)" }} axisLine={false} tickLine={false} minTickGap={48} />
          <YAxis domain={["auto", "auto"]} tick={{ fontSize: 10, fill: "var(--muted-foreground)" }} axisLine={false} tickLine={false} width={56} tickFormatter={(v) => fmtUsd(Number(v))} />
          <Tooltip
            contentStyle={{ background: "var(--popover)", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 12, fontSize: 12 }}
            labelFormatter={(t) => formatDateTime(Number(t))}
            formatter={(v: number) => [fmtUsd(v, 2), valueLabel]}
          />
          <Area type="monotone" dataKey="v" stroke={color} strokeWidth={2} fill={`url(#${gid})`} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

export function StrategyPnlChart({ instances, height = 220 }: { instances: StrategyInstance[]; height?: number }) {
  const { rows, keys } = useMemo(() => {
    const keys = instances.filter((i) => (i.pnl_curve ?? []).length > 1).map((i) => i.strategy_id);
    const map = new Map<number, Record<string, number>>();
    for (const i of instances) {
      for (const [ts, v] of i.pnl_curve ?? []) {
        const t = isoMs(ts);
        if (t === null) continue;
        const bucket = Math.round(t / 300_000) * 300_000;
        const row = map.get(bucket) ?? { t: bucket };
        row[i.strategy_id] = toPlotNumber(v);
        map.set(bucket, row);
      }
    }
    const sorted = [...map.values()].sort((a, b) => a.t - b.t);
    const last: Record<string, number> = {};
    for (const r of sorted) {
      for (const k of keys) {
        if (r[k] === undefined && last[k] !== undefined) r[k] = last[k];
        if (r[k] !== undefined) last[k] = r[k];
      }
    }
    return { rows: sorted, keys };
  }, [instances]);
  if (rows.length < 2 || keys.length === 0) {
    return (
      <div style={{ height }} className="flex items-center justify-center text-t3 text-muted-foreground">
        策略啟用後每 5 分鐘記一點損益
      </div>
    );
  }
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid stroke="rgba(255,255,255,0.05)" vertical={false} />
          <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(t) => formatDateTime(t)} tick={{ fontSize: 10, fill: "var(--muted-foreground)" }} axisLine={false} tickLine={false} minTickGap={48} />
          <YAxis tick={{ fontSize: 10, fill: "var(--muted-foreground)" }} axisLine={false} tickLine={false} width={48} tickFormatter={(v) => fmtUsd(Number(v))} />
          <Tooltip
            contentStyle={{ background: "var(--popover)", border: "1px solid rgba(255,255,255,0.12)", borderRadius: 12, fontSize: 12 }}
            labelFormatter={(t) => formatDateTime(Number(t))}
            formatter={(v: number, name: string) => [fmtUsd(v, 2), STRATEGY_SHORT[name] ?? name]}
          />
          {keys.map((k) => (
            <Line key={k} type="monotone" dataKey={k} stroke={STRATEGY_COLOR[k] ?? "#a1a1aa"} strokeWidth={2} dot={false} isAnimationActive={false} connectNulls />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export interface DonutSlice {
  key: string;
  label: string;
  value: number;
  color: string;
  sub?: string;
}

export function Donut({ slices, center, centerSub, size = 168 }: { slices: DonutSlice[]; center: ReactNode; centerSub?: ReactNode; size?: number }) {
  const total = slices.reduce((a, s) => a + Math.max(0, s.value), 0);
  const r = 70;
  const c = 2 * Math.PI * r;
  let acc = 0;
  return (
    <div className="flex flex-wrap items-center gap-4">
      <div className="relative shrink-0" style={{ width: size, height: size }}>
        <svg viewBox="0 0 180 180" className="h-full w-full -rotate-90">
          <circle cx={90} cy={90} r={r} fill="none" stroke="rgba(255,255,255,0.06)" strokeWidth={14} />
          {total > 0 &&
            slices.map((s) => {
              const len = (Math.max(0, s.value) / total) * c;
              const gap = slices.length > 1 ? Math.min(2.5, len / 3) : 0;
              const el = (
                <circle
                  key={s.key}
                  cx={90}
                  cy={90}
                  r={r}
                  fill="none"
                  stroke={s.color}
                  strokeWidth={14}
                  strokeDasharray={`${Math.max(0, len - gap)} ${c}`}
                  strokeDashoffset={-acc}
                />
              );
              acc += len;
              return el;
            })}
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
          <div className="font-mono text-base font-semibold tabular-nums text-foreground">{center}</div>
          {centerSub && <div className="text-t1 text-muted-foreground">{centerSub}</div>}
        </div>
      </div>
      <ul className="min-w-[150px] flex-1 space-y-1.5">
        {slices.length === 0 && <li className="text-t3 text-muted-foreground">沒有部位</li>}
        {slices.map((s) => (
          <li key={s.key} className="flex items-center justify-between gap-3 text-t3">
            <span className="flex min-w-0 items-center gap-2">
              <span className="size-2.5 shrink-0 rounded-sm" style={{ background: s.color }} />
              <span className="min-w-0 break-words text-foreground/90">{s.label}</span>
            </span>
            <span className="shrink-0 font-mono tabular-nums text-muted-foreground">
              {total > 0 ? `${((Math.max(0, s.value) / total) * 100).toFixed(0)}%` : "—"}
              {s.sub && <span className="ml-2 text-foreground/80">{s.sub}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

const COIN_PALETTE = ["#e8b45e", "#7faee2", "#8b8df8", "#10b981", "#f59e0b", "#f472b6", "#22d3ee", "#a3e635", "#fb7185", "#c084fc"];

export function ExposureCard({ data, className }: { data: InstancesResponse; className?: string }) {
  const [view, setView] = useState<"coin" | "strategy" | "margin">("strategy");
  const account = data.account;
  const slices = useMemo<DonutSlice[]>(() => {
    if (view === "coin") {
      return (account?.positions ?? [])
        .map((p, i) => ({
          key: p.inst_id,
          label: `${coinOf(p.inst_id)} ${toPlotNumber(p.qty) >= 0 ? "多" : "空"}`,
          value: toPlotNumber(p.notional_usdt),
          color: COIN_PALETTE[i % COIN_PALETTE.length],
          sub: fmtUsd(toPlotNumber(p.notional_usdt)),
        }))
        .sort((a, b) => b.value - a.value);
    }
    if (view === "strategy") {
      const out: DonutSlice[] = data.instances
        .map((i) => {
          const v = shareNotional(i, account?.marks);
          return { key: i.strategy_id, label: STRATEGY_SHORT[i.strategy_id] ?? i.label, value: v, color: STRATEGY_COLOR[i.strategy_id] ?? "#a1a1aa", sub: fmtUsd(v) };
        })
        .filter((s) => s.value > 0);
      const accountGross = (account?.positions ?? []).reduce((a, p) => a + Math.abs(toPlotNumber(p.notional_usdt)), 0);
      const other = accountGross - out.reduce((a, s) => a + s.value, 0);
      if (other > 1) out.push({ key: "other", label: "其他（單幣 Bot／互相抵銷）", value: other, color: STRATEGY_COLOR.other, sub: fmtUsd(other) });
      return out;
    }
    const eq = toPlotNumber(account?.equity_usdt ?? null);
    const used = toPlotNumber(account?.imr_usdt ?? null);
    if (!Number.isFinite(eq) || eq <= 0) return [];
    return [
      { key: "used", label: "已用保證金", value: Math.max(0, used), color: "#e8b45e", sub: fmtUsd(used, 2) },
      { key: "free", label: "可用", value: Math.max(0, eq - used), color: "#3f3f46", sub: fmtUsd(eq - used, 2) },
    ];
  }, [view, account, data.instances]);
  const gross = slices.reduce((a, s) => a + s.value, 0);
  return (
    <Card
      className={className}
      title="曝險與保證金"
      meta={
        <SegTabs
          value={view}
          onChange={(v) => setView(v as typeof view)}
          items={[
            { id: "strategy", label: "按策略" },
            { id: "coin", label: "按幣種" },
            { id: "margin", label: "保證金" },
          ]}
        />
      }
    >
      {!account ? (
        <EmptyHint text="還沒有帳戶快照，按右上「更新帳戶」或等 5 分鐘自動更新" />
      ) : (
        <Donut
          slices={slices}
          center={view === "margin" ? `${formatDecimal(account.margin_usage_pct, { digits: 1 })}%` : fmtUsd(gross)}
          centerSub={view === "margin" ? "保證金使用率" : "持倉價值 USDT"}
        />
      )}
    </Card>
  );
}

export function SegTabs({ value, onChange, items }: { value: string; onChange: (v: string) => void; items: Array<{ id: string; label: ReactNode }> }) {
  return (
    <div role="tablist" className="inline-flex items-center gap-0.5 rounded-md border border-border bg-background/80 p-0.5 select-none">
      {items.map((it) => (
        <button
          key={it.id}
          type="button"
          role="tab"
          aria-selected={value === it.id}
          onClick={() => onChange(it.id)}
          className={cn(
            "cursor-pointer whitespace-nowrap rounded border px-2 py-0.5 font-mono text-t2 leading-snug transition-colors tabular-nums",
            value === it.id
              ? "border-primary/50 bg-primary/15 text-primary font-semibold shadow-xs"
              : "border-transparent text-muted-foreground hover:bg-white/[0.04] hover:text-foreground",
          )}
        >
          {it.label}
        </button>
      ))}
    </div>
  );
}

export function EmptyHint({ text }: { text: string }) {
  return <div className="flex min-h-24 items-center justify-center px-3 text-center text-t3 text-muted-foreground">{text}</div>;
}

// ------------------------------------------------------------------ tables

const ORDER_STATE_ZH: Record<string, string> = {
  FILLED: "成交",
  PARTIAL: "部分成交",
  LIVE: "掛單中",
  CANCELED: "未成交已撤",
  REJECTED: "被拒",
  UNKNOWN: "結果不明",
  SUBMITTING: "送出中",
};

export function reasonZh(reason: string | undefined): string {
  if (!reason) return "";
  if (reason.includes("50124")) return "金鑰沒有這個市場的交易權限";
  if (reason === "filled" || reason === "canceled") return "";
  return reason.length > 36 ? `${reason.slice(0, 36)}…` : reason;
}

export function heldPositions(data: InstancesResponse) {
  return data.attribution.filter((row) => row.position && toPlotNumber(row.qty) !== 0);
}

export function PositionsCard({ data, filter, className }: { data: InstancesResponse; filter?: string; className?: string }) {
  const [tab, setTab] = useState<"pos" | "orders" | "algos">("pos");
  const account = data.account;
  const rows = heldPositions(data).filter((a) => !filter || a.shares.some((s) => s.strategy_id === filter));
  return (
    <Card
      className={className}
      title="持倉與委託"
      meta={
        <SegTabs
          value={tab}
          onChange={(v) => setTab(v as typeof tab)}
          items={[
            { id: "pos", label: `持倉 ${rows.length}` },
            { id: "orders", label: `掛單 ${account?.pending_orders.length ?? 0}` },
            { id: "algos", label: `保底停損 ${account?.algo_orders.length ?? 0}` },
          ]}
        />
      }
      bodyClassName="p-0"
    >
      {/* 手機版：原生持倉／掛單／停損卡片列，無橫向截斷 */}
      <div className="md:hidden">
        {tab === "pos" && (
          rows.length === 0 ? (
            <EmptyHint text={account ? "目前沒有部位" : "還沒有帳戶快照"} />
          ) : (
            <div className="divide-y divide-white/[0.05]">
              {rows.map((r) => {
                const q = toPlotNumber(r.qty);
                const p = r.position;
                const spot = account?.spot.find((asset) => `${asset.ccy}-USDT` === r.inst_id);
                const sideText = spot ? "Spot" : q > 0 ? "Long" : "Short";
                return (
                  <div key={r.inst_id} className="space-y-2 px-3.5 py-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="font-semibold text-t3 text-foreground truncate">{r.inst_id}</span>
                        <span
                          className={cn(
                            "shrink-0 rounded px-1.5 py-0.5 text-t1 font-semibold",
                            spot
                              ? "bg-white/[0.06] text-muted-foreground"
                              : q > 0
                                ? "bg-up/15 text-up"
                                : "bg-down/15 text-down",
                          )}
                        >
                          {sideText}
                        </span>
                      </div>
                      <div className="text-right font-mono text-t3 font-semibold tabular-nums shrink-0">
                        {p ? <Money value={p.upl_usdt} sign /> : "—"}
                      </div>
                    </div>
                    <div className="grid grid-cols-2 gap-2 rounded-lg bg-white/[0.02] px-2.5 py-1.5 text-t1 font-mono tabular-nums">
                      <div>
                        <span className="font-sans text-muted-foreground">均價 </span>
                        <span className="text-foreground/90">{p ? formatDecimal(p.avg_px, { digits: 4 }, "—") : "—"}</span>
                      </div>
                      <div className="text-right">
                        <span className="font-sans text-muted-foreground">價值 </span>
                        <span className="text-foreground/90">
                          {spot ? `${formatDecimal(spot.eq_usd, { digits: 2 }, "—")} USD` : positionValueUsdt(p?.notional_usdt)}
                        </span>
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {r.shares.map((s) => (
                        <span key={s.strategy_id} className="inline-flex items-center gap-1 whitespace-nowrap rounded-md bg-white/[0.04] px-1.5 py-0.5 text-t1">
                          <span className="size-1.5 rounded-full" style={{ background: STRATEGY_COLOR[s.strategy_id] }} />
                          {STRATEGY_SHORT[s.strategy_id] ?? s.strategy_id}
                          <span className="font-mono text-muted-foreground">{formatDecimal(s.qty, { digits: 4, sign: true })}</span>
                        </span>
                      ))}
                      {Math.abs(toPlotNumber(r.other_qty)) > 1e-9 && (
                        <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-md bg-white/[0.04] px-1.5 py-0.5 text-t1 text-muted-foreground">
                          其他 <span className="font-mono">{formatDecimal(r.other_qty, { digits: 4, sign: true })}</span>
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )
        )}
        {tab === "orders" && (
          (account?.pending_orders ?? []).length === 0 ? (
            <EmptyHint text="目前沒有未成交掛單" />
          ) : (
            <div className="divide-y divide-white/[0.05]">
              {(account?.pending_orders ?? []).map((o) => (
                <div key={o.cl_ord_id || `${o.inst_id}-${o.c_time}`} className="space-y-1.5 px-3.5 py-3 text-t2">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-semibold text-foreground truncate">{o.inst_id}</span>
                      <span className={cn("text-t1 font-semibold", o.side === "buy" ? "text-up" : "text-down")}>
                        {o.side === "buy" ? "Buy" : "Sell"}
                      </span>
                      <span className="text-t1 text-muted-foreground">{o.ord_type}</span>
                    </div>
                    <span className="font-mono text-foreground shrink-0">{o.px || "市價"}</span>
                  </div>
                  <div className="flex items-center justify-between text-t1 text-muted-foreground font-mono">
                    <span>數量 {o.sz} / 已成 {o.filled || "0"}</span>
                    <span>{o.c_time ? formatDateTime(Number(o.c_time)) : "—"}</span>
                  </div>
                </div>
              ))}
            </div>
          )
        )}
        {tab === "algos" && (
          (account?.algo_orders ?? []).length === 0 ? (
            <EmptyHint text="沒有交易所端條件單" />
          ) : (
            <div className="divide-y divide-white/[0.05]">
              {(account?.algo_orders ?? []).map((a) => (
                <div key={a.algo_cl_ord_id || `${a.inst_id}-${a.trigger_px}`} className="space-y-1.5 px-3.5 py-3 text-t2">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-semibold text-foreground truncate">{a.inst_id}</span>
                      <span className={cn("text-t1 font-semibold", a.side === "buy" ? "text-up" : "text-down")}>
                        {a.side === "buy" ? "Buy" : "Sell"}
                      </span>
                      <span className="text-t1 text-muted-foreground">{a.ord_type}</span>
                    </div>
                    <span className="font-mono text-foreground shrink-0">觸發 {a.trigger_px || "—"}</span>
                  </div>
                  <div className="text-t1 text-muted-foreground font-mono">
                    數量 {a.sz || (a.close_fraction ? `整倉 ${a.close_fraction}` : "—")}
                  </div>
                </div>
              ))}
            </div>
          )
        )}
      </div>

      {/* 桌機版完整表格 */}
      <div className="hidden overflow-x-auto md:block">
        {tab === "pos" && (
          <table className="w-full min-w-[540px] text-left text-t3">
            <thead className="text-t1 text-muted-foreground whitespace-nowrap">
              <tr className="border-b border-white/[0.06]">
                <th className="px-4 py-2 font-medium">商品</th>
                <th className="px-2 py-2 font-medium">方向</th>
                <th className="px-2 py-2 text-right font-medium">均價</th>
                <th className="px-2 py-2 text-right font-medium">持倉價值</th>
                <th className="px-2 py-2 text-right font-medium">未實現損益</th>
                <th className="px-4 py-2 font-medium">屬於哪個策略</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.04]">
              {rows.length === 0 && (
                <tr>
                  <td colSpan={6}>
                    <EmptyHint text={account ? "目前沒有部位" : "還沒有帳戶快照"} />
                  </td>
                </tr>
              )}
              {rows.map((r) => {
                const q = toPlotNumber(r.qty);
                const p = r.position;
                const spot = account?.spot.find((asset) => `${asset.ccy}-USDT` === r.inst_id);
                return (
                  <tr key={r.inst_id} className="hover:bg-white/[0.02]">
                    <td className="px-4 py-2 font-medium text-foreground whitespace-nowrap">{r.inst_id}</td>
                    <td className={cn("px-2 py-2 whitespace-nowrap", q > 0 ? "text-up" : q < 0 ? "text-down" : "text-muted-foreground")}>{spot ? "Spot" : q > 0 ? "Long" : "Short"}</td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums whitespace-nowrap">{p ? formatDecimal(p.avg_px, { digits: 4 }, "—") : "—"}</td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums whitespace-nowrap">{spot ? `${formatDecimal(spot.eq_usd, { digits: 2 }, "—")} USD` : positionValueUsdt(p?.notional_usdt)}</td>
                    <td className="px-2 py-2 text-right whitespace-nowrap">{p ? <Money value={p.upl_usdt} sign /> : "—"}</td>
                    <td className="px-4 py-2">
                      <div className="flex flex-wrap gap-1">
                        {r.shares.map((s) => (
                          <span key={s.strategy_id} className="inline-flex items-center gap-1 whitespace-nowrap rounded-md bg-white/[0.04] px-1.5 py-0.5 text-t1">
                            <span className="size-1.5 rounded-full" style={{ background: STRATEGY_COLOR[s.strategy_id] }} />
                            {STRATEGY_SHORT[s.strategy_id] ?? s.strategy_id}
                            <span className="font-mono text-muted-foreground">{formatDecimal(s.qty, { digits: 4, sign: true })}</span>
                          </span>
                        ))}
                        {Math.abs(toPlotNumber(r.other_qty)) > 1e-9 && (
                          <span className="inline-flex items-center gap-1 rounded-md bg-white/[0.04] px-1.5 py-0.5 text-t1 text-muted-foreground">
                            其他 <span className="font-mono">{formatDecimal(r.other_qty, { digits: 4, sign: true })}</span>
                          </span>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {tab === "orders" && (
          <table className="w-full text-left text-t3">
            <thead className="text-t1 text-muted-foreground">
              <tr className="border-b border-white/[0.06]">
                <th className="px-4 py-2 font-medium">商品</th>
                <th className="px-2 py-2 font-medium">方向</th>
                <th className="px-2 py-2 font-medium">類型</th>
                <th className="px-2 py-2 text-right font-medium">價格</th>
                <th className="px-2 py-2 text-right font-medium">數量 / 已成交</th>
                <th className="px-4 py-2 font-medium">時間</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.04]">
              {(account?.pending_orders ?? []).length === 0 && (
                <tr>
                  <td colSpan={6}>
                    <EmptyHint text="沒有掛單（調倉單通常幾秒內成交或撤掉）" />
                  </td>
                </tr>
              )}
              {(account?.pending_orders ?? []).map((o) => (
                <tr key={o.cl_ord_id || `${o.inst_id}-${o.c_time}`}>
                  <td className="px-4 py-2 text-foreground">{o.inst_id}</td>
                  <td className={cn("px-2 py-2", o.side === "buy" ? "text-up" : "text-down")}>{o.side === "buy" ? "Buy" : "Sell"}</td>
                  <td className="px-2 py-2 text-muted-foreground">{o.ord_type}</td>
                  <td className="px-2 py-2 text-right font-mono">{o.px || "市價"}</td>
                  <td className="px-2 py-2 text-right font-mono">
                    {o.sz} / {o.filled || "0"}
                  </td>
                  <td className="px-4 py-2 text-muted-foreground">{o.c_time ? formatDateTime(Number(o.c_time)) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {tab === "algos" && (
          <table className="w-full text-left text-t3">
            <thead className="text-t1 text-muted-foreground">
              <tr className="border-b border-white/[0.06]">
                <th className="px-4 py-2 font-medium">商品</th>
                <th className="px-2 py-2 font-medium">類型</th>
                <th className="px-2 py-2 font-medium">方向</th>
                <th className="px-2 py-2 text-right font-medium">觸發價</th>
                <th className="px-4 py-2 text-right font-medium">數量</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.04]">
              {(account?.algo_orders ?? []).length === 0 && (
                <tr>
                  <td colSpan={5}>
                    <EmptyHint text="沒有交易所端條件單" />
                  </td>
                </tr>
              )}
              {(account?.algo_orders ?? []).map((a) => (
                <tr key={a.algo_cl_ord_id || `${a.inst_id}-${a.trigger_px}`}>
                  <td className="px-4 py-2 text-foreground">{a.inst_id}</td>
                  <td className="px-2 py-2 text-muted-foreground">{a.ord_type}</td>
                  <td className={cn("px-2 py-2", a.side === "buy" ? "text-up" : "text-down")}>{a.side === "buy" ? "Buy" : "Sell"}</td>
                  <td className="px-2 py-2 text-right font-mono">{a.trigger_px || "—"}</td>
                  <td className="px-4 py-2 text-right font-mono">{a.sz || (a.close_fraction ? `整倉 ${a.close_fraction}` : "—")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </Card>
  );
}

export function ActivityCard({ data, limit = 12, className }: { data: InstancesResponse; limit?: number; className?: string }) {
  const [tab, setTab] = useState<"fills" | "events">("fills");
  return (
    <Card
      className={className}
      title="成交與事件"
      meta={
        <SegTabs
          value={tab}
          onChange={(v) => setTab(v as typeof tab)}
          items={[
            { id: "fills", label: "最近成交" },
            { id: "events", label: "事件" },
          ]}
        />
      }
      bodyClassName="p-0"
    >
      {tab === "fills" ? (
        <>
          {/* 手機版：原生緊湊成交明細列，完整無截斷 */}
          <div className="md:hidden">
            {data.recent_orders.length === 0 ? (
              <EmptyHint text="還沒有成交" />
            ) : (
              <div className="max-h-[400px] overflow-y-auto overscroll-contain divide-y divide-white/[0.05]">
                {data.recent_orders.slice(0, limit).map((o) => (
                  <div key={o.cl_ord_id} className="space-y-1.5 px-3.5 py-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="font-semibold text-t3 text-foreground truncate">{o.inst_id}</span>
                        <span
                          className={cn(
                            "shrink-0 rounded px-1.5 py-0.5 text-t1 font-semibold",
                            o.side === "buy" ? "bg-up/15 text-up" : "bg-down/15 text-down",
                          )}
                        >
                          {o.side === "buy" ? "Buy" : "Sell"}
                        </span>
                      </div>
                      <span
                        className={cn(
                          "shrink-0 whitespace-nowrap text-t2 font-medium",
                          o.state === "FILLED" ? "text-ok" : o.state === "REJECTED" || o.state === "UNKNOWN" ? "text-bad" : "text-muted-foreground",
                        )}
                      >
                        {ORDER_STATE_ZH[o.state] ?? o.state}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 text-t1 font-mono tabular-nums text-muted-foreground">
                      <span>
                        成 {formatDecimal(o.filled_qty, { digits: 4 }, "0")} / {formatDecimal(o.requested_qty, { digits: 4 }, "0")}
                        {toPlotNumber(o.avg_px) > 0 ? ` · @ ${formatDecimal(o.avg_px, { digits: 4 })}` : ""}
                      </span>
                      <span className="shrink-0">{formatDateTime(isoMs(o.ts_utc))}</span>
                    </div>
                    {reasonZh(o.reason) && <div className="text-t1 text-muted-foreground">{reasonZh(o.reason)}</div>}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 桌機版完整表格 */}
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[460px] text-left text-t3">
              <thead className="text-t1 text-muted-foreground whitespace-nowrap">
                <tr className="border-b border-white/[0.06]">
                  <th className="px-4 py-2 font-medium">時間</th>
                  <th className="px-2 py-2 font-medium">商品</th>
                  <th className="px-2 py-2 font-medium">方向</th>
                  <th className="px-2 py-2 text-right font-medium">成交 / 要求</th>
                  <th className="px-2 py-2 text-right font-medium">均價</th>
                  <th className="px-4 py-2 font-medium">結果</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.04]">
                {data.recent_orders.length === 0 && (
                  <tr>
                    <td colSpan={6}>
                      <EmptyHint text="還沒有成交" />
                    </td>
                  </tr>
                )}
                {data.recent_orders.slice(0, limit).map((o) => (
                  <tr key={o.cl_ord_id}>
                    <td className="px-4 py-2 text-muted-foreground whitespace-nowrap">{formatDateTime(isoMs(o.ts_utc))}</td>
                    <td className="px-2 py-2 text-foreground whitespace-nowrap">{o.inst_id}</td>
                    <td className={cn("px-2 py-2 whitespace-nowrap", o.side === "buy" ? "text-up" : "text-down")}>{o.side === "buy" ? "Buy" : "Sell"}</td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums whitespace-nowrap">
                      {formatDecimal(o.filled_qty, { digits: 4 }, "0")} / {formatDecimal(o.requested_qty, { digits: 4 }, "0")}
                    </td>
                    <td className="px-2 py-2 text-right font-mono tabular-nums whitespace-nowrap">{toPlotNumber(o.avg_px) > 0 ? formatDecimal(o.avg_px, { digits: 4 }) : "—"}</td>
                    <td className="px-4 py-2 whitespace-nowrap">
                      <span className={cn("whitespace-nowrap", o.state === "FILLED" ? "text-ok" : o.state === "REJECTED" || o.state === "UNKNOWN" ? "text-bad" : "text-muted-foreground")}>
                        {ORDER_STATE_ZH[o.state] ?? o.state}
                      </span>
                      {reasonZh(o.reason) && <span className="ml-2 text-t2 text-muted-foreground">{reasonZh(o.reason)}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <ul className="divide-y divide-white/[0.04]">
          {data.events.length === 0 && (
            <li>
              <EmptyHint text="還沒有事件" />
            </li>
          )}
          {data.events.slice(0, limit).map((e) => (
            <li key={e.id} className="flex items-start gap-3 px-4 py-2 text-t3">
              <span className={cn("mt-1.5 size-1.5 shrink-0 rounded-full", e.level === "error" ? "bg-bad" : e.level === "warn" ? "bg-warn" : "bg-primary")} />
              <span className="w-24 shrink-0 text-muted-foreground">{formatDateTime(isoMs(e.ts_utc))}</span>
              <span className="min-w-0 text-foreground/90">{e.title}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ actions & dialogs

export function InstanceActions({
  instance,
  onChanged,
  size = "sm",
  usedPct,
  iconOnly = true,
}: {
  instance: StrategyInstance;
  onChanged: () => void;
  size?: "sm" | "md";
  usedPct?: string;
  iconOnly?: boolean;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [stopOpen, setStopOpen] = useState(false);
  const [enableOpen, setEnableOpen] = useState(false);
  const run = async (key: string, fn: () => Promise<{ ok: boolean; error?: string }>, okText: string) => {
    setBusy(key);
    try {
      const res = await fn();
      if (res.ok) toast.success(okText);
      else toast.error(res.error ? `已改狀態，但這次調倉沒成功：${res.error}` : "已改狀態，但這次調倉沒成功");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
      onChanged();
    }
  };
  // touch-hit：觸控裝置上把點擊熱區撐到 44×44，外觀不變（omnikit-mobile-web 觸控目標）
  const btn = iconOnly
    ? size === "md"
      ? "touch-hit size-8 justify-center"
      : "touch-hit size-7 justify-center"
    : size === "md"
      ? "touch-hit h-8 px-3 text-t3"
      : "touch-hit h-7 px-2.5 text-t2";
  const keepHeld = instance.state === "stopped" && instance.stop_mode === "keep" && Object.keys(instance.last_qty ?? {}).length > 0;
  return (
    <div className="flex shrink-0 flex-nowrap items-center gap-1.5 [@media(pointer:coarse)]:gap-4" onClick={(e) => e.stopPropagation()}>
      {instance.state === "stopped" && (
        <V2Tooltip label="啟用並開始每日自動調倉" side="top">
          <button
            type="button"
            aria-label="啟用策略"
            onClick={() => setEnableOpen(true)}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-primary/60 bg-primary/15 font-semibold text-primary hover:bg-primary/25 transition-colors",
              btn,
            )}
          >
            <Play className="size-3.5" />
            {!iconOnly && <span>啟用</span>}
          </button>
        </V2Tooltip>
      )}
      {instance.state === "running" && (
        <V2Tooltip label="暫停自動調倉" desc="部位留著不動" side="top">
          <button
            type="button"
            disabled={!!busy}
            aria-label="暫停策略"
            onClick={() => run("pause", () => instancesApi.pause(instance.strategy_id), "已暫停：部位留著、不再調倉")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-border bg-background/80 font-medium text-foreground/90 hover:border-warn/60 hover:text-warn disabled:opacity-50 transition-colors",
              btn,
            )}
          >
            {busy === "pause" ? <Loader2 className="size-3.5 animate-spin" /> : <Pause className="size-3.5" />}
            {!iconOnly && <span>暫停</span>}
          </button>
        </V2Tooltip>
      )}
      {instance.state === "paused" && (
        <V2Tooltip label="繼續每日自動調倉" side="top">
          <button
            type="button"
            disabled={!!busy}
            aria-label="繼續策略"
            onClick={() => run("resume", () => instancesApi.resume(instance.strategy_id), "已繼續運行並完成一次調倉")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-primary/60 bg-primary/15 font-semibold text-primary hover:bg-primary/25 disabled:opacity-50 transition-colors",
              btn,
            )}
          >
            {busy === "resume" ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
            {!iconOnly && <span>繼續</span>}
          </button>
        </V2Tooltip>
      )}
      {(instance.state !== "stopped" || keepHeld) && (
        <V2Tooltip label={keepHeld ? "平掉留著的部位" : "停止策略"} desc={keepHeld ? undefined : "可選平倉或保留部位"} side="top">
          <button
            type="button"
            disabled={!!busy}
            aria-label={keepHeld ? "平掉留著的部位" : "停止策略"}
            onClick={() => setStopOpen(true)}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-bad/40 bg-bad/10 font-medium text-bad hover:bg-bad/20 disabled:opacity-50 transition-colors",
              btn,
            )}
          >
            <Square className="size-3" />
            {!iconOnly && <span>{keepHeld ? "平掉留著的部位" : "停止"}</span>}
          </button>
        </V2Tooltip>
      )}
      <StopDialog instance={instance} open={stopOpen} onOpenChange={setStopOpen} onDone={onChanged} />
      <EnableDialog instance={instance} open={enableOpen} onOpenChange={setEnableOpen} onDone={onChanged} usedPct={usedPct} />
    </div>
  );
}

export function StopDialog({ instance, open, onOpenChange, onDone }: { instance: StrategyInstance; open: boolean; onOpenChange: (v: boolean) => void; onDone: () => void }) {
  const keepHeld = instance.state === "stopped" && instance.stop_mode === "keep";
  const [mode, setMode] = useState<StopMode>("flatten");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    try {
      const res = await instancesApi.stop(instance.strategy_id, keepHeld ? "flatten" : mode);
      if (res.ok) toast.success(mode === "keep" && !keepHeld ? "已停止，部位留著" : "已停止並平掉這個策略的部位");
      else toast.error(`已停止，但平倉沒完成：${res.error ?? res.rebalance?.halt_reason ?? "未知"}（排程會再試）`);
      onOpenChange(false);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
      onDone();
    }
  };
  const options: Array<{ id: StopMode; title: string; body: string }> = keepHeld
    ? [{ id: "flatten", title: "平掉留著的部位", body: "用市價平掉這個策略留下的份額，其他策略不受影響。" }]
    : [
        { id: "flatten", title: "停止並平倉", body: "只平這個策略自己的份額（市價），其他策略不受影響。" },
        { id: "keep", title: "只停止，部位留著", body: "不再調倉，部位先留著；之後可以在這裡一鍵平掉。" },
      ];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md rounded-md border-border bg-popover">
        <DialogTitle className="text-base">
          {keepHeld ? "平掉" : "停止"}「{STRATEGY_SHORT[instance.strategy_id] ?? instance.label}」
        </DialogTitle>
        <div className="space-y-2">
          {options.map((o) => (
            <button
              key={o.id}
              type="button"
              onClick={() => setMode(o.id)}
              className={cn(
                "w-full cursor-pointer rounded-md border px-3.5 py-2.5 text-left transition-colors",
                (keepHeld || mode === o.id) ? "border-primary/60 bg-primary/12" : "border-border/80 bg-background/50 hover:bg-white/[0.04]",
              )}
            >
              <div className="text-t4 font-semibold text-foreground">{o.title}</div>
              <div className="mt-0.5 text-t3 text-muted-foreground">{o.body}</div>
            </button>
          ))}
        </div>
        <div className="flex justify-end gap-2">
          <button type="button" onClick={() => onOpenChange(false)} className="h-8 cursor-pointer rounded-md border border-border px-3.5 text-t3 hover:bg-white/[0.05]">
            取消
          </button>
          <button type="button" disabled={busy} onClick={submit} className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md bg-bad px-3.5 text-t3 font-semibold text-white hover:bg-bad/90 disabled:opacity-60">
            {busy && <Loader2 className="size-3.5 animate-spin" />} 確認停止
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

const ALLOC_CHOICES = ["10", "20", "30", "40"];
const MULT_CHOICES = [
  { v: "1.0", label: "保守 1.0x" },
  { v: "1.5", label: "平衡 1.5x" },
  { v: "2.0", label: "積極 2.0x" },
];

export function EnableDialog({ instance, open, onOpenChange, onDone, usedPct }: { instance: StrategyInstance; open: boolean; onOpenChange: (v: boolean) => void; onDone: () => void; usedPct?: string }) {
  const isCarry = instance.strategy_id === "carry_3_spot_swap";
  const [alloc, setAlloc] = useState(instance.alloc_pct ? String(Math.round(Number(instance.alloc_pct))) : "30");
  const [mult, setMult] = useState(instance.multiplier ? String(Number(instance.multiplier).toFixed(1)) : "1.0");
  const [preview, setPreview] = useState<InstancePreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const reqId = useRef(0);
  const { enabled: showcase } = useShowcaseMode();
  useEffect(() => {
    if (!open || showcase) return;
    const id = ++reqId.current;
    const t = window.setTimeout(async () => {
      try {
        const p = await instancesApi.preview(instance.strategy_id, alloc, isCarry ? "1" : mult);
        if (id === reqId.current) setPreview(p);
      } catch (e) {
        if (id === reqId.current) setPreview(null);
        toast.error((e as Error).message);
      }
    }, 200);
    return () => window.clearTimeout(t);
  }, [open, alloc, mult, instance.strategy_id, isCarry, showcase]);
  useEffect(() => {
    if (!open) setConfirming(false);
  }, [open]);
  const blocked = (preview?.errors.length ?? 0) > 0 || !!preview?.spot_permission_missing;
  const submit = async () => {
    setBusy(true);
    try {
      const res = await instancesApi.start(instance.strategy_id, alloc, isCarry ? "1" : mult);
      if (res.ok) toast.success("已啟用，第一次調倉完成；之後每天 08:05 自動調倉，直到你按停止");
      else toast.error(`已啟用，但第一次調倉沒成功：${res.error ?? res.rebalance?.halt_reason ?? "未知"}（排程會再試）`);
      onOpenChange(false);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
      onDone();
    }
  };
  const card = preview?.history_card ?? instance.history_card;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92dvh] max-w-3xl overflow-y-auto rounded-md border-white/[0.1] bg-popover p-0" onInteractOutside={(e) => e.preventDefault()}>
        <div className="border-b border-white/[0.07] px-5 py-3.5">
          <DialogTitle className="text-base">啟用「{instance.meta?.name ?? instance.label}」</DialogTitle>
          <div className="mt-0.5 text-t3 text-muted-foreground">{instance.meta?.summary}</div>
        </div>
        <div className="grid gap-0 md:grid-cols-[1fr_300px]">
          <div className="space-y-4 px-5 py-4">
            <Step n={1} title="帳戶">
              <div className="flex flex-wrap gap-2">
                <Choice active>OKX 模擬盤 · {preview ? `權益 ${fmtUsd(toPlotNumber(preview.equity_usdt))} U` : showcase ? "預覽資料，不會送出操作" : "讀取中"}</Choice>
                <Choice disabled>OKX 實盤（鎖住）</Choice>
              </div>
              {preview?.equity_source === "config_total_capital" && <div className="mt-1.5 text-t2 text-warn">還沒有帳戶快照，先用設定本金估算。</div>}
            </Step>
            <Step n={2} title={isCarry ? "現貨占帳戶權益" : "資金占帳戶權益"}>
              <div className="flex flex-wrap items-center gap-2">
                {ALLOC_CHOICES.map((a) => (
                  <Choice key={a} active={alloc === a} onClick={() => setAlloc(a)}>
                    {a}%
                  </Choice>
                ))}
                <label className="inline-flex h-8 items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.03] px-2 text-t3">
                  <input value={alloc} onChange={(e) => setAlloc(e.target.value.replace(/[^\d.]/g, ""))} className="w-12 bg-transparent text-right font-mono outline-none" aria-label="自訂資金占比" />%
                </label>
              </div>
              <AllocBar used={toPlotNumber(preview?.alloc_used_by_others_pct ?? usedPct ?? "0")} mine={toPlotNumber(alloc)} />
            </Step>
            {!isCarry && (
              <Step n={3} title="倍率">
                <div className="flex flex-wrap gap-2">
                  {MULT_CHOICES.map((m) => (
                    <Choice key={m.v} active={mult === m.v} onClick={() => setMult(m.v)}>
                      {m.label}
                    </Choice>
                  ))}
                </div>
                <div className="mt-1.5 text-t2 text-muted-foreground">倍率乘在這個策略自己的部位上，不影響其他策略。</div>
              </Step>
            )}
          </div>
          <aside className="space-y-3 border-t border-white/[0.07] bg-white/[0.015] px-5 py-4 md:border-l md:border-t-0">
            <div className="text-t3 font-semibold text-foreground">預覽</div>
            <Row label="投入" value={preview ? `${fmtUsd(toPlotNumber(preview.capital_usdt))} U` : "—"} />
            <Row label="估算持倉價值（USDT）" value={preview ? `${fmtUsd(toPlotNumber(preview.gross_usdt))} U` : "—"} />
            <Row label="所需保證金" value={preview ? `${fmtUsd(toPlotNumber(preview.est_margin_usdt))} U` : "—"} />
            <Row label="自動調倉" value={instance.meta?.schedule ?? "每天 08:05"} />
            {card && <Row label="歷史回測" value={`${card.return_4y ?? "—"} · 回撤 ${card.mdd ?? "—"}`} />}
            <div>
              <div className="mb-1 text-t2 text-muted-foreground">第一次會建立的部位</div>
              <ul className="max-h-36 space-y-1 overflow-y-auto">
                {(preview?.legs ?? []).length === 0 && <li className="text-t2 text-muted-foreground">目前訊號不持倉（空手）</li>}
                {(preview?.legs ?? []).map((l) => (
                  <li key={l.inst_id} className="flex justify-between text-t2">
                    <span className={l.side === "long" ? "text-up" : "text-down"}>
                      {coinOf(l.inst_id)} {l.side === "long" ? "多" : "空"}
                    </span>
                    <span className="font-mono text-foreground/85">{fmtUsd(Math.abs(toPlotNumber(l.notional_usdt)))} U</span>
                  </li>
                ))}
              </ul>
            </div>
            {preview?.errors.map((e) => (
              <div key={e} className="rounded-lg border border-bad/30 bg-bad/10 px-2.5 py-1.5 text-t2 text-bad">
                {e}
              </div>
            ))}
            {preview?.spot_permission_missing && <div className="rounded-lg border border-warn/30 bg-warn/10 px-2.5 py-1.5 text-t2 text-warn">模擬盤金鑰沒有現貨交易權限，開了現貨權限才能啟用收租。</div>}
            {!confirming ? (
              <button type="button" disabled={blocked || !preview} onClick={() => setConfirming(true)} className="h-10 w-full cursor-pointer rounded-full bg-primary text-t3 font-semibold text-primary-foreground hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50">
                啟用
              </button>
            ) : (
              <div className="space-y-2 rounded-xl border border-primary/40 bg-primary/[0.07] p-3">
                <div className="text-t3 font-semibold text-foreground">確認啟用</div>
                <div className="text-t2 text-muted-foreground">
                  OKX 模擬盤 · 資金 {alloc}%{isCarry ? "" : ` · ${mult}x`}。按下後立刻建立部位，之後每天自動調倉，直到你按停止。
                </div>
                <div className="flex gap-2">
                  <button type="button" onClick={() => setConfirming(false)} className="h-9 flex-1 cursor-pointer rounded-full border border-white/[0.12] text-t3 hover:bg-white/[0.05]">
                    返回修改
                  </button>
                  <button type="button" disabled={busy} onClick={submit} className="inline-flex h-9 flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-full bg-primary text-t3 font-semibold text-primary-foreground disabled:opacity-60">
                    {busy && <Loader2 className="size-3.5 animate-spin" />} 確認啟用
                  </button>
                </div>
              </div>
            )}
          </aside>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <div>
      <div className="mb-2 flex items-center gap-2 text-t3 font-semibold text-foreground">
        <span className="flex size-5 items-center justify-center rounded-full bg-primary/15 font-mono text-t1 text-primary">{n}</span>
        {title}
      </div>
      {children}
    </div>
  );
}

function Choice({ active, disabled, onClick, children }: { active?: boolean; disabled?: boolean; onClick?: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "h-8 cursor-pointer rounded-lg border px-3 text-t3 transition-colors disabled:cursor-not-allowed",
        disabled ? "border-dashed border-white/[0.1] text-muted-foreground/60" : active ? "border-primary/60 bg-primary/12 text-foreground" : "border-white/[0.1] bg-white/[0.02] text-muted-foreground hover:text-foreground",
      )}
    >
      {children}
    </button>
  );
}

function AllocBar({ used, mine }: { used: number; mine: number }) {
  const u = Number.isFinite(used) ? Math.max(0, Math.min(100, used)) : 0;
  const m = Number.isFinite(mine) ? Math.max(0, Math.min(100 - u, mine)) : 0;
  const over = Number.isFinite(mine) && u + mine > 100;
  return (
    <div className="mt-2">
      <div className="flex h-2.5 overflow-hidden rounded-full bg-white/[0.06]">
        <div style={{ width: `${u}%` }} className="bg-zinc-500/70" />
        <div style={{ width: `${m}%` }} className={over ? "bg-bad" : "bg-primary"} />
      </div>
      <div className="mt-1 flex justify-between text-t1 text-muted-foreground">
        <span>其他策略 {u.toFixed(0)}%</span>
        <span className={over ? "text-bad" : ""}>這個 {Number.isFinite(mine) ? mine.toFixed(0) : "—"}% · 剩 {Math.max(0, 100 - u - (Number.isFinite(mine) ? mine : 0)).toFixed(0)}%</span>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-white/[0.05] pb-1.5 text-t2">
      <span className="text-muted-foreground">{label}</span>
      <span className="text-right font-mono text-foreground/90">{value}</span>
    </div>
  );
}

// ------------------------------------------------------------------ strategy table (總覽)

export function StrategyTable({ data, onChanged, singleBot: _singleBot }: { data: InstancesResponse; onChanged: () => void; singleBot?: DemoBotRunSummaryDTO | null }) {
  const now = useNow();
  const marks = data.account?.marks;
  const sorted = [...data.instances].sort((a, b) => rank(a) - rank(b));
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[540px] text-left text-t3">
        <thead className="text-t1 text-muted-foreground">
          <tr className="border-b border-white/[0.06]">
            <th className="px-3.5 py-2 font-medium">策略</th>
            <th className="px-2 py-2 font-medium whitespace-nowrap">狀態</th>
            <th className="px-2 py-2 text-right font-medium whitespace-nowrap">配置</th>
            <th className="px-2 py-2 text-right font-medium whitespace-nowrap">估算持倉價值</th>
            <th className="px-2 py-2 text-right font-medium whitespace-nowrap">估算 PnL</th>
            <th className="hidden px-2 py-2 font-medium xl:table-cell whitespace-nowrap">走勢</th>
            <th className="px-3.5 py-2 text-right font-medium whitespace-nowrap">操作</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/[0.04]">
          {sorted.map((i) => {
            const notional = shareNotional(i, marks);
            const spark = (i.pnl_curve ?? []).map(([, v]) => toPlotNumber(v));
            const lr = i.last_run;
            const subline =
              i.state === "running"
                ? `下次 ${untilText(data.scheduler.next_run_at, now)}${lr ? ` · 上次 ${formatDateTime(isoMs(lr.ts))}` : ""}`
                : i.state === "paused"
                  ? "暫停中不調倉"
                  : i.strategy_id === "carry_3_spot_swap" && data.spot_permission_missing
                    ? "金鑰沒有現貨權限（OKX 50124）"
                    : lr
                      ? `上次 ${formatDateTime(isoMs(lr.ts))}`
                      : "未啟動";
            return (
              <tr key={i.strategy_id} className="hover:bg-white/[0.02]">
                <td className="px-3.5 py-2.5 max-w-[220px]">
                  <Link to={`/strategy/${i.strategy_id}`} className="group block min-w-0">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="size-2 shrink-0 rounded-full" style={{ background: STRATEGY_COLOR[i.strategy_id] }} />
                      <span className="truncate font-medium text-foreground group-hover:text-primary">{i.meta?.name ?? i.label}</span>
                    </div>
                    <div
                      className={cn(
                        "mt-0.5 pl-4 truncate font-mono text-t1 tabular-nums",
                        lr && !lr.ok ? "text-bad" : i.state === "paused" ? "text-warn" : "text-muted-foreground",
                      )}
                    >
                      {subline}
                    </div>
                  </Link>
                </td>
                <td className="px-2 py-2.5 whitespace-nowrap">
                  <StatusPill instance={i} />
                </td>
                <td className="px-2 py-2.5 text-right font-mono tabular-nums text-foreground/85 whitespace-nowrap">
                  {i.state === "stopped" ? "—" : `${formatDecimal(i.alloc_pct, { digits: 0 })}% · ${formatDecimal(i.multiplier, { digits: 1 })}x`}
                </td>
                <td className="px-2 py-2.5 text-right font-mono tabular-nums whitespace-nowrap">{notional > 0 ? fmtUsd(notional) : "—"}</td>
                <td className="px-2 py-2.5 text-right whitespace-nowrap">{i.state === "stopped" && notional === 0 ? <span className="text-muted-foreground">—</span> : <Money value={i.pnl_usdt} sign />}</td>
                <td className="hidden px-2 py-2.5 xl:table-cell">
                  <div className="h-5 w-16">
                    <Sparkline points={spark} color={STRATEGY_COLOR[i.strategy_id]} />
                  </div>
                </td>
                <td className="px-3.5 py-2.5 whitespace-nowrap">
                  <div className="flex justify-end">
                    <InstanceActions instance={i} onChanged={onChanged} usedPct={data.alloc_used_pct} />
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function rank(i: StrategyInstance): number {
  const s = instanceStatus(i);
  if (s.tone === "bad") return 0;
  if (i.state === "running") return 1;
  if (i.state === "paused") return 2;
  if (s.tone === "warn") return 3;
  return 4;
}

export function RefreshAccountButton({ onDone, iconOnly = false }: { onDone: () => void; iconOnly?: boolean }) {
  const [busy, setBusy] = useState(false);
  return (
    <V2Tooltip label="更新 OKX 模擬盤帳戶快照" side="bottom">
      <button
        type="button"
        disabled={busy}
        aria-label="更新帳戶快照"
        onClick={async () => {
          setBusy(true);
          try {
            await instancesApi.refreshAccount();
            toast.success("已更新帳戶快照");
          } catch (e) {
            toast.error((e as Error).message);
          } finally {
            setBusy(false);
            onDone();
          }
        }}
        className={cn(
          "inline-flex cursor-pointer items-center justify-center gap-1.5 rounded border border-border bg-background/80 text-t2 font-medium text-foreground/90 hover:border-primary/45 hover:text-primary disabled:opacity-60 transition-colors",
          iconOnly ? "size-7" : "h-7 px-2.5",
        )}
      >
        <RefreshCw className={cn("size-3.5", busy && "animate-spin")} />
        {!iconOnly && <span>更新帳戶</span>}
      </button>
    </V2Tooltip>
  );
}

export function SchedulerLine({ data }: { data: InstancesResponse }) {
  const now = useNow();
  const s = data.scheduler;
  const running = data.instances.filter((i) => i.state === "running").length;
  if (!s.enabled) {
    return <Pill tone="bad">自動排程沒在跑（服務要用 start.bat 啟動）</Pill>;
  }
  if (s.error) {
    return (
      <Pill tone="bad">
        自動調倉失敗：{s.error.slice(0, 40)}（今天第 {s.attempts_today ?? 0}/{s.max_attempts ?? 4} 次）
      </Pill>
    );
  }
  if (running === 0) return <Pill tone="muted">沒有運行中的策略</Pill>;
  return (
    <Pill tone="ok" dot>
      自動調倉：每天 {s.daily_run_time_taipei} · 下一次 {untilText(s.next_run_at, now)}
    </Pill>
  );
}

export { STATE_LABEL };
