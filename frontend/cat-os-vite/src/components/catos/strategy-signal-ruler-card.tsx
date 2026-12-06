import { useMemo } from "react";
import { ArrowDownRight, ArrowUpRight, ChevronRight, Minus, ShieldCheck } from "lucide-react";
import { cn } from "@/lib/utils";
import { formatDecimal } from "@/lib/format";

export interface SignalRulerLevel {
  id: string;
  label: string;
  price: number;
  kind: "stop" | "entry" | "target" | "reference";
  detail?: string;
}

export interface StrategySignalRulerCardProps {
  symbol: string;
  subtitle: string;
  side: "long" | "short" | "flat";
  statusLabel: string;
  statusTone?: "primary" | "up" | "down" | "warn" | "muted";
  currentPrice?: number | null;
  currentPriceLabel?: string;
  entryPrice?: number | null;
  riskRewardText?: string;
  breakEvenText?: string;
  levels: SignalRulerLevel[];
  footnote?: string;
  actionLabel?: string;
  onAction?: () => void;
  className?: string;
}

interface PositionedTick {
  id: string;
  label: string;
  price: number;
  kind: SignalRulerLevel["kind"];
  pct: number; // 4..96
  row: 0 | 1; // 防碰撞交錯層
}

/**
 * 計算防重疊水平刻度：
 * 解決 Sentrix iOS 訊號卡「目標 2 與目標 3 相鄰過近導致文字重疊」的實機瑕疵——
 * 若兩相鄰標籤水平距離小於 16%，自動交錯至第二層（row 1）並拉引線。
 */
export function computeStaggeredTicks(levels: SignalRulerLevel[]): {
  ticks: PositionedTick[];
  minPrice: number;
  maxPrice: number;
  toPct: (p: number) => number;
} {
  const valid = levels.filter((l) => Number.isFinite(l.price) && l.price > 0);
  if (valid.length === 0) {
    return { ticks: [], minPrice: 0, maxPrice: 1, toPct: () => 50 };
  }
  const prices = valid.map((l) => l.price);
  const lo = Math.min(...prices);
  const hi = Math.max(...prices);
  const span = hi - lo || Math.max(1, lo * 0.02);
  const toPct = (p: number) => {
    const raw = ((p - lo) / span) * 88 + 6;
    return Math.max(4, Math.min(96, raw));
  };

  const sorted = [...valid]
    .map((l) => ({
      id: l.id,
      label: l.label,
      price: l.price,
      kind: l.kind,
      pct: toPct(l.price),
      row: 0 as 0 | 1,
    }))
    .sort((a, b) => a.pct - b.pct);

  let lastRow0Pct = -100;
  let lastRow1Pct = -100;
  for (const item of sorted) {
    if (item.pct - lastRow0Pct >= 16) {
      item.row = 0;
      lastRow0Pct = item.pct;
    } else if (item.pct - lastRow1Pct >= 16) {
      item.row = 1;
      lastRow1Pct = item.pct;
    } else {
      // 極端密集時選較遠的一層
      if (item.pct - lastRow0Pct >= item.pct - lastRow1Pct) {
        item.row = 0;
        lastRow0Pct = item.pct;
      } else {
        item.row = 1;
        lastRow1Pct = item.pct;
      }
    }
  }

  return { ticks: sorted, minPrice: lo, maxPrice: hi, toPct };
}

function fmtPrice(v: number): string {
  const digits = v >= 1000 ? 1 : v >= 10 ? 2 : 4;
  return formatDecimal(String(v), { digits });
}

function fmtDiffPct(price: number, base: number | null | undefined): string {
  if (!base || !Number.isFinite(base) || base <= 0) return "—";
  const pct = ((price - base) / base) * 100;
  if (Math.abs(pct) < 0.005) return "—";
  return `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
}

/**
 * 結構化策略價位尺卡（對標並超越 Sentrix VIP 頻道訊號卡）
 * - 頂部標的＋狀態膠囊（靜態實心點、零動畫）
 * - 三欄決策頭：方向膠囊｜盈虧比與損平勝率｜即時標記價
 * - 防重疊紅綠風險報酬進度尺＋即時現價倒三角
 * - 由高到低排序之「價位｜價格｜距基準 %」結構化表
 * - 嚴格唯讀：絕不含實盤下單或解除風控鎖按鈕
 */
export function StrategySignalRulerCard({
  symbol,
  subtitle,
  side,
  statusLabel,
  statusTone = "primary",
  currentPrice,
  currentPriceLabel = "現價 · 標記",
  entryPrice,
  riskRewardText,
  breakEvenText,
  levels,
  footnote = "確定性唯讀視圖 · 非投資建議，不自動下單",
  actionLabel,
  onAction,
  className,
}: StrategySignalRulerCardProps) {
  const basePrice = entryPrice ?? currentPrice ?? null;

  const { ticks, toPct } = useMemo(() => computeStaggeredTicks(levels), [levels]);
  const hasSecondRow = ticks.some((t) => t.row === 1);

  const entryTick = ticks.find((t) => t.kind === "entry");
  const stopTick = ticks.find((t) => t.kind === "stop");
  const targetTicks = ticks.filter((t) => t.kind === "target");

  // 計算紅段（止損↔進場）與綠段（進場↔最遠目標）
  const redSpan = useMemo(() => {
    if (!stopTick) return null;
    const anchorPct = entryTick ? entryTick.pct : currentPrice ? toPct(currentPrice) : 50;
    const left = Math.min(stopTick.pct, anchorPct);
    const width = Math.abs(anchorPct - stopTick.pct);
    return { left, width };
  }, [stopTick, entryTick, currentPrice, toPct]);

  const greenSpan = useMemo(() => {
    if (targetTicks.length === 0) return null;
    const anchorPct = entryTick ? entryTick.pct : currentPrice ? toPct(currentPrice) : 50;
    const furthest = targetTicks.reduce(
      (best, cur) => (Math.abs(cur.pct - anchorPct) > Math.abs(best.pct - anchorPct) ? cur : best),
      targetTicks[0]
    );
    const left = Math.min(furthest.pct, anchorPct);
    const width = Math.abs(furthest.pct - anchorPct);
    return { left, width };
  }, [targetTicks, entryTick, currentPrice, toPct]);

  const pointerPct = useMemo(() => {
    if (!currentPrice || !Number.isFinite(currentPrice) || ticks.length === 0) return null;
    return toPct(currentPrice);
  }, [currentPrice, ticks.length, toPct]);

  // 表格由高到低排序（與看盤價格梯方向完全一致）
  const tableRows = useMemo(
    () =>
      [...levels]
        .filter((l) => Number.isFinite(l.price) && l.price > 0)
        .sort((a, b) => b.price - a.price),
    [levels]
  );

  const shortCoin = symbol.split("-")[0]?.replace(/USDT$/i, "") || symbol.slice(0, 3);

  const statusPillClass =
    statusTone === "up"
      ? "bg-up/14 text-up"
      : statusTone === "down"
      ? "bg-down/14 text-down"
      : statusTone === "warn"
      ? "bg-warn/14 text-warn"
      : statusTone === "muted"
      ? "bg-white/[0.06] text-muted-foreground"
      : "bg-primary/14 text-primary";

  const statusDotClass =
    statusTone === "up"
      ? "bg-up"
      : statusTone === "down"
      ? "bg-down"
      : statusTone === "warn"
      ? "bg-warn"
      : statusTone === "muted"
      ? "bg-muted-foreground"
      : "bg-primary";

  return (
    <div
      className={cn(
        "rounded-md border border-white/[0.08] bg-surface p-4 flex flex-col gap-3.5 min-w-0",
        className
      )}
      data-testid="strategy-signal-ruler-card"
    >
      {/* 1. 頂部標的與狀態膠囊 */}
      <div className="flex items-center justify-between gap-2.5">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="grid size-9 shrink-0 place-items-center rounded-full bg-primary/16 text-primary font-mono text-t3 font-bold">
            {shortCoin.slice(0, 3)}
          </div>
          <div className="min-w-0">
            <div className="font-sans text-sm font-semibold text-foreground tracking-tight truncate">
              {symbol}
            </div>
            <div className="font-sans text-t1 text-muted-foreground break-words">
              {subtitle}
            </div>
          </div>
        </div>

        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-t1 font-sans font-medium shrink-0 whitespace-nowrap",
            statusPillClass
          )}
        >
          <span className={cn("size-1.5 rounded-full shrink-0", statusDotClass)} />
          <span>{statusLabel}</span>
        </span>
      </div>

      {/* 2. 核心 3 欄決策頭（方向｜盈虧比｜即時現價） */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <span
            className={cn(
              "inline-flex items-center gap-1.5 rounded-xl px-3 py-1.5 font-sans text-t3 font-semibold leading-none",
              side === "long"
                ? "bg-up/16 text-up"
                : side === "short"
                ? "bg-down/16 text-down"
                : "bg-white/[0.06] text-muted-foreground"
            )}
          >
            {side === "long" ? (
              <ArrowUpRight className="size-4 shrink-0" />
            ) : side === "short" ? (
              <ArrowDownRight className="size-4 shrink-0" />
            ) : (
              <Minus className="size-4 shrink-0" />
            )}
            <span>{side === "long" ? "做多" : side === "short" ? "做空" : "空手"}</span>
          </span>

          {riskRewardText && (
            <div className="flex flex-col">
              <span className="font-sans text-t1 text-muted-foreground leading-tight">
                {breakEvenText ? `盈虧比 · ${breakEvenText}` : "盈虧比"}
              </span>
              <span className="font-mono text-base font-semibold text-foreground tabular-nums leading-tight mt-0.5">
                {riskRewardText}
              </span>
            </div>
          )}
        </div>

        {currentPrice != null && Number.isFinite(currentPrice) && (
          <div className="text-right ml-auto">
            <div className="inline-flex items-center gap-1.5 font-sans text-t1 text-muted-foreground leading-tight">
              <span className="size-1.5 rounded-full bg-up shrink-0" />
              <span>{currentPriceLabel}</span>
            </div>
            <div className="font-mono text-base font-semibold text-foreground tabular-nums leading-tight mt-0.5">
              ${fmtPrice(currentPrice)}
            </div>
          </div>
        )}
      </div>

      {/* 3. 防碰撞紅綠風險報酬進度尺（含即時現價倒三角） */}
      {ticks.length >= 2 && (
        <div className="pt-2.5 pb-1">
          <div className="relative h-5">
            {/* 現價橘色倒三角指標 */}
            {pointerPct !== null && (
              <div
                style={{ left: `${pointerPct}%` }}
                title={`目前現價 $${fmtPrice(currentPrice!)}`}
                className="absolute -top-1 -translate-x-1/2 flex flex-col items-center pointer-events-none"
              >
                <span className="w-0 h-0 border-l-[5px] border-r-[5px] border-t-[6px] border-l-transparent border-r-transparent border-t-primary" />
              </div>
            )}

            {/* 基礎深軌 */}
            <div className="absolute left-0 right-0 top-2.5 h-1.5 rounded-full bg-white/[0.08]" />

            {/* 紅段（止損風險區） */}
            {redSpan && (
              <div
                style={{ left: `${redSpan.left}%`, width: `${redSpan.width}%` }}
                className="absolute top-2.5 h-1.5 rounded-full bg-down/75"
              />
            )}

            {/* 綠段（目標利潤區） */}
            {greenSpan && (
              <div
                style={{ left: `${greenSpan.left}%`, width: `${greenSpan.width}%` }}
                className="absolute top-2.5 h-1.5 rounded-full bg-up/75"
              />
            )}

            {/* 各關鍵價位豎線刻度 */}
            {ticks.map((tk) => (
              <span
                key={tk.id}
                style={{ left: `${tk.pct}%` }}
                className={cn(
                  "absolute top-1.5 -translate-x-1/2 rounded-full",
                  tk.kind === "entry"
                    ? "h-3.5 w-[2.5px] bg-foreground"
                    : tk.kind === "stop"
                    ? "h-3.5 w-[2px] bg-down"
                    : tk.kind === "target"
                    ? "h-3.5 w-[2px] bg-up"
                    : "h-3 w-[1.5px] bg-muted-foreground/70"
                )}
              />
            ))}
          </div>

          {/* 兩層防碰撞標籤列（標籤絕不互相重疊） */}
          <div className={cn("relative w-full mt-0.5", hasSecondRow ? "h-9" : "h-5")}>
            {ticks.map((tk) => (
              <div
                key={`lbl-${tk.id}`}
                style={{ left: `${tk.pct}%` }}
                className={cn(
                  "absolute -translate-x-1/2 whitespace-nowrap text-t1 font-sans leading-none",
                  tk.row === 0 ? "top-0.5" : "top-5",
                  tk.kind === "entry"
                    ? "text-foreground font-semibold"
                    : tk.kind === "stop"
                    ? "text-down/90"
                    : tk.kind === "target"
                    ? "text-up/90"
                    : "text-muted-foreground"
                )}
              >
                {tk.label}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 4. 結構化價位表（由高到低：目標 → 進場 → 止損） */}
      {tableRows.length > 0 && (
        <div className="rounded-xl bg-white/[0.025] border border-white/[0.06] overflow-hidden">
          <div className="grid grid-cols-[minmax(0,1fr)_auto_auto] gap-3 px-3 py-2 border-b border-white/[0.06] text-t1 font-sans text-muted-foreground">
            <span>價位</span>
            <span className="text-right min-w-[82px]">價格</span>
            <span className="text-right min-w-[68px]">
              {entryPrice ? "相較進場價" : "相較現價"}
            </span>
          </div>
          <div className="divide-y divide-white/[0.04]">
            {tableRows.map((row) => {
              const isEntry = row.kind === "entry";
              const isStop = row.kind === "stop";
              const isTarget = row.kind === "target";
              const diffStr = isEntry ? "—" : fmtDiffPct(row.price, basePrice);
              return (
                <div
                  key={row.id}
                  className={cn(
                    "grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-3 px-3 py-2 text-t2",
                    isEntry && "bg-white/[0.04]"
                  )}
                >
                  <div className="min-w-0">
                    <span
                      className={cn(
                        "font-sans truncate block",
                        isEntry
                          ? "font-semibold text-foreground"
                          : "text-foreground/85"
                      )}
                    >
                      {row.label}
                    </span>
                    {row.detail && (
                      <span className="font-sans text-t1 text-muted-foreground/80 truncate block">
                        {row.detail}
                      </span>
                    )}
                  </div>
                  <span
                    className={cn(
                      "font-mono font-semibold tabular-nums text-right min-w-[82px]",
                      isStop
                        ? "text-down"
                        : isTarget
                        ? "text-up"
                        : "text-foreground"
                    )}
                  >
                    {fmtPrice(row.price)}
                  </span>
                  <span
                    className={cn(
                      "font-mono tabular-nums text-right min-w-[68px]",
                      isEntry
                        ? "text-muted-foreground"
                        : isStop
                        ? "text-down"
                        : isTarget
                        ? "text-up"
                        : diffStr.startsWith("+")
                        ? "text-up"
                        : diffStr.startsWith("-")
                        ? "text-down"
                        : "text-muted-foreground"
                    )}
                  >
                    {diffStr}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 5. 誠實護欄底欄與安全入口 */}
      <div className="flex items-center justify-between gap-2 pt-0.5 text-t1 text-muted-foreground">
        <span className="inline-flex min-w-0 items-start gap-1.5 font-sans">
          <ShieldCheck className="size-3.5 text-primary/80 shrink-0" />
          <span className="min-w-0 break-words">{footnote}</span>
        </span>
        {actionLabel && onAction && (
          <button
            type="button"
            onClick={onAction}
            className="inline-flex items-center gap-0.5 font-sans font-medium text-foreground/85 hover:text-primary transition-colors cursor-pointer shrink-0"
          >
            <span>{actionLabel}</span>
            <ChevronRight className="size-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}
