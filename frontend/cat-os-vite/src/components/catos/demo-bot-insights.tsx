import { useMemo } from "react";
import { CalendarDays, Layers3 } from "lucide-react";
import { Panel } from "@/components/catos/shell";
import type { DemoBotRunDetailDTO } from "@/contracts/demo-bot";
import { buildDemoBotCalendar, buildDemoBotPriceLadder } from "@/lib/analytics-math";
import { formatDecimal } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * 模擬盤 Bot 唯讀深度視圖（嚴格唯讀，不含任何風控解除或下單控制）：
 * 1. 垂直關鍵價位梯：以標記價為中心，對照 OKX 保底停損或空倉保底觸發距。
 * 2. 模擬盤活動與成交日曆：由真實 fill_rows 與 events 按台北日曆日聚合。
 */
export function DemoBotInsights({ run }: { run: DemoBotRunDetailDTO }) {
  const ladder = useMemo(
    () =>
      buildDemoBotPriceLadder({
        markPrice: run.last_bar?.mark,
        closePrice: run.last_bar?.close,
        position: run.position,
        protectionPrice: run.protection?.price,
        protectionSide: run.protection?.side,
        disasterStopRatio: run.disaster_stop,
      }),
    [run],
  );

  const calendar = useMemo(
    () => buildDemoBotCalendar(run.fill_rows, run.events),
    [run.fill_rows, run.events],
  );

  const isFlat = !run.position || /^-?0+(\.0*)?$/.test(run.position);

  return (
    <div className="mb-3 grid grid-cols-1 gap-3 lg:grid-cols-12" data-testid="demo-bot-insights">
      {/* 左：垂直關鍵價位梯 */}
      <div className="lg:col-span-5 min-w-0">
        <Panel
          title={
            <div className="flex items-center gap-2">
              <Layers3 className="size-3.5 text-primary" />
              <span>垂直關鍵價位梯</span>
            </div>
          }
          meta={
            <span className="font-mono text-t1 text-muted-foreground">
              {run.inst_id ?? "BTC-USDT-SWAP"} · {isFlat ? "目前空倉" : "持倉中"}
            </span>
          }
        >
          {ladder.length === 0 ? (
            <p className="py-6 text-center font-sans text-t2 text-muted-foreground">
              尚無最新 K 線標記價／收盤價，待收到第一根 K 線後顯示價位梯
            </p>
          ) : (
            <div className="space-y-1 text-xs">
              {ladder.map((lv) => {
                const isCurrent = lv.kind === "current";
                const isProtection = lv.kind === "protection";
                const distSign = lv.distancePct > 0 ? "+" : "";
                return (
                  <div
                    key={lv.id}
                    className={cn(
                      "flex items-center justify-between gap-2 rounded-xl py-2.5 px-3 transition-colors",
                      isCurrent
                        ? "bg-primary/12"
                        : isProtection
                        ? "bg-down/10"
                        : "hover:bg-white/[0.03]"
                    )}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span
                          className={cn(
                            "size-1.5 rounded-full shrink-0",
                            isCurrent
                              ? "bg-primary"
                              : isProtection
                                ? "bg-down"
                                : "bg-muted-foreground/60",
                          )}
                        />
                        <span
                          className={cn(
                            "truncate font-sans text-t3 font-medium",
                            isCurrent
                              ? "text-primary"
                              : isProtection
                                ? "text-down"
                                : "text-foreground",
                          )}
                        >
                          {lv.label}
                        </span>
                      </div>
                      {lv.detail && (
                        <p className="mt-0.5 pl-3.5 font-sans text-t1 text-muted-foreground truncate">
                          {lv.detail}
                        </p>
                      )}
                    </div>
                    <div className="text-right shrink-0 font-mono">
                      <div className="num font-semibold text-foreground">
                        {formatDecimal(String(lv.price), { prefix: "$", digits: 1 })}
                      </div>
                      <div
                        className={cn(
                          "num text-t1",
                          lv.distancePct === 0
                            ? "text-primary"
                            : lv.distancePct > 0
                              ? "text-up"
                              : "text-down",
                        )}
                      >
                        {lv.distancePct === 0 ? "基準現價" : `${distSign}${lv.distancePct.toFixed(2)}%`}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </Panel>
      </div>

      {/* 右：模擬盤活動與成交日曆 */}
      <div className="lg:col-span-7 min-w-0">
        <Panel
          title={
            <div className="flex items-center gap-2">
              <CalendarDays className="size-3.5 text-primary" />
              <span>模擬盤每日活動與成交日曆（台北時間）</span>
            </div>
          }
          meta={
            <span className="font-mono text-t1 text-muted-foreground">
              觀測 {calendar.totalDaysObserved} 日 · 有成交 {calendar.activeFillDays} 日 · 接續 {run.resumes} 次
            </span>
          }
        >
          {calendar.days.length === 0 ? (
            <p className="py-6 text-center font-sans text-t2 text-muted-foreground">
              本次 run 尚無時間戳事件紀錄
            </p>
          ) : (
            <div className="space-y-2.5">
              <div className="overflow-x-auto max-h-60 custom-scrollbar">
                <table className="w-full border-collapse text-left text-t2">
                  <thead className="sticky top-0 bg-surface border-b border-white/[0.06] font-sans text-t1 text-muted-foreground/85">
                    <tr>
                      <th className="py-2 px-2.5 font-medium">日期 (UTC+8)</th>
                      <th className="py-2 px-2.5 text-right font-medium">成交筆數</th>
                      <th className="py-2 px-2.5 text-right font-medium">累計手續費</th>
                      <th className="py-2 px-2.5 text-right font-medium">事件 / 告警</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05] font-mono tabular-nums">
                    {calendar.days.map((day) => (
                      <tr key={day.dateKey} className="hover:bg-white/[0.025] transition-colors">
                        <td className="py-2 px-2.5 text-foreground whitespace-nowrap">{day.dateKey}</td>
                        <td className={cn("py-2 px-2.5 text-right num", day.fills > 0 ? "text-primary font-semibold" : "text-muted-foreground")}>
                          {day.fills} 筆
                        </td>
                        <td className="py-2 px-2.5 text-right num text-muted-foreground">
                          {day.feesTotal > 0 ? day.feesTotal.toFixed(4) : "0"}
                        </td>
                        <td className="py-2 px-2.5 text-right num whitespace-nowrap">
                          <span className="text-muted-foreground">{day.events}</span>
                          {day.alerts > 0 && (
                            <span className="ml-1.5 text-warn font-semibold">({day.alerts} 告警)</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="text-t1 font-sans text-muted-foreground">
                註：模擬盤階段不逐筆分類手續費與資金費（實盤前補齊），日曆呈現成交、事件與告警計數。
              </p>
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
