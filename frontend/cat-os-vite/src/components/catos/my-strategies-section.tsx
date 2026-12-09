import { ArrowRight, Cpu, FlaskConical } from "lucide-react";
import { Link } from "@/lib/router";
import { STRATEGY_COLOR, instanceStatus, isoMs, type InstancesResponse, type StrategyInstance } from "@/adapters/strategy-instances-adapter";
import type { DemoBotRunSummaryDTO } from "@/contracts";
import { formatDateTime, formatDecimal, toPlotNumber } from "@/lib/format";
import { cn } from "@/lib/utils";
import { EmptyHint, EnvBadge, EquityAreaChart, InstanceActions, Money, Pill, SchedulerLine, SegTabs, StatusPill, shareNotional, untilText, useNow } from "./instance-widgets";
import { useState } from "react";

function fmt0(n: number): string {
  return Number.isFinite(n) ? n.toLocaleString("en-US", { maximumFractionDigits: 0 }) : "—";
}

export function InstanceCard({ inst, data, onChanged }: { inst: StrategyInstance; data: InstancesResponse; onChanged: () => void }) {
  const now = useNow();
  const color = STRATEGY_COLOR[inst.strategy_id] ?? "#a1a1aa";
  const notional = shareNotional(inst, data.account?.marks);
  const st = instanceStatus(inst);
  const lr = inst.last_run;
  const card = inst.history_card;
  return (
    <div className={cn("group relative flex min-w-0 flex-col overflow-hidden rounded-md border bg-surface", st.tone === "bad" ? "border-bad/45" : "border-border")}>
      <div className="h-0.5 w-full" style={{ background: color, opacity: inst.state === "stopped" ? 0.35 : 0.9 }} />
      <div className="flex flex-1 flex-col gap-2.5 p-4">
        <div className="flex flex-wrap items-center gap-2">
          <Link to={`/strategy/${inst.strategy_id}`} className="text-t4 font-semibold text-foreground hover:text-primary">
            {inst.meta?.name ?? inst.label}
          </Link>
          <EnvBadge env="demo" />
          <StatusPill instance={inst} />
        </div>
        <p className="text-t2 text-muted-foreground">{inst.meta?.summary}</p>

        {inst.state !== "stopped" || notional > 0 ? (
          <>
            <div className="-mx-1">
              <EquityAreaChart points={inst.pnl_curve ?? []} height={84} color={color} valueLabel="估算 PnL" />
            </div>
            <div className="grid grid-cols-3 gap-2">
              <Stat label="估算 PnL" value={<Money value={inst.pnl_usdt} sign />} />
              <Stat label="估算持倉價值（USDT）" value={<span className="font-mono">{notional > 0 ? fmt0(notional) : "—"}</span>} />
              <Stat label="資金占比 / 策略倍率" value={<span className="font-mono">{`${formatDecimal(inst.alloc_pct, { digits: 0 })}% · ${formatDecimal(inst.multiplier, { digits: 1 })}x`}</span>} />
            </div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-t2 text-muted-foreground">
              {inst.state === "running" && <span className="text-foreground/85">下次調倉 {untilText(data.scheduler.next_run_at, now)}</span>}
              {inst.state === "paused" && <span className="text-warn">暫停中：部位留著、不調倉</span>}
              {lr && (
                <span className={lr.ok ? "" : "text-bad"}>
                  上次 {formatDateTime(isoMs(lr.ts))} {lr.ok ? `· ${lr.executed ?? 0} 筆` : `· 失敗：${(lr.error ?? lr.halt_reason ?? "").slice(0, 30)}`}
                </span>
              )}
            </div>
          </>
        ) : (
          <div className="grid grid-cols-3 gap-2 rounded-md border border-border/70 bg-background/60 p-2.5">
            <Stat label="歷史回測" value={<span className="font-mono text-up">{card?.return_4y ?? "—"}</span>} />
            <Stat label="最大回撤" value={<span className="font-mono">{card?.mdd ?? "—"}</span>} />
            <Stat label="Sharpe" value={<span className="font-mono">{card?.sharpe ?? "—"}</span>} />
          </div>
        )}

        <div className="mt-auto flex flex-wrap items-center justify-between gap-2 pt-1">
          <InstanceActions instance={inst} onChanged={onChanged} usedPct={data.alloc_used_pct} />
          <Link to={`/strategy/${inst.strategy_id}`} className="inline-flex items-center gap-1 text-t2 text-muted-foreground hover:text-primary">
            詳情 <ArrowRight className="size-3.5" />
          </Link>
        </div>
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-t1 text-muted-foreground">{label}</div>
      <div className="mt-0.5 truncate text-t4 font-semibold text-foreground">{value}</div>
    </div>
  );
}

export function SingleBotCard({ run }: { run: DemoBotRunSummaryDTO | null }) {
  const running = run?.state === "running" && !run?.stale;
  const pos = run?.position ? toPlotNumber(run.position) : 0;
  return (
    <div className="flex min-w-0 flex-col overflow-hidden rounded-md border border-white/[0.08] bg-surface">
      <div className="h-1 w-full bg-zinc-400/70" />
      <div className="flex flex-1 flex-col gap-2.5 p-4">
        <div className="flex flex-wrap items-center gap-2">
          <Link to="/demo-bot" className="text-t4 font-semibold text-foreground hover:text-primary">
            單幣 Bot · {run?.strategy_id ?? "BTC 日線"}
          </Link>
          <EnvBadge env="demo" />
          <Pill tone={running ? "ok" : run?.stale ? "bad" : "muted"} dot={running}>
            {run?.stale ? "沒有回應" : running ? "運行中" : "已停止"}
          </Pill>
        </div>
        <p className="text-t2 text-muted-foreground">獨立程序、單一合約、每根 K 線決策；有交易所端保底停損。</p>
        <div className="grid grid-cols-3 gap-2">
          <Stat label="部位" value={<span className={cn("font-mono", pos > 0 ? "text-up" : pos < 0 ? "text-down" : "")}>{pos !== 0 ? run?.position : "空手"}</span>} />
          <Stat label="成交" value={<span className="font-mono">{run?.fills ?? 0} 筆</span>} />
          <Stat label="下次決策" value={<span className="font-mono text-t3">{run?.next_decision_at_ms ? formatDateTime(run.next_decision_at_ms) : "—"}</span>} />
        </div>
        <div className="mt-auto flex justify-end pt-1">
          <Link to="/demo-bot" className="inline-flex h-7 items-center gap-1 rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 text-t2 font-medium text-foreground hover:bg-white/[0.08]">
            {running ? "管理" : "啟動"} <ArrowRight className="size-3.5" />
          </Link>
        </div>
      </div>
    </div>
  );
}

export function MyStrategiesSection({ data, error, onChanged, singleBot }: { data: InstancesResponse | null; error: string | null; onChanged: () => void; singleBot: DemoBotRunSummaryDTO | null }) {
  const [tab, setTab] = useState<"active" | "stopped" | "all">("all");
  if (!data) {
    return (
      <div className="mb-3 rounded-md border border-border bg-surface">
        <EmptyHint text={error ? `讀不到策略狀態：${error}` : "讀取中…"} />
      </div>
    );
  }
  const active = data.instances.filter((i) => i.state !== "stopped" || Object.keys(i.last_qty ?? {}).length > 0);
  const stopped = data.instances.filter((i) => !active.includes(i));
  const list = tab === "active" ? active : tab === "stopped" ? stopped : data.instances;
  const running = data.instances.filter((i) => i.state === "running").length;
  const singleBotRunning = singleBot?.state === "running";
  return (
    <section className="mb-4 space-y-3">
      {singleBotRunning && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-warn/40 bg-warn/10 px-3.5 py-2 text-t2 text-foreground">
          <span>
            舊版單幣 Bot（<strong className="font-mono">{singleBot?.strategy_id}</strong>）目前處於運行中狀態。
          </span>
          <Link to="/demo-bot" className="inline-flex items-center gap-1 rounded border border-warn/50 bg-background/70 px-2 py-0.5 font-mono text-t1 font-semibold text-warn hover:bg-warn/15">
            前往管理 <ArrowRight className="size-3" />
          </Link>
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold text-foreground">我的策略</h2>
          <span className="text-t2 text-muted-foreground">
            運行中 {running} · 資金已分配 {formatDecimal(data.alloc_used_pct, { digits: 0 })}%
          </span>
          <SchedulerLine data={data} />
        </div>
        <SegTabs
          value={tab}
          onChange={(v) => setTab(v as typeof tab)}
          items={[
            { id: "all", label: "全部", count: data.instances.length },
            { id: "active", label: "運行", count: active.length },
            { id: "stopped", label: "已停", count: stopped.length },
          ]}
        />
      </div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 2xl:grid-cols-3">
        {list.map((i) => (
          <InstanceCard key={i.strategy_id} inst={i} data={data} onChanged={onChanged} />
        ))}
        {tab !== "active" && (
          <Link to="/bots" className="flex min-h-40 flex-col justify-between rounded-md border border-dashed border-border bg-surface/40 p-4 hover:border-primary/50 hover:bg-surface transition-colors">
            <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
              <Cpu className="size-4 text-primary" /> 本機重播模擬（進階）
              <EnvBadge env="paper" />
            </div>
            <p className="text-t2 text-muted-foreground">不用金鑰，在本機用歷史 K 線重播單一策略，或進入舊單幣 Bot 控制台。</p>
            <span className="inline-flex items-center gap-1 text-t2 text-primary">
              開啟進階工具 <ArrowRight className="size-3.5" />
            </span>
          </Link>
        )}
        {tab !== "active" && (
          <Link to="/backtest" className="flex min-h-40 flex-col justify-between rounded-md border border-dashed border-border bg-surface/40 p-4 hover:border-primary/50 hover:bg-surface transition-colors">
            <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
              <FlaskConical className="size-4 text-primary" /> 自研策略（strategies/）
            </div>
            <p className="text-t2 text-muted-foreground">把策略寫進 strategies/ 資料夾，完成歷史回測與滾動驗證後再核准上模擬盤。</p>
            <span className="inline-flex items-center gap-1 text-t2 text-primary">
              前往回測與驗證 <ArrowRight className="size-3.5" />
            </span>
          </Link>
        )}
      </div>
    </section>
  );
}
