import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useMemo, useRef, useState } from "react";
import { init, dispose, type Chart, type KLineData } from "klinecharts";
import {
  AlertTriangle,
  ArrowUpRight,
  Bot,
  ChevronDown,
  Layers,
  Plus,
  Radio,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import { useIsMobile } from "@/hooks/use-mobile";
import { AppShell } from "@/components/catos/shell";
import { V2IconButton } from "@/v2/components/V2Tooltip";
import { V2Select } from "@/v2/components/V2Select";
import {
  fetchLiveCandles,
  fetchProCandles,
  fetchProCatalog,
  fetchProSmcAnalysis,
  getCachedLiveCandles,
  getCachedProCandles,
  getCachedProCatalog,
  getCachedProSmcAnalysis,
  type ProCandlesResponse,
  type ProSmcResponse,
  type ProSymbolMeta,
} from "@/adapters/pro-analytics-adapter";
import {
  ACCENT_PALETTE,
  COLOR_CONVENTIONS,
  SURFACE_PALETTE,
  usePersonalOs,
} from "@/state/personalOsStore";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/pro-chart")({
  component: ProChartPage,
});

interface ChartTab {
  id: string;
  symbol: string;
  interval: string;
}

interface IndicatorBundle {
  id: string;
  nameZh: string;
  descZh: string;
  mainIndicators: string[];
  subIndicators: string[];
}

const INDICATOR_BUNDLES: IndicatorBundle[] = [
  {
    id: "trend-momentum",
    nameZh: "趨勢動量",
    descZh: "EMA ＋ 布林通道 ＋ MACD 副圖",
    mainIndicators: ["EMA", "BOLL"],
    subIndicators: ["MACD"],
  },
  {
    id: "breakout",
    nameZh: "突破交易",
    descZh: "布林通道 ＋ 均線 ＋ RSI 動能",
    mainIndicators: ["BOLL", "MA"],
    subIndicators: ["RSI"],
  },
  {
    id: "swing",
    nameZh: "波段交易",
    descZh: "EMA ＋ KDJ ＋ RSI 雙副圖",
    mainIndicators: ["EMA"],
    subIndicators: ["RSI", "KDJ"],
  },
  {
    id: "mean-reversion",
    nameZh: "均值回歸",
    descZh: "布林通道 ＋ RSI ＋ CCI",
    mainIndicators: ["BOLL"],
    subIndicators: ["RSI", "CCI"],
  },
  {
    id: "structure",
    nameZh: "結構派裸 K",
    descZh: "乾淨主圖配支撐壓力線，專注高低點與 BOS",
    mainIndicators: [],
    subIndicators: ["RSI"],
  },
  {
    id: "ichimoku-ema",
    nameZh: "長線均線帶",
    descZh: "MA ＋ EMA ＋ MACD 趨勢追蹤",
    mainIndicators: ["MA", "EMA"],
    subIndicators: ["MACD"],
  },
];

type CandleStyle = "candle_solid" | "candle_stroke" | "ohlc" | "area";

const CANDLE_STYLES: { id: CandleStyle; labelZh: string }[] = [
  { id: "candle_solid", labelZh: "實心 K 線" },
  { id: "candle_stroke", labelZh: "空心 K 線" },
  { id: "ohlc", labelZh: "美國線" },
  { id: "area", labelZh: "面積線" },
];

function fmtPrice(v: number | null | undefined) {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  if (v >= 1000) return v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  if (v >= 10) return v.toLocaleString("en-US", { maximumFractionDigits: 3 });
  return v.toLocaleString("en-US", { maximumFractionDigits: 5 });
}

function fmtUsdCompact(v: number | null | undefined) {
  if (v === null || v === undefined || !Number.isFinite(v) || v <= 0) return "—";
  if (v >= 1e9) return `$${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `$${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `$${(v / 1e3).toFixed(0)}K`;
  return `$${v.toFixed(0)}`;
}

function fmtCountdown(sec: number | null | undefined) {
  if (sec === null || sec === undefined || !Number.isFinite(sec) || sec <= 0) return null;
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return `${String(h).padStart(2, "0")}h ${String(m).padStart(2, "0")}m`;
}

const LIVE_INTERVALS = ["5m", "15m", "1H", "4H", "1D"];

function ProChartPage() {
  const { language } = useI18n();
  const isZh = language === "zh-TW";

  const surfaceTone = usePersonalOs((s) => s.surfaceTone);
  const accentColor = usePersonalOs((s) => s.accentColor);
  const colorConvention = usePersonalOs((s) => s.colorConvention);
  const surface = SURFACE_PALETTE[surfaceTone] || SURFACE_PALETTE.oled;
  const accent = ACCENT_PALETTE[accentColor] || ACCENT_PALETTE.amber;
  const conv = COLOR_CONVENTIONS[colorConvention] || COLOR_CONVENTIONS["green-up"];

  const [dataSource, setDataSource] = useState<"live" | "archive">("live");
  const [symbols, setSymbols] = useState<ProSymbolMeta[]>(() => getCachedProCatalog()?.symbols ?? []);
  const [tabs, setTabs] = useState<ChartTab[]>([
    { id: "t-btc", symbol: "BTC-USDT-SWAP", interval: "4H" },
    { id: "t-eth", symbol: "ETH-USDT-SWAP", interval: "4H" },
    { id: "t-sol", symbol: "SOL-USDT-SWAP", interval: "4H" },
  ]);
  const [activeTabId, setActiveTabId] = useState("t-btc");

  const activeTab = useMemo(
    () => tabs.find((t) => t.id === activeTabId) || tabs[0],
    [tabs, activeTabId]
  );

  const [bundleId, setBundleId] = useState("trend-momentum");
  const [candleStyle, setCandleStyle] = useState<CandleStyle>("candle_solid");
  const [showKeyLevels, setShowKeyLevels] = useState(true);
  const [showBundleDrawer, setShowBundleDrawer] = useState(false);
  const [mobileQuoteExpanded, setMobileQuoteExpanded] = useState(false);
  const isMobile = useIsMobile();

  const [payload, setPayload] = useState<ProCandlesResponse | null>(
    () => getCachedLiveCandles("BTC-USDT-SWAP", "4H", 300) ?? null
  );
  const [smc, setSmc] = useState<ProSmcResponse | null>(
    () => getCachedProSmcAnalysis("BTC-USDT-SWAP", "4H") ?? null
  );
  const [loading, setLoading] = useState(
    () => !getCachedLiveCandles("BTC-USDT-SWAP", "4H", 300)
  );
  const [error, setError] = useState<string | null>(null);

  const chartHostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const reqGenRef = useRef(0);

  useEffect(() => {
    fetchProCatalog()
      .then((cat) => setSymbols(cat.symbols))
      .catch(() => {});
  }, []);

  const currentSymbolMeta = useMemo(
    () => symbols.find((s) => s.symbol === activeTab.symbol),
    [symbols, activeTab.symbol]
  );
  const archiveIntervals = currentSymbolMeta?.intervals ?? ["4H"];
  const availableIntervals = dataSource === "live" ? LIVE_INTERVALS : archiveIntervals;

  const reloadData = (forceRefresh = false) => {
    const gen = ++reqGenRef.current;
    const smcInterval = archiveIntervals.includes(activeTab.interval)
      ? activeTab.interval
      : "4H";

    // 先同步吃快取（切換已瀏覽過的幣種或週期 0ms 瞬切）
    if (!forceRefresh) {
      const cachedCandles =
        dataSource === "live"
          ? getCachedLiveCandles(activeTab.symbol, activeTab.interval, 300)
          : getCachedProCandles(activeTab.symbol, activeTab.interval, 360);
      const cachedSmc = getCachedProSmcAnalysis(activeTab.symbol, smcInterval);
      if (cachedCandles) {
        setPayload(cachedCandles);
        setLoading(false);
      } else {
        setLoading(true);
      }
      if (cachedSmc) setSmc(cachedSmc);
    } else {
      setLoading(true);
    }
    setError(null);

    // K 線與 SMC 分析徹底解耦：K 線回來瞬間就畫圖，不被慢速 SMC 拖住
    const candlesPromise =
      dataSource === "live"
        ? fetchLiveCandles(activeTab.symbol, activeTab.interval, 300, forceRefresh)
        : fetchProCandles(activeTab.symbol, activeTab.interval, 360, forceRefresh);

    candlesPromise
      .then((candlesData) => {
        if (reqGenRef.current !== gen) return;
        setPayload(candlesData);
      })
      .catch((err: Error) => {
        if (reqGenRef.current !== gen) return;
        setError(err.message || "無法載入 K 線資料");
      })
      .finally(() => {
        if (reqGenRef.current === gen) setLoading(false);
      });

    fetchProSmcAnalysis(activeTab.symbol, smcInterval, forceRefresh)
      .then((smcData) => {
        if (reqGenRef.current !== gen) return;
        setSmc(smcData);
      })
      .catch(() => {
        if (reqGenRef.current !== gen) return;
        setSmc(null);
      });
  };

  useEffect(() => {
    reloadData(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab.symbol, activeTab.interval, dataSource]);

  // Init KLineChart once (ResizeObserver 用 rAF 節流避免側欄動畫或縮放期間重複重繪 Canvas)
  useEffect(() => {
    const el = chartHostRef.current;
    if (!el) return;
    const chart = init(el, { timezone: "Asia/Taipei" });
    if (!chart) return;
    chartRef.current = chart;
    let rafId: number | null = null;
    const ro = new ResizeObserver(() => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        rafId = null;
        chart.resize();
      });
    });
    ro.observe(el);
    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      ro.disconnect();
      chartRef.current = null;
      dispose(el);
    };
  }, []);

  // Apply styles + data + bundle indicators + key levels
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;

    const chartFontFamily = '"JetBrains Mono", "SF Mono", "Menlo", "Consolas", ui-monospace, monospace';

    chart.setStyles({
      grid: {
        show: true,
        horizontal: { show: true, size: 1, color: "rgba(255,255,255,0.06)", style: "dashed" },
        vertical: { show: true, size: 1, color: "rgba(255,255,255,0.04)", style: "dashed" },
      },
      candle: {
        type: candleStyle,
        bar: {
          upColor: conv.upHex,
          downColor: conv.downHex,
          noChangeColor: "#8a8d96",
          upBorderColor: conv.upHex,
          downBorderColor: conv.downHex,
          noChangeBorderColor: "#8a8d96",
          upWickColor: conv.upHex,
          downWickColor: conv.downHex,
          noChangeWickColor: "#8a8d96",
        },
        area: {
          lineSize: 2,
          lineColor: accent.hex,
          backgroundColor: [
            { offset: 0, color: `${accent.hex}30` },
            { offset: 1, color: `${accent.hex}02` },
          ],
        },
        priceMark: {
          show: true,
          high: {
            textSize: 10,
            textFamily: chartFontFamily,
          },
          low: {
            textSize: 10,
            textFamily: chartFontFamily,
          },
          last: {
            show: true,
            upColor: conv.upHex,
            downColor: conv.downHex,
            noChangeColor: accent.hex,
            line: { show: true, style: "dashed", size: 1 },
          },
        },
        tooltip: {
          showRule: isMobile ? "follow_cross" : "always",
          showType: isMobile ? "rect" : "standard",
        },
      },
      indicator: {
        tooltip: {
          showRule: isMobile ? "follow_cross" : "always",
          showType: isMobile ? "rect" : "standard",
        },
      },
      xAxis: {
        axisLine: { color: "rgba(255,255,255,0.10)" },
        tickText: { color: "#8a8d96", size: 11, family: chartFontFamily },
      },
      yAxis: {
        axisLine: { color: "rgba(255,255,255,0.10)" },
        tickText: { color: "#8a8d96", size: 11, family: chartFontFamily },
      },
      separator: { color: "rgba(255,255,255,0.08)" },
      crosshair: {
        horizontal: {
          line: { color: "rgba(255,255,255,0.28)", style: "dashed" },
          text: { backgroundColor: surface.raised, color: "#f2f2f2" },
        },
        vertical: {
          line: { color: "rgba(255,255,255,0.28)", style: "dashed" },
          text: { backgroundColor: surface.raised, color: "#f2f2f2" },
        },
      },
    });
  }, [candleStyle, conv, accent, surface, isMobile]);

  // 1) K 線資料更新：只在 payload 變更時重建資料源（不再被切換指標或支撐壓力線牽連重算）
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !payload) return;

    const kdata: KLineData[] = payload.bars.map((b) => ({
      timestamp: b.t,
      open: b.o,
      high: b.h,
      low: b.l,
      close: b.c,
      volume: Math.abs(b.h - b.l) / Math.max(b.c, 1e-6) * 10000,
    }));

    const lastPrice = payload.summary.price || 100;
    const pricePrecision = lastPrice >= 1000 ? 1 : lastPrice >= 10 ? 3 : 5;
    chart.setSymbol({
      ticker: payload.symbol,
      pricePrecision,
      volumePrecision: 0,
    });
    const periodMap: Record<string, { type: "minute" | "hour" | "day"; span: number }> = {
      "5m": { type: "minute", span: 5 },
      "15m": { type: "minute", span: 15 },
      "1H": { type: "hour", span: 1 },
      "4H": { type: "hour", span: 4 },
      "1D": { type: "day", span: 1 },
    };
    chart.setPeriod(periodMap[payload.interval] ?? { type: "hour", span: 4 });
    chart.setDataLoader({
      getBars: ({ callback }) => {
        callback(kdata, false);
      },
    });
  }, [payload]);

  // 2) 技術指標套組更新：只重建指標窗格，不重新載入 K 線資料
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !payload) return;

    chart.removeIndicator();

    const bundle = INDICATOR_BUNDLES.find((b) => b.id === bundleId) || INDICATOR_BUNDLES[0];
    for (const ind of bundle.mainIndicators) {
      chart.createIndicator({ name: ind, paneId: "candle_pane" }, true);
    }
    const subHeight = bundle.subIndicators.length > 1 ? 92 : 112;
    bundle.subIndicators.forEach((sub, idx) => {
      const subPaneId = `sub_pane_${idx}`;
      chart.createIndicator({ name: sub, paneId: subPaneId }, false);
      chart.setPaneOptions({ id: subPaneId, height: subHeight, minHeight: 72 });
    });
    chart.setPaneOptions({ id: "candle_pane", minHeight: 240 });
    chart.overrideYAxis({ paneId: "candle_pane", gap: { top: 0.28, bottom: 0.1 } });
    chart.resize();
  }, [payload, bundleId]);

  // 3) 關鍵支撐／壓力位疊層：開關瞬間切換，不動 K 線與指標窗格
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !payload) return;

    chart.removeOverlay();
    if (showKeyLevels && payload.bars.length > 0) {
      const firstTs = payload.bars[0].t;
      const levels = [
        ...payload.key_levels.resistances.slice(0, 2).map((p) => ({ price: p, color: conv.downHex })),
        ...payload.key_levels.supports.slice(0, 2).map((p) => ({ price: p, color: conv.upHex })),
      ];
      for (const lv of levels) {
        chart.createOverlay({
          name: "priceLine",
          lock: true,
          points: [{ timestamp: firstTs, value: lv.price }],
          styles: {
            line: { color: lv.color, size: 1, style: "dashed" },
            text: { color: "#ffffff", backgroundColor: lv.color, size: 10 },
          },
        });
      }
    }
  }, [payload, showKeyLevels, conv]);

  const updateActiveTab = (patch: Partial<ChartTab>) => {
    setTabs((prev) =>
      prev.map((t) => (t.id === activeTab.id ? { ...t, ...patch } : t))
    );
  };

  const addNewTab = () => {
    const used = new Set(tabs.map((t) => t.symbol));
    const nextSym =
      symbols.find((s) => !used.has(s.symbol))?.symbol || "BNB-USDT-SWAP";
    const id = `t-${Date.now()}`;
    setTabs((prev) => [...prev, { id, symbol: nextSym, interval: "4H" }]);
    setActiveTabId(id);
  };

  const closeTab = (id: string) => {
    if (tabs.length <= 1) return;
    const next = tabs.filter((t) => t.id !== id);
    setTabs(next);
    if (activeTabId === id) setActiveTabId(next[0].id);
  };

  const summary = payload?.summary;
  const rangePct =
    summary && summary.high_24h > summary.low_24h
      ? Math.max(0, Math.min(100, ((summary.price - summary.low_24h) / (summary.high_24h - summary.low_24h)) * 100))
      : 50;
  const activeBundle = INDICATOR_BUNDLES.find((b) => b.id === bundleId) || INDICATOR_BUNDLES[0];
  const isLiveOk = dataSource === "live" && payload?.mode === "okx_public_live" && payload?.status !== "degraded";
  const isLiveDegraded = dataSource === "live" && (payload?.status === "degraded" || payload?.mode === "local_archive_fallback");
  const countdownText = fmtCountdown(summary?.countdown_sec);
  const fetchedTimeLabel = payload?.fetched_at
    ? new Date(payload.fetched_at).toLocaleTimeString("zh-TW", { hour12: false })
    : null;

  const switchDataSource = (next: "live" | "archive") => {
    setDataSource(next);
    if (next === "archive" && !archiveIntervals.includes(activeTab.interval)) {
      updateActiveTab({ interval: archiveIntervals.includes("4H") ? "4H" : archiveIntervals[0] });
    }
  };

  return (
    <AppShell>
      <div className="space-y-3">
        {/* 1. 多幣分頁標籤列（對標 Sentrix Pro Chart 頂部多標籤頁） */}
        <div className="flex flex-col gap-2 md:flex-row md:flex-wrap md:items-center md:justify-between">
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5 md:flex-wrap md:overflow-visible">
            {tabs.map((tab) => {
              const active = tab.id === activeTab.id;
              return (
                <div
                  key={tab.id}
                  className={cn(
                    "inline-flex h-8 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-lg border px-2.5 text-t2 transition-colors",
                    active
                      ? "border-primary/65 bg-primary/[0.10] text-foreground font-semibold"
                      : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                  )}
                >
                  <button
                    type="button"
                    onClick={() => setActiveTabId(tab.id)}
                    className="cursor-pointer num"
                  >
                    {tab.symbol.replace("-USDT-SWAP", "")} · {tab.interval}
                  </button>
                  {tabs.length > 1 && (
                    <button
                      type="button"
                      onClick={() => closeTab(tab.id)}
                      aria-label="關閉分頁"
                      className="rounded p-0.5 text-muted-foreground hover:text-foreground cursor-pointer"
                    >
                      <X className="size-3" />
                    </button>
                  )}
                </div>
              );
            })}
            <button
              type="button"
              onClick={addNewTab}
              className="inline-flex h-8 shrink-0 whitespace-nowrap items-center gap-1 rounded-lg border border-dashed border-white/[0.14] px-2.5 text-t2 text-muted-foreground hover:border-white/[0.28] hover:text-foreground cursor-pointer"
            >
              <Plus className="size-3.5" />
              <span>{isZh ? "新增分頁" : "New Tab"}</span>
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="radiogroup"
              aria-label="K 線資料來源"
              className="inline-flex h-7 items-center rounded-full border border-white/[0.10] bg-white/[0.04] p-0.5"
            >
              <button
                type="button"
                role="radio"
                aria-checked={dataSource === "live"}
                onClick={() => switchDataSource("live")}
                className={cn(
                  "inline-flex h-full items-center gap-1.5 rounded-full px-2.5 text-t1 font-medium cursor-pointer transition-colors",
                  dataSource === "live"
                    ? "bg-primary/20 text-primary font-semibold"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                <Radio className="size-3" />
                <span>{isZh ? "OKX 即時公開" : "OKX Live"}</span>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={dataSource === "archive"}
                onClick={() => switchDataSource("archive")}
                className={cn(
                  "inline-flex h-full items-center gap-1 rounded-full px-2.5 text-t1 font-medium cursor-pointer transition-colors",
                  dataSource === "archive"
                    ? "bg-white/[0.14] text-foreground font-semibold"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                <span>{isZh ? "本機歸檔" : "Archive"}</span>
              </button>
            </div>
            <div className="inline-flex items-center gap-1.5 text-t1 text-muted-foreground num">
              <span
                className={cn(
                  "size-1.5 rounded-full shrink-0",
                  dataSource === "archive"
                    ? "bg-muted-foreground/70"
                    : isLiveOk
                    ? "bg-emerald-400"
                    : "bg-amber-400"
                )}
              />
              <span>
                {dataSource === "archive"
                  ? "離線歷史歸檔"
                  : isLiveOk
                  ? `OKX 即時${fetchedTimeLabel ? ` · ${fetchedTimeLabel}` : ""}`
                  : isLiveDegraded
                  ? "外網不可達 · 已降級本機歸檔"
                  : "連線中"}
              </span>
            </div>
          </div>
        </div>

        {isLiveDegraded && (
          <div className="panel flex items-center gap-2 border-amber-500/35 bg-amber-500/[0.07] px-3.5 py-2 text-t2 text-amber-200">
            <AlertTriangle className="size-3.5 shrink-0 text-amber-400" />
            <span>
              OKX 公開即時行情暫時無法取得（{payload?.live_error ?? "網路異常"}），已自動降級顯示本機授權歷史歸檔，請勿視為即時報價。
            </span>
          </div>
        )}

        {/* 2. 報價與核心數據帶（手機預設兩小行：合約＋詳情 / 完整大字價格，不截斷任何數字，把首屏還給 K 線） */}
        <section className="panel px-3 py-2.5 md:px-4 md:py-3">
          <div className="flex flex-col gap-2.5 md:flex-row md:flex-wrap md:items-center md:justify-between md:gap-4">
            <div className="flex flex-col gap-2 md:flex-row md:items-center md:gap-3">
              <div className="flex items-center justify-between gap-2">
                <V2Select
                  aria-label="選擇交易對"
                  value={activeTab.symbol}
                  onChange={(nextSym) => {
                    const meta = symbols.find((s) => s.symbol === nextSym);
                    const nextIv =
                      dataSource === "live"
                        ? activeTab.interval
                        : meta?.intervals.includes(activeTab.interval)
                        ? activeTab.interval
                        : "4H";
                    updateActiveTab({ symbol: nextSym, interval: nextIv });
                  }}
                  mono
                  menuMinWidth={190}
                  className="min-w-0 flex-1 md:flex-initial md:min-w-[178px] font-semibold"
                  options={(symbols.length > 0
                    ? symbols
                    : [
                        { symbol: "BTC-USDT-SWAP" },
                        { symbol: "ETH-USDT-SWAP" },
                        { symbol: "SOL-USDT-SWAP" },
                      ]
                  ).map((s) => ({
                    value: s.symbol,
                    label: s.symbol,
                  }))}
                />

                <button
                  type="button"
                  onClick={() => setMobileQuoteExpanded((v) => !v)}
                  aria-expanded={mobileQuoteExpanded}
                  aria-label={mobileQuoteExpanded ? "收合行情詳情" : "展開行情詳情"}
                  className="touch-hit md:hidden inline-flex h-9 shrink-0 items-center gap-1 rounded-lg border border-white/[0.10] bg-white/[0.03] px-2.5 text-t2 text-muted-foreground cursor-pointer"
                >
                  <span>詳情</span>
                  <ChevronDown className={cn("size-3.5 transition-transform", mobileQuoteExpanded && "rotate-180")} />
                </button>
              </div>

              <div className="flex items-baseline gap-2.5">
                <span className="text-xl font-bold num text-foreground whitespace-nowrap">
                  {fmtPrice(summary?.price)}
                </span>
                {summary && (
                  <span
                    className={cn(
                      "text-t3 font-semibold num shrink-0 whitespace-nowrap",
                      summary.change_24h_pct >= 0 ? "text-up" : "text-down"
                    )}
                  >
                    {summary.change_24h_pct >= 0 ? "+" : ""}
                    {summary.change_24h_pct.toFixed(2)}%
                  </span>
                )}
              </div>
            </div>

            <div className={cn("flex-wrap items-center gap-3 md:gap-4 text-t2", mobileQuoteExpanded ? "flex border-t border-white/[0.06] pt-2.5 md:border-0 md:pt-0" : "hidden md:flex")}>
              <div>
                <div className="text-t1 text-muted-foreground">24h 高低價</div>
                <div className="mt-0.5 flex items-center gap-2 num">
                  <span className="text-muted-foreground">{fmtPrice(summary?.low_24h)}</span>
                  <span className="relative h-1.5 w-16 overflow-hidden rounded-full bg-white/[0.10]">
                    <span
                      className="absolute inset-y-0 left-0 rounded-full bg-primary"
                      style={{ width: `${rangePct}%` }}
                    />
                  </span>
                  <span className="text-foreground">{fmtPrice(summary?.high_24h)}</span>
                </div>
              </div>

              <div>
                <div className="text-t1 text-muted-foreground">
                  資金費率 / 年化{countdownText ? ` · 結算 ${countdownText}` : ""}
                </div>
                <div className="mt-0.5 font-semibold num">
                  <span className={(summary?.funding_rate_pct ?? 0) >= 0 ? "text-amber-300" : "text-emerald-400"}>
                    {summary ? `${summary.funding_rate_pct >= 0 ? "+" : ""}${summary.funding_rate_pct.toFixed(4)}%` : "—"}
                  </span>
                  <span className="ml-1.5 text-muted-foreground">
                    ({summary ? `${summary.funding_apr_pct >= 0 ? "+" : ""}${summary.funding_apr_pct.toFixed(1)}%` : "—"})
                  </span>
                </div>
              </div>

              {(summary?.oi_usd || summary?.vol_24h_usd) && (
                <div>
                  <div className="text-t1 text-muted-foreground">OI · 24h 成交額</div>
                  <div className="mt-0.5 font-semibold num text-foreground">
                    {fmtUsdCompact(summary?.oi_usd)} · {fmtUsdCompact(summary?.vol_24h_usd)}
                  </div>
                </div>
              )}

              <div>
                <div className="text-t1 text-muted-foreground">RSI(14) · ATR%</div>
                <div className="mt-0.5 font-semibold num text-foreground">
                  {summary?.rsi14 ?? "—"} · {summary?.atr_pct ? `${summary.atr_pct}%` : "—"}
                </div>
              </div>

              <div className="flex items-center gap-1.5">
                <Link
                  to="/ai-lab"
                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-primary/40 bg-primary/12 px-2.5 text-t2 font-medium text-primary hover:bg-primary/20"
                >
                  <Sparkles className="size-3.5" />
                  <span>計畫審查</span>
                </Link>
                <Link
                  to="/bot-studio"
                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-white/[0.12] bg-white/[0.04] px-2.5 text-t2 font-medium text-foreground/90 hover:bg-white/[0.08]"
                >
                  <Bot className="size-3.5" />
                  <span>網格試算</span>
                </Link>
              </div>
            </div>
          </div>
        </section>

        {/* 3. 主工作區：左 KLineChart 專業畫布 ＋ 右側 SMC 與關鍵價位面板 */}
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
          <section className="panel flex flex-col overflow-hidden xl:col-span-9">
            {/* 圖表工具列（手機單行橫滑精簡不疊三層） */}
            <div className="flex flex-col gap-1.5 border-b border-white/[0.07] px-2.5 py-2 md:flex-row md:flex-wrap md:items-center md:justify-between md:gap-2 md:px-3">
              <div className="flex items-center gap-0.5 overflow-x-auto pb-0.5 md:flex-wrap md:gap-1 md:overflow-visible md:pb-0">
                {availableIntervals.map((iv) => (
                  <button
                    key={iv}
                    type="button"
                    onClick={() => updateActiveTab({ interval: iv })}
                    className={cn(
                      "h-7 shrink-0 rounded-md px-2 text-t2 font-medium transition-colors cursor-pointer num md:px-2.5",
                      activeTab.interval === iv
                        ? "bg-primary/18 text-primary font-semibold"
                        : "text-muted-foreground hover:bg-white/[0.05] hover:text-foreground"
                    )}
                  >
                    {iv}
                  </button>
                ))}

                <span className="mx-0.5 h-4 w-px shrink-0 bg-white/[0.09] md:mx-1" />

                <button
                  type="button"
                  onClick={() => setShowBundleDrawer((v) => !v)}
                  className={cn(
                    "inline-flex h-7 shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2 text-t2 font-medium transition-colors cursor-pointer md:gap-1.5 md:px-2.5",
                    showBundleDrawer
                      ? "border-primary/60 bg-primary/15 text-primary"
                      : "border-white/[0.10] bg-white/[0.03] text-foreground/90 hover:bg-white/[0.07]"
                  )}
                >
                  <SlidersHorizontal className="size-3.5" />
                  <span>{isMobile ? activeBundle.nameZh : `指標組合：${activeBundle.nameZh}`}</span>
                </button>

                <button
                  type="button"
                  onClick={() => setShowKeyLevels((v) => !v)}
                  className={cn(
                    "inline-flex h-7 shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2 text-t2 font-medium transition-colors cursor-pointer md:gap-1.5 md:px-2.5",
                    showKeyLevels
                      ? "border-primary/50 bg-primary/12 text-primary"
                      : "border-white/[0.10] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Layers className="size-3.5" />
                  <span>{isMobile ? "價位線" : "關鍵價位線"}</span>
                </button>
              </div>

              <div className="flex items-center gap-1 overflow-x-auto md:overflow-visible">
                {CANDLE_STYLES.map((st) => (
                  <button
                    key={st.id}
                    type="button"
                    onClick={() => setCandleStyle(st.id)}
                    className={cn(
                      "h-7 shrink-0 whitespace-nowrap rounded-md px-2 text-t1 font-medium transition-colors cursor-pointer",
                      candleStyle === st.id
                        ? "bg-white/[0.14] text-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {st.labelZh}
                  </button>
                ))}
                <V2IconButton
                  size="sm"
                  tooltip="重新載入圖表"
                  onClick={() => reloadData(true)}
                  aria-label="重新載入圖表"
                  className="v2-icon-hover shrink-0"
                >
                  <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
                </V2IconButton>
              </div>
            </div>

            {/* 熱門指標組合平滑展開列 */}
            <div className="v2-accordion" data-open={showBundleDrawer ? "true" : "false"}>
              <div className="v2-accordion-inner">
                <div className="grid grid-cols-2 gap-2 border-b border-white/[0.07] bg-black/30 p-3 sm:grid-cols-3 lg:grid-cols-6">
                  {INDICATOR_BUNDLES.map((b) => {
                    const selected = b.id === bundleId;
                    return (
                      <button
                        key={b.id}
                        type="button"
                        onClick={() => {
                          setBundleId(b.id);
                          setShowBundleDrawer(false);
                        }}
                        className={cn(
                          "rounded-xl border p-2.5 text-left transition-colors cursor-pointer",
                          selected
                            ? "border-primary/70 bg-primary/[0.10]"
                          : "border-white/[0.08] bg-white/[0.02] hover:bg-white/[0.05]"
                      )}
                    >
                      <div className="text-t2 font-semibold text-foreground">{b.nameZh}</div>
                      <div className="mt-0.5 text-t1 text-muted-foreground leading-snug">{b.descZh}</div>
                    </button>
                  );
                })}
                </div>
              </div>
            </div>

            {/* KLineChart v10 容器 */}
            <div className="relative h-[460px] sm:h-[520px] xl:h-auto xl:min-h-[520px] xl:flex-1 w-full bg-background/40">
              <div ref={chartHostRef} className="size-full" />
              {loading && (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-black/35 text-t3 text-muted-foreground">
                  載入 {activeTab.symbol} {activeTab.interval}{" "}
                  {dataSource === "live" ? "OKX 公開即時 K 線中…" : "本機歷史歸檔 K 線中…"}
                </div>
              )}
              {error && (
                <div className="absolute inset-0 flex items-center justify-center bg-black/75 p-4 text-center text-t3 text-rose-400">
                  {error}
                </div>
              )}
            </div>
          </section>

          {/* 右側面板：即時 SMC 結構快覽 ＋ 支撐壓力價位梯 */}
          <aside className="space-y-3 xl:col-span-3">
            <section className="panel p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <h2 className="text-t4 font-semibold text-foreground shrink-0">SMC 結構快覽</h2>
                  <span className="truncate rounded bg-white/[0.05] px-1.5 py-0.5 text-t1 text-muted-foreground">
                    本機歸檔基準
                  </span>
                </div>
                <Link
                  to="/ai-lab"
                  className="inline-flex shrink-0 items-center gap-0.5 text-t1 font-medium text-primary hover:underline"
                >
                  <span>完整分析</span>
                  <ArrowUpRight className="size-3" />
                </Link>
              </div>
              {dataSource === "live" &&
                summary?.price &&
                smc?.plan?.entry_high &&
                Math.abs(smc.plan.entry_high - summary.price) / summary.price > 0.05 && (
                  <div className="rounded-lg border border-amber-500/25 bg-amber-500/[0.06] px-2.5 py-1.5 text-t1 text-amber-200/90 leading-snug">
                    SMC 結構價位係依本機歷史歸檔計算，與目前 OKX 即時價有落差，僅供結構參考。
                  </div>
                )}

              {smc ? (
                <>
                  <div className="flex items-baseline justify-between border-b border-white/[0.07] pb-2.5">
                    <div className="flex items-center gap-2">
                      <span
                        className={cn(
                          "rounded-md px-2 py-0.5 text-t2 font-semibold",
                          smc.side === "long"
                            ? "bg-emerald-500/15 text-emerald-400"
                            : "bg-rose-500/15 text-rose-400"
                        )}
                      >
                        {smc.side_zh}
                      </span>
                      <span className="text-t2 text-muted-foreground">{smc.conviction}</span>
                    </div>
                    <span className="text-lg font-bold num text-foreground">{smc.score}</span>
                  </div>

                  <div className="grid grid-cols-2 gap-2 text-t2 num">
                    <div>
                      <div className="text-t1 text-muted-foreground">參考入場區</div>
                      <div className="font-medium text-foreground">
                        {fmtPrice(smc.plan.entry_low)}–{fmtPrice(smc.plan.entry_high)}
                      </div>
                    </div>
                    <div>
                      <div className="text-t1 text-muted-foreground">參考止損</div>
                      <div className="font-medium text-down">{fmtPrice(smc.plan.stop_loss)}</div>
                    </div>
                    <div>
                      <div className="text-t1 text-muted-foreground">目標一 (1.8R)</div>
                      <div className="font-medium text-up">{fmtPrice(smc.plan.tp1)}</div>
                    </div>
                    <div>
                      <div className="text-t1 text-muted-foreground">目標二 (3.0R)</div>
                      <div className="font-medium text-up">{fmtPrice(smc.plan.tp2)}</div>
                    </div>
                  </div>

                  <div className="space-y-1.5 border-t border-white/[0.07] pt-2.5">
                    {smc.confluence.items.map((it) => (
                      <div key={it.name} className="space-y-0.5">
                        <div className="flex items-center justify-between text-t1">
                          <span className="text-muted-foreground">{it.name}</span>
                          <span className="num font-medium text-foreground">
                            {it.score}/{it.max}
                          </span>
                        </div>
                        <div className="h-1 overflow-hidden rounded-full bg-white/[0.08]">
                          <div
                            className="h-full rounded-full bg-primary"
                            style={{ width: `${(it.score / it.max) * 100}%` }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </>
              ) : (
                <p className="text-t2 text-muted-foreground">載入結構資料中…</p>
              )}
            </section>

            {/* 關鍵壓力與支撐位 */}
            <section className="panel p-4 space-y-2.5">
              <h2 className="text-t4 font-semibold text-foreground">關鍵轉折價位梯</h2>
              <div className="space-y-1 text-t2 num">
                {(payload?.key_levels.resistances ?? []).slice().reverse().map((p, idx) => (
                  <div key={`r-${idx}`} className="flex items-center justify-between py-1 border-b border-white/[0.05]">
                    <span className="text-t1 text-down">壓力 R{payload!.key_levels.resistances.length - idx}</span>
                    <span className="font-medium text-foreground">{fmtPrice(p)}</span>
                  </div>
                ))}
                <div className="flex items-center justify-between rounded-lg bg-primary/12 px-2.5 py-1.5 font-semibold text-primary">
                  <span className="text-t1">最新收盤</span>
                  <span>{fmtPrice(summary?.price)}</span>
                </div>
                {(payload?.key_levels.supports ?? []).map((p, idx) => (
                  <div key={`s-${idx}`} className="flex items-center justify-between py-1 border-b border-white/[0.05] last:border-none">
                    <span className="text-t1 text-up">支撐 S{idx + 1}</span>
                    <span className="font-medium text-foreground">{fmtPrice(p)}</span>
                  </div>
                ))}
              </div>
            </section>
          </aside>
        </div>
      </div>
    </AppShell>
  );
}
