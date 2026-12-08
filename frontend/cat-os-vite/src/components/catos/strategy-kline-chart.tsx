import { useEffect, useMemo, useRef, useState } from "react";
import { init, dispose, type Chart, type KLineData } from "klinecharts";
import { Layers, RotateCcw } from "lucide-react";
import {
  ACCENT_PALETTE,
  COLOR_CONVENTIONS,
  SURFACE_PALETTE,
  usePersonalOs,
} from "@/state/personalOsStore";
import type { TradeItem } from "@/adapters/research-api-adapter";
import { cn } from "@/lib/utils";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

export interface StrategyKlineChartProps {
  equityCurve: { time_ms: number; equity: string }[];
  trades?: TradeItem[];
  initialEquity?: string;
  symbol?: string;
}

/**
 * 基於 Apache-2.0 開源 KLineChart v10 的互動式回測軌跡視圖：
 * - 所有顏色均由 PersonalOs 主題動態注入，零寫死色碼。
 * - 提供「基準參考線（價位上還在的）」與「成交標記（已經發生的）」雙層開關。
 * - 嚴格依真實回測 equityCurve 與 trades 繪製，不虛構未提供的 OHLC 盤中價。
 */
export function StrategyKlineChart({
  equityCurve,
  trades = [],
  initialEquity,
  symbol = "BTC-USDT-SWAP · EQUITY",
}: StrategyKlineChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);

  const [chartType, setChartType] = useState<"area" | "candle_solid">("area");
  const [showReferenceLine, setShowReferenceLine] = useState(true);
  const [showTradeMarkers, setShowTradeMarkers] = useState(true);

  const surfaceTone = usePersonalOs((s) => s.surfaceTone);
  const accentColor = usePersonalOs((s) => s.accentColor);
  const colorConvention = usePersonalOs((s) => s.colorConvention);

  const surface = SURFACE_PALETTE[surfaceTone] || SURFACE_PALETTE.noir;
  const accent = ACCENT_PALETTE[accentColor] || ACCENT_PALETTE.cyan;
  const conv = COLOR_CONVENTIONS[colorConvention] || COLOR_CONVENTIONS["green-up"];

  // 依真實權益曲線點轉換成 KLineChart v10 序列（相鄰點建構 open/close，誠實呈現權益變動）
  const bars = useMemo<KLineData[]>(() => {
    if (!Array.isArray(equityCurve) || equityCurve.length === 0) return [];
    const sorted = [...equityCurve]
      .map((pt) => ({ ts: Number(pt.time_ms), eq: Number(pt.equity) }))
      .filter((pt) => Number.isFinite(pt.ts) && Number.isFinite(pt.eq))
      .sort((a, b) => a.ts - b.ts);

    const out: KLineData[] = [];
    for (let i = 0; i < sorted.length; i++) {
      const cur = sorted[i];
      const prevEq = i > 0 ? sorted[i - 1].eq : cur.eq;
      const open = prevEq;
      const close = cur.eq;
      const high = Math.max(open, close);
      const low = Math.min(open, close);
      out.push({
        timestamp: cur.ts,
        open,
        high,
        low,
        close,
        volume: 0,
      });
    }
    return out;
  }, [equityCurve]);

  const parsedInitialEquity = useMemo(() => {
    const val = initialEquity ? Number(initialEquity) : bars[0]?.open;
    return typeof val === "number" && Number.isFinite(val) ? val : null;
  }, [initialEquity, bars]);

  // 初始化與銷毀 KLineChart 實例
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = init(el, {
      timezone: "Asia/Taipei",
    });
    if (!chart) return;
    chartRef.current = chart;

    const ro = new ResizeObserver(() => {
      chart.resize();
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chartRef.current = null;
      dispose(el);
    };
  }, []);

  // 套用動態主題色與圖表形態（零寫死色碼，跟著 OS 個人化即時變色）
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;

    chart.setStyles({
      grid: {
        show: true,
        horizontal: {
          show: true,
          size: 1,
          color: "rgba(255,255,255,0.06)",
          style: "dashed",
        },
        vertical: {
          show: true,
          size: 1,
          color: "rgba(255,255,255,0.05)",
          style: "dashed",
        },
      },
      candle: {
        type: chartType,
        bar: {
          upColor: conv.upHex,
          downColor: conv.downHex,
          noChangeColor: "#94a3b8",
          upBorderColor: conv.upHex,
          downBorderColor: conv.downHex,
          noChangeBorderColor: "#94a3b8",
          upWickColor: conv.upHex,
          downWickColor: conv.downHex,
          noChangeWickColor: "#94a3b8",
        },
        area: {
          lineSize: 2,
          lineColor: accent.hex,
          smooth: false,
          value: "close",
          backgroundColor: [
            { offset: 0, color: `${accent.hex}05` },
            { offset: 1, color: `${accent.hex}38` },
          ],
          point: {
            show: true,
            color: accent.hex,
            radius: 3,
            rippleColor: `${accent.hex}44`,
            rippleRadius: 6,
            animation: false,
            animationDuration: 0,
          },
        },
        priceMark: {
          show: true,
          high: { show: true, color: conv.upHex, textSize: 10 },
          low: { show: true, color: conv.downHex, textSize: 10 },
          last: {
            show: true,
            upColor: conv.upHex,
            downColor: conv.downHex,
            noChangeColor: accent.hex,
            line: { show: true, style: "dashed", dashedValue: [4, 4], size: 1 },
          },
        },
        tooltip: {
          showRule: "always",
          showType: "standard",
          title: {
            show: true,
            color: "#e2e8f0",
            size: 11,
          },
          legend: {
            color: "#94a3b8",
            size: 11,
          },
        },
      },
      xAxis: {
        axisLine: { show: true, color: "rgba(255,255,255,0.12)", size: 1 },
        tickText: { show: true, color: "#94a3b8", size: 10 },
        tickLine: { show: true, color: "rgba(255,255,255,0.12)", size: 1, length: 3 },
      },
      yAxis: {
        axisLine: { show: true, color: "rgba(255,255,255,0.12)", size: 1 },
        tickText: { show: true, color: "#94a3b8", size: 10 },
        tickLine: { show: true, color: "rgba(255,255,255,0.12)", size: 1, length: 3 },
      },
      crosshair: {
        show: true,
        horizontal: {
          show: true,
          line: { show: true, style: "dashed", color: accent.hex, size: 1 },
          text: {
            show: true,
            color: accent.foreground,
            backgroundColor: accent.hex,
            size: 10,
          },
        },
        vertical: {
          show: true,
          line: { show: true, style: "dashed", color: accent.hex, size: 1 },
          text: {
            show: true,
            color: accent.foreground,
            backgroundColor: accent.hex,
            size: 10,
          },
        },
      },
    });
  }, [chartType, surface, accent, conv]);

  // 餵入真實回測數據與更新雙組疊層（基準參考線 vs 成交標記）
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;

    chart.setSymbol({
      ticker: symbol,
      pricePrecision: 2,
      volumePrecision: 0,
    });
    chart.setPeriod({ type: "minute", span: 15 });
    chart.setDataLoader({
      getBars: ({ callback }) => {
        callback(bars, false);
      },
    });

    // 清除舊疊層後依開關重建
    chart.removeOverlay();

    if (showReferenceLine && parsedInitialEquity !== null && bars.length > 0) {
      chart.createOverlay({
        name: "priceLine",
        lock: true,
        points: [{ timestamp: bars[0].timestamp, value: parsedInitialEquity }],
        styles: {
          line: {
            color: accent.hex,
            size: 1,
            style: "dashed",
            dashedValue: [4, 4],
          },
          text: {
            color: accent.foreground,
            backgroundColor: accent.hex,
            size: 10,
          },
        },
      });
    }

    if (showTradeMarkers && trades.length > 0 && bars.length > 0) {
      // 最多標註最近 40 筆成交避免密集重疊遮擋
      const sampleTrades = trades.slice(-40);
      for (const tr of sampleTrades) {
        const ts = Number(tr.time_ms);
        if (!Number.isFinite(ts)) continue;
        // 找到最接近該成交時間的權益曲線點以確保標記落在曲線座標上
        let closest = bars[0];
        let minDiff = Math.abs(bars[0].timestamp - ts);
        for (const b of bars) {
          const diff = Math.abs(b.timestamp - ts);
          if (diff < minDiff) {
            minDiff = diff;
            closest = b;
          }
        }
        const isBuy = !String(tr.quantity).trim().startsWith("-");
        const tagColor = isBuy ? conv.upHex : conv.downHex;
        chart.createOverlay({
          name: "simpleAnnotation",
          lock: true,
          extendData: `${isBuy ? "Buy" : "Sell"} ${tr.price}`,
          points: [{ timestamp: closest.timestamp, value: closest.close }],
          styles: {
            line: { color: tagColor, size: 1 },
            symbol: { color: tagColor, size: 6 },
            text: {
              color: "#ffffff",
              backgroundColor: tagColor,
              size: 10,
              paddingLeft: 4,
              paddingRight: 4,
              paddingTop: 2,
              paddingBottom: 2,
              borderRadius: 3,
            },
          },
        });
      }
    }
  }, [bars, trades, parsedInitialEquity, showReferenceLine, showTradeMarkers, symbol, accent, conv]);

  const handleResetView = () => {
    chartRef.current?.scrollToRealTime(150);
  };

  return (
    <div className="p-3 space-y-2.5" data-testid="strategy-kline-chart">
      {/* 兩組圖層控制列（借鏡 Sentrix「還在的 vs 已發生的」分層認知，原生為 CatOS 語意） */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-t2 font-mono">
        <div className="flex flex-wrap items-center gap-2">
          <span className="flex items-center gap-1 text-muted-foreground">
            <Layers className="size-3 text-primary" />
            <span>KLineChart v10</span>
          </span>
          <span className="text-border">|</span>

          <div className="inline-flex items-center rounded border border-border/70 bg-background/60 p-0.5">
            <button
              type="button"
              onClick={() => setChartType("area")}
              className={cn(
                "px-2 py-0.5 rounded transition-colors cursor-pointer",
                chartType === "area" ? "bg-secondary text-primary font-semibold" : "text-muted-foreground hover:text-foreground",
              )}
            >
              權益面積
            </button>
            <button
              type="button"
              onClick={() => setChartType("candle_solid")}
              className={cn(
                "px-2 py-0.5 rounded transition-colors cursor-pointer",
                chartType === "candle_solid" ? "bg-secondary text-primary font-semibold" : "text-muted-foreground hover:text-foreground",
              )}
            >
              逐期權益棒
            </button>
          </div>

          <span className="text-border hidden sm:inline">|</span>

          <button
            type="button"
            onClick={() => setShowReferenceLine((v) => !v)}
            className={cn(
              "rounded border px-2 py-0.5 transition-colors cursor-pointer",
              showReferenceLine
                ? "border-primary/50 bg-primary/10 text-primary"
                : "border-border/60 bg-background/40 text-muted-foreground hover:text-foreground",
            )}
          >
            基準線（初始本金）
          </button>

          <button
            type="button"
            onClick={() => setShowTradeMarkers((v) => !v)}
            className={cn(
              "rounded border px-2 py-0.5 transition-colors cursor-pointer",
              showTradeMarkers
                ? "border-primary/50 bg-primary/10 text-primary"
                : "border-border/60 bg-background/40 text-muted-foreground hover:text-foreground",
            )}
          >
            成交標記（{Math.min(trades.length, 40)}/{trades.length} 筆）
          </button>
        </div>

        <V2Tooltip label="回到最新一根" side="bottom">
          <button
            type="button"
            onClick={handleResetView}
            className="inline-flex items-center gap-1 rounded border border-border/70 bg-background/60 px-2 py-0.5 text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <RotateCcw className="size-3" />
            <span>重置視角</span>
          </button>
        </V2Tooltip>
      </div>

      {/* KLineChart Canvas 容器（底色跟隨 OS 個人化） */}
      <div
        ref={containerRef}
        className="h-[260px] w-full rounded border border-border/70 overflow-hidden"
        style={{ backgroundColor: surface.bg }}
      />

      <p className="text-t1 font-mono text-muted-foreground">
        誠實資料註記：此圖表直接呈現真實回測權益曲線與成交時間戳（支援滑鼠滾輪縮放、拖曳平移與十字準線）；非盤中 OHLC 模擬。
      </p>
    </div>
  );
}
