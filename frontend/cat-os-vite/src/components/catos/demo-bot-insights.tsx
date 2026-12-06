import { useMemo } from "react";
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
function useDemoBotInsights(run: DemoBotRunDetailDTO) {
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

  return { ladder, calendar, isFlat, side, markNum, refEntryNum, stopNum, rulerLevels, statusInfo, stopRatioPct };
}

/** 關鍵價位梯（側欄用）：空倉且沒有 K 線價格時只留一行說明，不占整張卡。 */
export function DemoBotLadder({ run }: { run: DemoBotRunDetailDTO }) {
  const { ladder, isFlat, side, markNum, refEntryNum, stopNum, rulerLevels, statusInfo, stopRatioPct } = useDemoBotInsights(run);
  if (ladder.length === 0) {
    return (
      <section className="panel px-4 py-3" data-testid="demo-bot-insights">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-t4 font-semibold text-foreground">關鍵價位</h2>
          <span className="font-mono text-t1 text-muted-foreground">{run.inst_id ?? "BTC-USDT-SWAP"} · {isFlat ? "空倉" : "持倉中"}</span>
        </div>
        <p className="mt-1.5 text-t2 font-sans text-muted-foreground">還沒有 K 線標記價，收到第一根 K 線後顯示價位與保底停損位置。</p>
      </section>
    );
  }
  return (
    <div data-testid="demo-bot-insights">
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
  );
}

/** 每日活動表（台北日）：放在活動分頁裡，不再單獨一張卡。 */
export function DemoBotCalendar({ run }: { run: DemoBotRunDetailDTO }) {
  const { calendar } = useDemoBotInsights(run);
  if (calendar.days.length === 0) {
    return <p className="py-6 text-center font-sans text-t2 text-muted-foreground">這次 run 還沒有帶時間的事件</p>;
  }
  return (
    <div className="space-y-2">
      <table className="w-full border-collapse text-left text-t2">
        <thead className="sticky top-0 z-10 bg-surface border-b border-white/[0.06] font-sans text-t1 text-muted-foreground/85">
          <tr>
            <th className="py-2 px-2.5 font-medium whitespace-nowrap">日期（台北）</th>
            <th className="py-2 px-2.5 text-right font-medium whitespace-nowrap">成交</th>
            <th className="py-2 px-2.5 text-right font-medium whitespace-nowrap">手續費</th>
            <th className="py-2 px-2.5 text-right font-medium whitespace-nowrap">事件 / 告警</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/[0.05] font-mono tabular-nums">
          {calendar.days.map((day) => (
            <tr key={day.dateKey} className="hover:bg-white/[0.025] transition-colors">
              <td className="py-2 px-2.5 text-foreground whitespace-nowrap">{day.dateKey}</td>
              <td className={cn("py-2 px-2.5 text-right whitespace-nowrap", day.fills > 0 ? "text-primary font-semibold" : "text-muted-foreground")}>
                {day.fills} 筆
              </td>
              <td className="py-2 px-2.5 text-right whitespace-nowrap text-muted-foreground">{day.feesTotal > 0 ? day.feesTotal.toFixed(4) : "0"}</td>
              <td className="py-2 px-2.5 text-right whitespace-nowrap">
                <span className="text-muted-foreground">{day.events}</span>
                {day.alerts > 0 && <span className="ml-1.5 text-warn font-semibold">（{day.alerts} 告警）</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="px-2.5 text-t1 font-sans text-muted-foreground">
        觀測 {calendar.totalDaysObserved} 日 · 有成交 {calendar.activeFillDays} 日。模擬盤階段不逐筆分類手續費與資金費（實盤前補齊）。
      </p>
    </div>
  );
}
