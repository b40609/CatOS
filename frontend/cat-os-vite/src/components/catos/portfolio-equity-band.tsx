import { useMemo, useState } from "react";
import {
  EquityAreaChart,
  Money,
  Pill,
  RefreshAccountButton,
  SegTabs,
  StrategyPnlChart,
} from "@/components/catos/instance-widgets";
import type { InstancesResponse } from "@/adapters/strategy-instances-adapter";
import { formatDecimal, toPlotNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

interface PortfolioEquityBandProps {
  data: InstancesResponse;
  onReload: () => void;
  className?: string;
}

/**
 * 7777 雙欄髮絲帳本權益卡 × 9999 本機真實帳本 (/api/portfolio/instances)
 * - 左欄零嵌套方盒、1px 髮絲線分層：總權益＋日切損益 → 裸尺日損風控安全墊 → 4 行純線帳本
 * - 右欄走勢圖：右上採 7777 微圓角分頁切換「帳戶權益 / 各策略損益」與區間累計/最高/回撤
 */
export function PortfolioEquityBand({ data, onReload, className }: PortfolioEquityBandProps) {
  const [chartTab, setChartTab] = useState<"equity" | "strategies">("equity");
  const acc = data.account;
  const curve = data.equity_curve ?? [];

  const eq = toPlotNumber(acc?.equity_usdt ?? null);
  const base = toPlotNumber(data.day_baseline_usdt);
  const dayPnl = Number.isFinite(eq) && Number.isFinite(base) && base > 0 ? eq - base : null;
  const dayPct = dayPnl !== null && base > 0 ? (dayPnl / base) * 100 : null;

  // 日損風控安全墊刻度（Hard -10% / Soft -5% / 0% / +10%，全距 20%）
  const clampedPct = dayPct !== null ? Math.max(-10, Math.min(10, dayPct)) : 0;
  const markerLeftPct = ((clampedPct + 10) / 20) * 100;
  const distToSoft = dayPct !== null ? dayPct - -5 : null;

  const stats = useMemo(() => {
    const vals = curve.map(([, v]) => toPlotNumber(v)).filter((n) => Number.isFinite(n) && n > 0);
    if (vals.length < 2) return null;
    const first = vals[0];
    const last = vals[vals.length - 1];
    let peak = first;
    let maxDd = 0;
    for (const v of vals) {
      if (v > peak) peak = v;
      const dd = ((v - peak) / peak) * 100;
      if (dd < maxDd) maxDd = dd;
    }
    return {
      cumPct: ((last - first) / first) * 100,
      peakPct: ((peak - first) / first) * 100,
      maxDdPct: maxDd,
      points: vals.length,
    };
  }, [curve]);

  const runningCount = data.instances.filter((i) => i.state === "running").length;

  return (
    <section
      className={cn(
        "flex min-w-0 flex-col overflow-hidden rounded-md border border-border bg-surface",
        className,
      )}
    >
      {/* 7777 緊湊頂列 */}
      <header className="flex min-h-10 flex-wrap items-center justify-between gap-2 border-b border-border/80 px-4 py-2">
        <div className="flex items-center gap-2 min-w-0">
          <h2 className="text-t4 font-semibold tracking-tight text-foreground">帳戶權益與損益</h2>
          <Pill tone={data.kill_switch_engaged || data.disaster_latched ? "bad" : "ok"} dot>
            {data.kill_switch_engaged ? "Kill-Switch" : data.disaster_latched ? "日損鎖定" : "OKX 模擬盤"}
          </Pill>
        </div>
        <div className="flex items-center gap-2">
          <SegTabs
            value={chartTab}
            onChange={(v) => setChartTab(v as typeof chartTab)}
            items={[
              { id: "equity", label: "帳戶權益" },
              { id: "strategies", label: "各策略損益" },
            ]}
          />
          <RefreshAccountButton onDone={onReload} iconOnly />
        </div>
      </header>

      {/* 雙欄髮絲帳本主體 */}
      <div className="grid flex-1 grid-cols-1 divide-y divide-border/70 lg:grid-cols-12 lg:divide-x lg:divide-y-0">
        {/* 左欄：純線帳本 + 裸尺安全墊 */}
        <div className="flex min-w-0 flex-col justify-between gap-3 p-3.5 lg:col-span-5 xl:col-span-4">
          {/* 頂區：標籤＋日切在第一行，總權益獨佔第二行絕不撞字 */}
          <div className="space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
              <span className="text-t2 text-muted-foreground">帳戶總權益</span>
              <span
                className={cn(
                  "font-mono text-t2 font-semibold tabular-nums whitespace-nowrap",
                  dayPnl === null ? "text-muted-foreground" : dayPnl > 0 ? "text-up" : dayPnl < 0 ? "text-down" : "text-foreground",
                )}
              >
                {dayPnl !== null ? `今日 PnL ${dayPnl >= 0 ? "+" : "-"}$${Math.abs(dayPnl).toFixed(2)}` : "—"}
                {dayPct !== null && (
                  <span className="ml-1.5 text-t1 font-normal text-muted-foreground">
                    今日報酬率 {dayPct >= 0 ? "+" : ""}{dayPct.toFixed(2)}%
                  </span>
                )}
              </span>
            </div>
            <div className="font-mono text-xl xl:text-2xl font-semibold tracking-tight text-foreground tabular-nums truncate">
              {acc?.equity_usdt ? `$${formatDecimal(acc.equity_usdt, { digits: 2 })}` : "—"}
            </div>
          </div>

          {/* 中段：裸尺日損風控安全墊 */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2 text-t1">
              <span className="text-muted-foreground whitespace-nowrap">只減倉門檻 −5%</span>
              <span
                className={cn(
                  "font-mono font-semibold tabular-nums whitespace-nowrap",
                  distToSoft === null ? "text-muted-foreground" : distToSoft <= 1 ? "text-bad" : distToSoft <= 2.5 ? "text-warn" : "text-ok",
                )}
              >
                {distToSoft === null ? "—" : distToSoft > 0 ? `相差 ${distToSoft.toFixed(2)} 個百分點` : "已達只減倉門檻"}
              </span>
            </div>
            <div className="relative h-2 w-full overflow-hidden rounded-xs bg-white/[0.06]">
              {/* Hard (-10% to -5%) 0%-25%, Soft (-5% to 0%) 25%-50%, Safe (0% to +10%) 50%-100% */}
              <div className="absolute inset-y-0 left-0 w-1/4 bg-bad/45" />
              <div className="absolute inset-y-0 left-1/4 w-1/4 bg-warn/45" />
              <div className="absolute inset-y-0 left-1/2 w-px bg-white/30" />
              {dayPct !== null && (
                <div
                  className={cn(
                    "absolute inset-y-0 w-1 -translate-x-1/2 rounded-xs",
                    dayPct <= -5 ? "bg-bad" : dayPct < 0 ? "bg-warn" : "bg-ok",
                  )}
                  style={{ left: `${markerLeftPct}%` }}
                />
              )}
            </div>
            <div className="flex items-center justify-between gap-1 font-mono text-t1 tabular-nums">
              <span className="text-bad">Hard -10%</span>
              <span className="text-warn">Soft -5%</span>
              <span className="text-muted-foreground">0%</span>
              <span className="text-ok">+10%</span>
            </div>
          </div>

          {/* 底部 4 行純 1px 髮絲線帳本 */}
          <dl className="divide-y divide-border/60 border-t border-border/70 text-t2">
            <div className="flex items-center justify-between gap-2 py-1.5">
              <dt className="text-muted-foreground whitespace-nowrap">未實現 PnL</dt>
              <dd className="whitespace-nowrap"><Money value={acc?.upl_usdt ?? null} sign /></dd>
            </div>
            <div className="flex items-center justify-between gap-2 py-1.5">
              <dt className="text-muted-foreground whitespace-nowrap">可用餘額</dt>
              <dd className="font-mono text-foreground tabular-nums whitespace-nowrap">
                {acc?.avail_usdt ? `$${formatDecimal(acc.avail_usdt, { digits: 2 })}` : "—"}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-2 py-1.5">
              <dt className="text-muted-foreground whitespace-nowrap">保證金使用率</dt>
              <dd className="font-mono text-foreground tabular-nums whitespace-nowrap">
                {acc?.margin_usage_pct ? `${formatDecimal(acc.margin_usage_pct, { digits: 1 })}%` : "—"}
                <span className="ml-1.5 text-t1 text-muted-foreground">
                  ({runningCount}/{data.instances.length} 策略)
                </span>
              </dd>
            </div>
            <div className="flex items-center justify-between gap-2 py-1.5">
              <dt className="text-muted-foreground whitespace-nowrap">累計資金費</dt>
              <dd className="whitespace-nowrap"><Money value={data.funding_total_usdt} sign /></dd>
            </div>
          </dl>
        </div>

        {/* 右欄：曲線圖與統計 */}
        <div className="flex min-w-0 flex-col justify-between p-3.5 lg:col-span-7 xl:col-span-8">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 font-mono text-t1 text-muted-foreground">
            <div className="flex items-center gap-2">
              <span className="inline-block h-0.5 w-3 bg-primary" />
              <span>
                {chartTab === "equity"
                  ? `帳戶權益曲線 · ${stats?.points ?? curve.length} 點`
                  : "各獨立策略估算 PnL（按目標部位市價估算）"}
              </span>
            </div>
            {chartTab === "equity" && stats && (
              <div className="flex items-center gap-3 tabular-nums">
                <span>
                  累計{" "}
                  <strong className={stats.cumPct >= 0 ? "text-up" : "text-down"}>
                    {stats.cumPct >= 0 ? "+" : ""}
                    {stats.cumPct.toFixed(2)}%
                  </strong>
                </span>
                <span>
                  最高 <strong className="text-foreground">+{stats.peakPct.toFixed(1)}%</strong>
                </span>
                <span>
                  回撤 <strong className="text-down">{stats.maxDdPct.toFixed(1)}%</strong>
                </span>
              </div>
            )}
          </div>

          <div className="min-h-[210px] flex-1">
            {chartTab === "equity" ? (
              <EquityAreaChart points={curve} height={224} />
            ) : (
              <StrategyPnlChart instances={data.instances} height={224} />
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
