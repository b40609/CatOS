import { useMemo } from "react";
import { CalendarDays, Layers3 } from "lucide-react";
import { Panel } from "@/components/catos/shell";
import { StrategySignalRulerCard, type SignalRulerLevel } from "@/components/catos/strategy-signal-ruler-card";
import type { DemoBotRunDetailDTO } from "@/contracts/demo-bot";
import { buildDemoBotCalendar, buildDemoBotPriceLadder } from "@/lib/analytics-math";
import { formatTimeframe, toPlotNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * 模擬盤 Bot 唯讀深度視圖（嚴格唯讀，不含任何風控解除或下單控制）：
 * 1. 結構化持倉與關鍵價位尺（垂直關鍵價位梯升級版）：以標記價與最近進場價對照 OKX 保底停損，附防重疊水平風險報酬尺。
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
  const isShort = !isFlat && Boolean(run.position?.trim().startsWith("-"));
  const side: "long" | "short" | "flat" = isFlat ? "flat" : isShort ? "short" : "long";

  const markNum = toPlotNumber(run.last_bar?.mark ?? run.last_bar?.close);
  const stopNum = toPlotNumber(run.protection?.price);

  // 由最近一筆開倉/加倉成交推導參考進場價（僅供唯讀視覺標記，不作帳務依據）
  const refEntryNum = useMemo(() => {
    if (isFlat) return Number.NaN;
    const targetSide = isShort ? "sell" : "buy";
    const match = run.fill_rows.find((f) => f.side === targetSide && f.prices.length > 0);
    if (!match) return Number.NaN;
    return toPlotNumber(match.prices[0]);
  }, [run.fill_rows, isFlat, isShort]);

  const rulerLevels = useMemo<SignalRulerLevel[]>(() => {
    const out: SignalRulerLevel[] = [];
    const anchor = Number.isFinite(refEntryNum) ? refEntryNum : markNum;

    if (!isFlat && Number.isFinite(anchor) && anchor > 0) {
      if (Number.isFinite(refEntryNum) && refEntryNum > 0) {
        out.push({
          id: "entry",
          label: "進場均價",
          price: refEntryNum,
          kind: "entry",
          detail: "最近同向成交參考",
        });
      }
      if (Number.isFinite(stopNum) && stopNum > 0) {
        const stopPct = Math.abs((stopNum - anchor) / anchor);
        out.push({
          id: "protection",
          label: "OKX 保底停損",
          price: stopNum,
          kind: "stop",
          detail: run.protection?.algo_id ? `條件單 ${run.protection.algo_id.slice(-6)}` : "交易所端已確認條件單",
        });
        // 以 1R / 2R 等比參考位建立視覺空間尺（僅作風險報酬距離參照，非止盈掛單）
        const rUnit = Math.abs(anchor - stopNum);
        const dir = isShort ? -1 : 1;
        if (rUnit > 0 && stopPct > 0.001) {
          out.push({
            id: "ref-1r",
            label: "1R 觀測位",
            price: anchor + dir * rUnit,
            kind: "target",
            detail: "等距 1 倍風險參考",
          });
          out.push({
            id: "ref-15r",
            label: "1.5R 觀測位",
            price: anchor + dir * rUnit * 1.5,
            kind: "target",
            detail: "等距 1.5 倍風險參考",
          });
        }
      }
    } else {
      // 空倉狀態直接映射 buildDemoBotPriceLadder 的上下預估保底位
      for (const lv of ladder) {
        out.push({
          id: lv.id,
          label: lv.label,
          price: lv.price,
          kind: lv.kind === "protection" ? "stop" : lv.kind === "current" ? "entry" : "reference",
          detail: lv.detail,
        });
      }
    }
    return out;
  }, [isFlat, isShort, refEntryNum, markNum, stopNum, run.protection?.algo_id, ladder]);

  const statusInfo = useMemo(() => {
    if (run.state === "running" && run.stale) return { label: "無回應", tone: "down" as const };
    if (run.state === "running" && run.unprotected) return { label: "帶倉無停損", tone: "down" as const };
    if (run.state === "running" && !isFlat) return { label: "持倉保護中", tone: "up" as const };
    if (run.state === "running") return { label: "等待進場", tone: "primary" as const };
    return { label: "已停止", tone: "muted" as const };
  }, [run.state, run.stale, run.unprotected, isFlat]);

  const stopRatioPct = useMemo(() => {
    const r = toPlotNumber(run.disaster_stop);
    return Number.isFinite(r) && r > 0 ? `${(r * 100).toFixed(0)}% 保底` : "未設保底";
  }, [run.disaster_stop]);

  return (
    <div className="mb-3 grid grid-cols-1 gap-3 lg:grid-cols-12" data-testid="demo-bot-insights">
      {/* 左：結構化持倉與垂直關鍵價位梯（升級為防重疊 Sentrix 級別風險報酬價位尺卡） */}
      <div className="lg:col-span-5 min-w-0">
        {ladder.length === 0 ? (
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
            <p className="py-6 text-center font-sans text-t2 text-muted-foreground">
              尚無最新 K 線標記價／收盤價，待收到第一根 K 線後顯示價位梯
            </p>
          </Panel>
        ) : (
          <div className="space-y-1.5">
            <div className="sr-only">垂直關鍵價位梯</div>
            <StrategySignalRulerCard
              symbol={run.inst_id ?? "BTC-USDT-SWAP"}
              subtitle={`${run.strategy_id ?? "策略"} · ${formatTimeframe(run.timeframe_ms)} · ${stopRatioPct}`}
              side={side}
              statusLabel={statusInfo.label}
              statusTone={statusInfo.tone}
              currentPrice={Number.isFinite(markNum) ? markNum : null}
              currentPriceLabel="標記價 · 即時"
              entryPrice={Number.isFinite(refEntryNum) ? refEntryNum : null}
              riskRewardText={!isFlat && Number.isFinite(stopNum) ? "1 : 1.5" : undefined}
              breakEvenText={!isFlat && Number.isFinite(stopNum) ? "等距參考位" : undefined}
              levels={rulerLevels}
              footnote="唯讀模擬盤價位梯 · 保底由 OKX 條件單執行，介面不含下單或解鎖"
            />
          </div>
        )}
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
