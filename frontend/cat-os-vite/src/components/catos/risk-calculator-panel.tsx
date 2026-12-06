import { useMemo, useState } from "react";
import { Calculator, AlertTriangle } from "lucide-react";
import { Panel } from "@/components/catos/shell";
import { StrategySignalRulerCard, type SignalRulerLevel } from "@/components/catos/strategy-signal-ruler-card";
import { computeKellyAndPlanMath } from "@/lib/analytics-math";
import { cn } from "@/lib/utils";

export function RiskCalculatorPanel() {
  const [capital, setCapital] = useState("10000");
  const [winRatePct, setWinRatePct] = useState("45");
  const [payoffRatio, setPayoffRatio] = useState("2.0");
  const [entryPrice, setEntryPrice] = useState("90000");
  const [stopPrice, setStopPrice] = useState("87300");
  const [costBps, setCostBps] = useState("14");
  const [maxRiskPct, setMaxRiskPct] = useState("2");

  const math = useMemo(
    () =>
      computeKellyAndPlanMath({
        capital: Number(capital) || 0,
        winRatePct: Number(winRatePct) || 0,
        payoffRatio: Number(payoffRatio) || 0,
        entryPrice: Number(entryPrice) || 0,
        stopPrice: Number(stopPrice) || 0,
        roundTripCostBps: Number(costBps) || 0,
        maxRiskPerTradePct: Number(maxRiskPct) || 2,
      }),
    [capital, winRatePct, payoffRatio, entryPrice, stopPrice, costBps, maxRiskPct],
  );

  const exceedsSingleSymbolCap = math.suggestedLeverage > 0.5;
  const negativeEdge = math.expectancyR <= 0;

  // 即時聯動「結構化策略價位尺卡」（對標 Sentrix 訊號卡並具備自動防標籤碰撞）
  const planPreview = useMemo(() => {
    const entry = Number(entryPrice) || 0;
    const stop = Number(stopPrice) || 0;
    const rr = Math.max(0.5, Number(payoffRatio) || 1.5);
    const diff = entry - stop;
    if (entry <= 0 || stop <= 0 || Math.abs(diff) < 1e-9) {
      return { side: "flat" as const, levels: [] as SignalRulerLevel[], entry: null, rrText: undefined };
    }
    const isLong = diff > 0;
    const rDist = Math.abs(diff);
    const dir = isLong ? 1 : -1;
    const tp1Mult = Math.min(1.0, rr * 0.5);
    const tp2Mult = Math.min(rr * 0.78, Math.max(tp1Mult + 0.25, rr * 0.72));
    const levels: SignalRulerLevel[] = [
      { id: "stop", label: "止損", price: stop, kind: "stop" },
      { id: "entry", label: "進場", price: entry, kind: "entry" },
      { id: "tp1", label: "目標 1", price: entry + dir * rDist * tp1Mult, kind: "target" },
      { id: "tp2", label: "目標 2", price: entry + dir * rDist * tp2Mult, kind: "target" },
      { id: "tp3", label: "目標 3", price: entry + dir * rDist * rr, kind: "target" },
    ];
    return {
      side: (isLong ? "long" : "short") as "long" | "short",
      levels,
      entry,
      rrText: `1 : ${math.effectivePayoffRatio.toFixed(2)}`,
    };
  }, [entryPrice, stopPrice, payoffRatio, math.effectivePayoffRatio]);

  return (
    <Panel
      title={
        <div className="flex items-center gap-2">
          <Calculator className="size-3.5 text-primary" />
          <span>五合一量化風險與凱利倉位計算器</span>
        </div>
      }
      meta={
        <span className="font-mono text-t1 text-muted-foreground">
          純確定性算術，不是行情預測
        </span>
      }
    >
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 items-start" data-testid="risk-calculator-panel">
        {/* 左側輸入區 */}
        <div className="xl:col-span-4 space-y-2.5">
          <div className="grid grid-cols-2 gap-2.5 text-xs">
            <label className="space-y-1">
              <span className="block text-t2 text-muted-foreground">帳戶權益 (USDT)</span>
              <input
                type="number"
                inputMode="decimal"
                value={capital}
                onChange={(e) => setCapital(e.target.value)}
                className="w-full rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-2 font-mono text-xs text-foreground focus:border-primary focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-t2 text-muted-foreground">單筆風險上限 (%)</span>
              <input
                type="number"
                inputMode="decimal"
                step="0.25"
                value={maxRiskPct}
                onChange={(e) => setMaxRiskPct(e.target.value)}
                className="w-full rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-2 font-mono text-xs text-foreground focus:border-primary focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-t2 text-muted-foreground">回測勝率 (%)</span>
              <input
                type="number"
                inputMode="decimal"
                step="1"
                value={winRatePct}
                onChange={(e) => setWinRatePct(e.target.value)}
                className="w-full rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-2 font-mono text-xs text-foreground focus:border-primary focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-t2 text-muted-foreground">名義盈虧比 (R)</span>
              <input
                type="number"
                inputMode="decimal"
                step="0.1"
                value={payoffRatio}
                onChange={(e) => setPayoffRatio(e.target.value)}
                className="w-full rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-2 font-mono text-xs text-foreground focus:border-primary focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-t2 text-muted-foreground">計畫進場價</span>
              <input
                type="number"
                inputMode="decimal"
                value={entryPrice}
                onChange={(e) => setEntryPrice(e.target.value)}
                className="w-full rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-2 font-mono text-xs text-foreground focus:border-primary focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-t2 text-muted-foreground">停損價位</span>
              <input
                type="number"
                inputMode="decimal"
                value={stopPrice}
                onChange={(e) => setStopPrice(e.target.value)}
                className="w-full rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-2 font-mono text-xs text-foreground focus:border-primary focus:outline-none"
              />
            </label>
          </div>

          <label className="block space-y-1 text-xs">
            <span className="flex items-center justify-between text-t2 text-muted-foreground">
              <span>雙邊手續費 + 滑價估算 (bps)</span>
              <span className="font-mono text-t1">14 bps = 0.14% 往返成本</span>
            </span>
            <input
              type="number"
              inputMode="decimal"
              step="1"
              value={costBps}
              onChange={(e) => setCostBps(e.target.value)}
              className="w-full rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-2 font-mono text-xs text-foreground focus:border-primary focus:outline-none"
            />
          </label>

          {/* 實時邊際校驗警示 */}
          {negativeEdge && (
            <div className="flex items-start gap-2 rounded-xl border border-down/35 bg-down/10 px-3 py-2 text-t2 font-sans text-down">
              <AlertTriangle className="size-3.5 mt-0.5 shrink-0" />
              <span>
                扣費後期望值為 {math.expectancyR.toFixed(3)} R（{"<= 0"}），勝率低於扣費損平門檻{" "}
                {math.effectiveBreakEvenWinRatePct.toFixed(1)}%，不應放大倉位。
              </span>
            </div>
          )}

          {exceedsSingleSymbolCap && !negativeEdge && (
            <div className="flex items-start gap-2 rounded-xl border border-warn/35 bg-warn/10 px-3 py-2 text-t2 font-sans text-warn">
              <AlertTriangle className="size-3.5 mt-0.5 shrink-0" />
              <span>
                依停損距離反推名義槓桿為 {math.suggestedLeverage.toFixed(2)}x，超過 CatOS 預設單幣 0.5x 曝險上限，上線時將受風控閘門限制。
              </span>
            </div>
          )}
        </div>

        {/* 中欄：即時聯動「結構化交易計畫價位尺卡」（對標 Sentrix 訊號卡並修正標籤重疊） */}
        <div className="xl:col-span-4 min-w-0">
          <StrategySignalRulerCard
            symbol="BTC-USDT-SWAP"
            subtitle={`計畫試算 · 建議 ${math.suggestedLeverage.toFixed(2)}x · 單筆風險 ${math.planRiskPct.toFixed(1)}%`}
            side={planPreview.side}
            statusLabel={negativeEdge ? "負期望警示" : exceedsSingleSymbolCap ? "超單幣上限" : "試算預覽"}
            statusTone={negativeEdge ? "down" : exceedsSingleSymbolCap ? "warn" : "primary"}
            currentPrice={planPreview.entry}
            currentPriceLabel="計畫進場基準"
            entryPrice={planPreview.entry}
            riskRewardText={planPreview.rrText}
            breakEvenText={`損平 ≥ ${math.effectiveBreakEvenWinRatePct.toFixed(1)}%`}
            levels={planPreview.levels}
            footnote="純數學推演卡，隨左側參數即時更新"
            className="bg-white/[0.02]"
          />
        </div>

        {/* 右側算術總表與連虧壓力測試 */}
        <div className="xl:col-span-4 space-y-3 font-mono text-xs">
          {/* 關鍵算術對照列 */}
          <dl className="divide-y divide-border/50 border-y border-border/70">
            <div className="flex flex-wrap items-center justify-between gap-2 py-1.5">
              <dt className="text-muted-foreground">凱利倉位階梯（全 / 半 / 1/3 / 1/4）</dt>
              <dd className="num text-foreground">
                <span>{math.fullKellyPct.toFixed(1)}%</span>
                <span className="mx-1.5 text-muted-foreground">/</span>
                <strong className="text-primary">{math.halfKellyPct.toFixed(1)}%</strong>
                <span className="mx-1.5 text-muted-foreground">/</span>
                <span>{math.thirdKellyPct.toFixed(1)}%</span>
                <span className="mx-1.5 text-muted-foreground">/</span>
                <span>{math.quarterKellyPct.toFixed(1)}%</span>
              </dd>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 py-1.5">
              <dt className="text-muted-foreground">扣費實質盈虧比 · 損平勝率 1 / (1 + R)</dt>
              <dd className="num text-foreground">
                <span className="text-primary font-semibold">{math.effectivePayoffRatio.toFixed(2)} R</span>
                <span className="mx-1.5 text-muted-foreground">·</span>
                <span>需勝率 {">="} {math.effectiveBreakEvenWinRatePct.toFixed(1)}%</span>
                <span className="ml-1.5 text-t1 text-muted-foreground">
                  (未扣費 {math.rawBreakEvenWinRatePct.toFixed(1)}%)
                </span>
              </dd>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 py-1.5">
              <dt className="text-muted-foreground">單筆期望值 · 費用對 1R 侵蝕</dt>
              <dd className="num">
                <span className={cn("font-semibold", math.expectancyR >= 0 ? "text-up" : "text-down")}>
                  {math.expectancyR >= 0 ? "+" : ""}
                  {math.expectancyR.toFixed(3)} R
                </span>
                <span className="mx-1.5 text-muted-foreground">·</span>
                <span className="text-muted-foreground">
                  停損距 {math.stopDistancePct.toFixed(2)}% · 費用侵蝕 {(math.feeDragR * 100).toFixed(1)}%
                </span>
              </dd>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 py-1.5">
              <dt className="text-muted-foreground">
                計畫單筆風險 ({math.planRiskPct.toFixed(2)}%) → 建議名義倉位
              </dt>
              <dd className="num text-foreground">
                <strong className="text-primary">${math.suggestedNotional.toFixed(0)} USDT</strong>
                <span className="ml-1.5 text-t1 text-muted-foreground">
                  (風險 ${math.planRiskAmount.toFixed(1)} · 約 {math.suggestedLeverage.toFixed(2)}x)
                </span>
              </dd>
            </div>
          </dl>

          {/* 連續虧損回撤壓力表 */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-t2">
              <span className="text-muted-foreground font-sans font-medium">連續虧損回撤壓力表</span>
              <span className="text-t1 text-muted-foreground">按複利扣減剩餘權益</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-right text-t2">
                <thead>
                  <tr className="border-b border-border/70 text-t1 text-muted-foreground">
                    <th className="py-1 px-2 text-left font-normal">連虧次數</th>
                    <th className="py-1 px-2 font-normal">1% 風險剩餘</th>
                    <th className="py-1 px-2 font-normal">2% 風險剩餘</th>
                    <th className="py-1 px-2 font-normal text-primary">
                      計畫 ({math.planRiskPct.toFixed(1)}%) 剩餘
                    </th>
                    <th className="py-1 px-2 font-normal">回本所需漲幅</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/40">
                  {math.stressTable.map((row) => (
                    <tr key={row.streak}>
                      <td className="py-1 px-2 text-left text-foreground whitespace-nowrap">{row.streak} 連虧</td>
                      <td className="py-1 px-2 num text-muted-foreground">{row.remainingAt1Pct.toFixed(1)}%</td>
                      <td className="py-1 px-2 num text-muted-foreground">{row.remainingAt2Pct.toFixed(1)}%</td>
                      <td className="py-1 px-2 num font-semibold text-foreground">
                        {row.remainingAtPlanRisk.toFixed(1)}%
                      </td>
                      <td className="py-1 px-2 num text-down">+{row.recoveryNeededForPlanPct.toFixed(1)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </Panel>
  );
}
