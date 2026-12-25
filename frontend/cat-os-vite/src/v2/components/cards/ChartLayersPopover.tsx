import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Activity,
  Check,
  Crosshair,
  Layers,
  RotateCcw,
  Search,
  Shield,
  TrendingDown,
  TrendingUp,
  X,
  type LucideIcon,
} from "lucide-react";
import type { LiveOkxTickerRow } from "@/adapters/pro-analytics-adapter";
import { STRATEGY_SHORT_NAME } from "@/lib/portfolio-dashboard";
import { STRATEGY_COLOR, type StrategyInstance } from "@/adapters/strategy-instances-adapter";
import { useV2BotRosterStore } from "@/v2/store/v2BotRosterStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { BotAvatarBadge } from "@/v2/components/BotAvatarBadge";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import type { OverlaySymbolItem } from "@/v2/lib/overlay-palette";

type LayerTab = "market" | "bots" | "risk" | "advanced";

interface MarketCandidate {
  instId: string;
  base: string;
  last?: number;
  change24h?: number;
  vol24h?: number;
  tag: string;
}

const FALLBACK_POPULAR: MarketCandidate[] = [
  { instId: "BTC-USDT-SWAP", base: "BTC", tag: "永續" },
  { instId: "ETH-USDT-SWAP", base: "ETH", tag: "永續" },
  { instId: "SOL-USDT-SWAP", base: "SOL", tag: "永續" },
  { instId: "XRP-USDT-SWAP", base: "XRP", tag: "永續" },
  { instId: "DOGE-USDT-SWAP", base: "DOGE", tag: "永續" },
  { instId: "BNB-USDT-SWAP", base: "BNB", tag: "永續" },
  { instId: "ADA-USDT-SWAP", base: "ADA", tag: "永續" },
  { instId: "LINK-USDT-SWAP", base: "LINK", tag: "永續" },
  { instId: "AVAX-USDT-SWAP", base: "AVAX", tag: "永續" },
  { instId: "SUI-USDT-SWAP", base: "SUI", tag: "永續" },
  { instId: "PEPE-USDT-SWAP", base: "PEPE", tag: "永續" },
  { instId: "TRX-USDT-SWAP", base: "TRX", tag: "永續" },
  { instId: "HYPE-USDT-SWAP", base: "HYPE", tag: "永續" },
  { instId: "TAO-USDT-SWAP", base: "TAO", tag: "永續" },
  { instId: "AAVE-USDT-SWAP", base: "AAVE", tag: "永續" },
  { instId: "UNI-USDT-SWAP", base: "UNI", tag: "永續" },
  { instId: "ARB-USDT-SWAP", base: "ARB", tag: "永續" },
  { instId: "OP-USDT-SWAP", base: "OP", tag: "永續" },
  { instId: "NEAR-USDT-SWAP", base: "NEAR", tag: "永續" },
  { instId: "LTC-USDT-SWAP", base: "LTC", tag: "永續" },
];

export interface ChartLayerFlags {
  showRiskLines: boolean;
  showDrawdown: boolean;
  showHwm: boolean;
  showFills: boolean;
  showAlpha: boolean;
  logScale: boolean;
}

interface ChartLayersPopoverProps {
  overlays: OverlaySymbolItem[];
  onToggleOverlay: (instId: string, base: string) => void;
  instances: StrategyInstance[];
  strategyOverlays: string[];
  focusedStrategyId: string | null;
  onToggleStrategyOverlay: (sid: string) => void;
  onFocusStrategy: (sid: string | null) => void;
  flags: ChartLayerFlags;
  onUpdateFlags: (patch: Partial<ChartLayerFlags>) => void;
  onResetAll: () => void;
  activeCount: number;
  isPortfolio?: boolean;
  /** 由輕量觸發器首次點擊懶載入時自動展開浮層 */
  defaultOpen?: boolean;
}

/**
 * 需求 4（2A）：單一統一「圖層」命令式搜尋浮層（對標 TradingView + Linear）
 * - 合併全市場 547+ 幣種、Bot 策略曲線、風控與回撤（安全線 / 水下回撤 / HWM）、交易與進階（成交點 / Alpha / 對數軸）
 * - 支援頂部全域即時跨分類搜尋，任意輸入 OKX 幣種代號直查
 */
export function ChartLayersPopover({
  overlays,
  onToggleOverlay,
  instances,
  strategyOverlays,
  focusedStrategyId,
  onToggleStrategyOverlay,
  onFocusStrategy,
  flags,
  onUpdateFlags,
  onResetAll,
  activeCount,
  isPortfolio = true,
  defaultOpen = false,
}: ChartLayersPopoverProps) {
  const rosterBots = useV2BotRosterStore((s) => s.bots);
  const colorConvention = useV2ThemeStore((s) => s.config.colorConvention);
  const isTw = colorConvention === "tw";
  const upHex = isTw ? "#F05A67" : "#24C98B";
  const downHex = isTw ? "#24C98B" : "#F05A67";

  const [open, setOpen] = useState(defaultOpen);
  const { mounted, state: popState } = usePresence(open, 150);
  const [tab, setTab] = useState<LayerTab>("market");
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<MarketCandidate[]>(FALLBACK_POPULAR);
  const [totalSwaps, setTotalSwaps] = useState<number | null>(null);
  const [pos, setPos] = useState<{ top: number; left: number; width: number } | null>(null);

  const btnRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // 展開時抓取最新 OKX + Hyperliquid 幣種清單
  useEffect(() => {
    if (!open) return;
    let alive = true;
    void import("@/adapters/pro-analytics-adapter").then(({ fetchLiveOkxMarket, fetchLiveHyperliquid }) => {
      if (!alive) return;
      return Promise.allSettled([fetchLiveOkxMarket(false), fetchLiveHyperliquid(false)]).then(
      ([okxRes, hlRes]) => {
        if (!alive) return;
        const map = new Map<string, MarketCandidate>();
        if (okxRes.status === "fulfilled" && okxRes.value) {
          setTotalSwaps(okxRes.value.total_usdt_swaps ?? null);
          const rows: LiveOkxTickerRow[] = [
            ...(okxRes.value.core_rows ?? []),
            ...(okxRes.value.top_volume_rows ?? []),
          ];
          for (const r of rows) {
            if (!map.has(r.symbol)) {
              map.set(r.symbol, {
                instId: r.symbol,
                base: r.base,
                last: r.last,
                change24h: r.change_24h_pct,
                vol24h: r.vol_24h_usd,
                tag: "永續",
              });
            }
          }
        }
        if (hlRes.status === "fulfilled" && hlRes.value?.top_markets) {
          for (const m of hlRes.value.top_markets) {
            const base = m.coin.toUpperCase();
            const instId = `${base}-USDT-SWAP`;
            if (!map.has(instId)) {
              map.set(instId, {
                instId,
                base,
                last: m.mark_px,
                change24h: m.change_24h_pct,
                vol24h: m.vol_24h_usd,
                tag: "永續",
              });
            }
          }
        }
        for (const fb of FALLBACK_POPULAR) {
          if (!map.has(fb.instId)) map.set(fb.instId, fb);
        }
        setCandidates(Array.from(map.values()));
      }
      );
    });
    return () => {
      alive = false;
    };
  }, [open]);

  // Portal 定位（useLayoutEffect 同步計算避免首幀閃現於 (0,0)）
  const useSafeLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;
  useSafeLayoutEffect(() => {
    if (!open) {
      setPos(null);
      return;
    }
    const updatePos = () => {
      const el = btnRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const popW = Math.min(352, vw - 24);
      const left = Math.max(12, Math.min(vw - popW - 12, rect.right - popW));
      const estH = Math.min(popRef.current?.offsetHeight || 440, 440);
      let top = rect.bottom + 6;
      if (top + estH + 12 > vh && rect.top - estH - 6 >= 12) {
        top = rect.top - estH - 6;
      } else if (top + estH + 12 > vh) {
        top = Math.max(12, vh - estH - 12);
      }
      setPos({ top: Math.round(top), left: Math.round(left), width: popW });
    };
    updatePos();
    const raf = requestAnimationFrame(updatePos);
    window.addEventListener("resize", updatePos);
    window.addEventListener("scroll", updatePos, true);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", updatePos);
      window.removeEventListener("scroll", updatePos, true);
    };
  }, [open]);

  // 自動聚焦與外部點擊／Esc 關閉
  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => inputRef.current?.focus(), 20);
    const onDocDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        popRef.current &&
        !popRef.current.contains(target) &&
        btnRef.current &&
        !btnRef.current.contains(target)
      ) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDocDown);
    document.addEventListener("keydown", onKey);
    return () => {
      clearTimeout(t);
      document.removeEventListener("mousedown", onDocDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const botByStrategy = useMemo(() => {
    const m = new Map<string, (typeof rosterBots)[number]>();
    for (const b of rosterBots) {
      if (b.strategyId) m.set(b.strategyId, b);
    }
    return m;
  }, [rosterBots]);

  const selectedMap = useMemo(() => new Map(overlays.map((s) => [s.instId, s])), [overlays]);

  const rawQuery = query.trim();
  const lowerQ = rawQuery.toLowerCase();
  const normalizedCoinQ = rawQuery.toUpperCase().replace(/[^A-Z0-9-]/g, "");
  const queryBase = normalizedCoinQ.replace(/-USDT-SWAP$/, "").replace(/-USDT$/, "");

  const filteredCoins = useMemo(() => {
    if (!normalizedCoinQ) return candidates;
    return candidates.filter(
      (c) => c.base.includes(queryBase) || c.instId.includes(normalizedCoinQ)
    );
  }, [candidates, normalizedCoinQ, queryBase]);

  const customCoinOptions = useMemo(() => {
    if (!queryBase || queryBase.length < 2) return [];
    const swapId = `${queryBase}-USDT-SWAP`;
    const spotId = `${queryBase}-USDT`;
    const out: MarketCandidate[] = [];
    if (!filteredCoins.some((c) => c.instId === swapId)) {
      out.push({ instId: swapId, base: queryBase, tag: "OKX 永續" });
    }
    if (!filteredCoins.some((c) => c.instId === spotId)) {
      out.push({ instId: spotId, base: `${queryBase} 現貨`, tag: "OKX 現貨" });
    }
    return out;
  }, [queryBase, filteredCoins]);

  const botRows = useMemo(() => {
    return instances.map((inst) => {
      const bot = botByStrategy.get(inst.strategy_id);
      return {
        sid: inst.strategy_id,
        name: bot?.name ?? STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label,
        sub: STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.label,
        color: bot?.color ?? STRATEGY_COLOR[inst.strategy_id] ?? "#C8A96E",
        icon: bot?.icon ?? ("cpu" as const),
        state: inst.state,
      };
    });
  }, [instances, botByStrategy]);

  const filteredBots = useMemo(() => {
    if (!lowerQ) return botRows;
    return botRows.filter(
      (b) =>
        b.name.toLowerCase().includes(lowerQ) ||
        b.sub.toLowerCase().includes(lowerQ) ||
        b.sid.toLowerCase().includes(lowerQ)
    );
  }, [botRows, lowerQ]);

  const riskToggleRows = useMemo(
    () => [
      {
        key: "showRiskLines" as const,
        title: "風控安全線",
        desc: isPortfolio
          ? "日切基準線與停新增／全平日損門檻線"
          : "日切基準線與日損風控鎖存門檻線",
        keywords: "風控 安全 日切 災難 hard risk",
        icon: Shield,
        accent: "#E0A84B",
        checked: flags.showRiskLines,
      },
      {
        key: "showDrawdown" as const,
        title: "水下回撤副圖 (Underwater)",
        desc: "於主圖下方同步展開回撤面積與最大回撤 MaxDD 標註",
        keywords: "水下 回撤 副圖 drawdown maxdd underwater",
        icon: TrendingDown,
        accent: downHex,
        checked: flags.showDrawdown,
      },
      {
        key: "showHwm" as const,
        title: "歷史高點線 (High-Water Mark)",
        desc: "沿時間標示歷史峰值階梯線，直觀對照創新高距離",
        keywords: "高點 峰值 hwm high water mark",
        icon: TrendingUp,
        accent: "#C8A96E",
        checked: flags.showHwm,
      },
    ],
    [flags.showRiskLines, flags.showDrawdown, flags.showHwm, isPortfolio, downHex]
  );

  const advToggleRows = useMemo(
    () => [
      {
        key: "showFills" as const,
        title: "買賣成交打點 (Fill Markers)",
        desc: "在曲線精準標註真實買入 ▲ 與賣出 ▼ 執行位置",
        keywords: "成交 買賣 打點 標記 fills markers orders",
        icon: Activity,
        accent: upHex,
        checked: flags.showFills,
        disabled: false,
      },
      {
        key: "showAlpha" as const,
        title: "超額報酬線 (Alpha Spread)",
        desc:
          overlays.length > 0
            ? `繪製「帳戶報酬 − ${overlays[0].base} 報酬」之淨超額曲線`
            : "請先在「市場基準」疊加至少一個幣種",
        keywords: "超額 alpha spread 基準 報酬",
        icon: TrendingUp,
        accent: "#4CC3D1",
        checked: flags.showAlpha,
        disabled: overlays.length === 0,
      },
      {
        key: "logScale" as const,
        title: "對數座標 (Log Scale)",
        desc: "以等比對數縱軸檢視長期複利走勢（比較模式時自動切換）",
        keywords: "對數 座標 log scale 複利",
        icon: Layers,
        accent: "#B9C2CF",
        checked: flags.logScale,
        disabled: false,
      },
    ],
    [flags.showFills, flags.showAlpha, flags.logScale, overlays, upHex]
  );

  const matchingToggles = useMemo(() => {
    if (!lowerQ) return [];
    return [...riskToggleRows, ...advToggleRows].filter(
      (r) =>
        r.title.toLowerCase().includes(lowerQ) ||
        r.desc.toLowerCase().includes(lowerQ) ||
        r.keywords.includes(lowerQ)
    );
  }, [lowerQ, riskToggleRows, advToggleRows]);

  const riskActiveCount = useMemo(
    () => riskToggleRows.filter((r) => r.checked).length,
    [riskToggleRows]
  );

  const advActiveCount = useMemo(
    () => advToggleRows.filter((r) => r.checked && !r.disabled).length,
    [advToggleRows]
  );

  const renderToggleItem = (item: {
    key: keyof ChartLayerFlags;
    title: string;
    desc: string;
    icon: LucideIcon;
    accent: string;
    checked: boolean;
    disabled?: boolean;
  }) => {
    const Icon = item.icon;
    const isOn = item.checked && !item.disabled;
    return (
      <V2Tooltip key={item.key} label={item.title} desc={item.desc} side="left">
        <button
          type="button"
          disabled={item.disabled}
          onClick={() => onUpdateFlags({ [item.key]: !item.checked })}
          className="group flex w-full items-center justify-between gap-2.5 px-3 py-2 text-left transition-colors hover:bg-white/[0.04] disabled:opacity-45 cursor-pointer disabled:cursor-not-allowed"
          style={{ background: isOn ? `${item.accent}10` : undefined }}
        >
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            <span
              className="inline-grid size-6 shrink-0 place-items-center rounded-md transition-colors"
              style={{
                background: isOn ? `${item.accent}24` : `${item.accent}14`,
                border: `1px solid ${isOn ? `${item.accent}68` : `${item.accent}38`}`,
                color: item.accent,
              }}
            >
              <Icon className="size-3.5" strokeWidth={1.9} />
            </span>
            <span className="text-t2 font-medium text-foreground truncate">{item.title}</span>
          </div>
          <span
            role="switch"
            aria-checked={item.checked}
            className="v2-switch-sm pointer-events-none"
          >
            <span className="v2-switch-sm-knob" />
          </span>
        </button>
      </V2Tooltip>
    );
  };

  return (
    <div className="inline-flex items-center" data-no-drag>
      <V2Tooltip
        label={activeCount > 0 ? `圖層設定（已啟用 ${activeCount}）` : "圖層設定"}
        desc="疊加市場幣種、Bot 曲線、風控線與回撤副圖"
        side="bottom"
      >
        <button
          ref={btnRef}
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          aria-haspopup="dialog"
          aria-label="開啟圖表圖層與疊加選單"
          className="grid size-[26px] shrink-0 place-items-center rounded-[9px] transition-colors hover:bg-white/[0.06] hover:text-foreground focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] cursor-pointer"
          style={{
            border: open
              ? "1px solid var(--v2-accent-ring)"
              : activeCount > 0
              ? "1px solid rgba(255, 255, 255, 0.09)"
              : "1px solid rgba(255, 255, 255, 0.055)",
            background: open
              ? "var(--v2-accent-soft)"
              : activeCount > 0
              ? "rgba(255, 255, 255, 0.035)"
              : "rgba(255, 255, 255, 0.028)",
            color: open || activeCount > 0 ? "var(--v2-accent)" : "var(--v2-muted)",
          }}
        >
          <Layers className="size-3.5" />
        </button>
      </V2Tooltip>

      {mounted &&
        createPortal(
          <div
            ref={popRef}
            data-no-drag
            data-state={popState}
            role="dialog"
            aria-label="圖表圖層設定"
            className="v2-popover-surface fixed z-[92] flex flex-col overflow-hidden rounded-xl"
            style={{
              top: pos ? `${pos.top}px` : "-9999px",
              left: pos ? `${pos.left}px` : "-9999px",
              width: `${pos?.width ?? 344}px`,
              visibility: pos ? "visible" : "hidden",
              maxHeight: "440px",
              background: "var(--v2-popover)",
              backdropFilter: "blur(24px)",
              WebkitBackdropFilter: "blur(24px)",
              border: "1px solid var(--v2-border-strong)",
              boxShadow: "0 20px 56px rgba(0, 0, 0, 0.88)",
            }}
          >
            {/* 頂部全域跨分類搜尋列 */}
            <div
              className="flex shrink-0 items-center gap-2 px-3 py-2.5 transition-colors focus-within:bg-white/[0.025]"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
            >
              <Search className="size-3.5 shrink-0 text-muted-foreground" />
              <input
                ref={inputRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && queryBase.length >= 2) {
                    const exact = filteredCoins.find((c) => c.base === queryBase);
                    const first = exact ?? filteredCoins[0] ?? customCoinOptions[0];
                    if (first) {
                      onToggleOverlay(first.instId, first.base);
                      setQuery("");
                    }
                  }
                }}
                placeholder="搜尋任意幣種、Bot 曲線、回撤或分析層…"
                className="flex-1 min-w-0 bg-transparent text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none focus-visible:outline-none"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => setQuery("")}
                  aria-label="清除搜尋字"
                  className="text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <X className="size-3.5" />
                </button>
              )}
            </div>

            {/* 未輸入搜尋字時顯示 4 個 MECE 分類頁籤 */}
            {!rawQuery && (
              <div
                className="grid shrink-0 grid-cols-4 px-2 pt-1"
                style={{ borderBottom: "1px solid var(--v2-border)" }}
                role="tablist"
              >
                {(
                  [
                    { id: "market", label: "市場基準" },
                    { id: "bots", label: "Bot 曲線" },
                    { id: "risk", label: "風控回撤" },
                    { id: "advanced", label: "交易進階" },
                  ] as const
                ).map((t) => {
                  const on = tab === t.id;
                  return (
                    <button
                      key={t.id}
                      type="button"
                      role="tab"
                      aria-selected={on}
                      onClick={() => setTab(t.id)}
                      className="relative py-2 text-center text-t1 font-medium transition-colors cursor-pointer"
                      style={{ color: on ? "var(--v2-fg)" : "var(--v2-muted)" }}
                    >
                      {t.label}
                      {on && (
                        <span
                          className="absolute right-2 bottom-0 left-2 h-[1.5px] rounded-full"
                          style={{ background: "var(--v2-accent)" }}
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            )}

            {/* 主捲動列表 */}
            <div className="v2-scroll flex-1 min-h-0 overflow-y-auto">
              {/* 搜尋模式：跨分類合併結果 */}
              {rawQuery ? (
                <>
                  {matchingToggles.length > 0 && (
                    <div className="py-1">
                      <div className="px-3 py-1 text-t1 text-muted-foreground">分析與風控圖層</div>
                      {matchingToggles.map((item) => renderToggleItem(item))}
                    </div>
                  )}

                  {filteredBots.length > 0 && (
                    <div
                      className="py-1"
                      style={
                        matchingToggles.length > 0
                          ? { borderTop: "1px solid var(--v2-border)" }
                          : undefined
                      }
                    >
                      <div className="px-3 py-1 text-t1 text-muted-foreground">Bot 交易員曲線</div>
                      {filteredBots.map((b) => {
                        const overlaid = strategyOverlays.includes(b.sid);
                        const focused = focusedStrategyId === b.sid;
                        return (
                          <div
                            key={b.sid}
                            className="flex items-center justify-between gap-2 px-3 py-1.5 hover:bg-white/[0.04]"
                          >
                            <button
                              type="button"
                              onClick={() => onToggleStrategyOverlay(b.sid)}
                              className="flex flex-1 min-w-0 items-center gap-2 text-left cursor-pointer"
                            >
                              <BotAvatarBadge icon={b.icon} color={b.color} size="sm" statusDot={b.state} />
                              <div className="min-w-0">
                                <div className="text-t2 font-medium text-foreground truncate">{b.name}</div>
                                <div className="text-t1 text-muted-foreground truncate">{b.sub}</div>
                              </div>
                            </button>
                            <V2Tooltip label={focused ? "取消聚焦" : "單獨聚焦"} side="left">
                              <button
                                type="button"
                                onClick={() => onFocusStrategy(focused ? null : b.sid)}
                                aria-label={focused ? "取消聚焦" : "單獨聚焦"}
                                className="grid size-6 place-items-center rounded cursor-pointer"
                                style={{
                                  border: focused ? `1px solid ${b.color}` : "1px solid var(--v2-border)",
                                  color: focused ? b.color : "var(--v2-muted)",
                                }}
                              >
                                <Crosshair className="size-3" />
                              </button>
                            </V2Tooltip>
                            <span
                              className="grid size-4 place-items-center rounded"
                              style={{
                                border: overlaid ? `1px solid ${b.color}` : "1px solid var(--v2-border-strong)",
                                background: overlaid ? b.color : "transparent",
                                color: "#090A0D",
                              }}
                            >
                              {overlaid && <Check className="size-3" strokeWidth={2.8} />}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  <div
                    className="py-1"
                    style={
                      matchingToggles.length > 0 || filteredBots.length > 0
                        ? { borderTop: "1px solid var(--v2-border)" }
                        : undefined
                    }
                  >
                    <div className="px-3 py-1 text-t1 text-muted-foreground">
                      市場基準（{totalSwaps ? `支援全 OKX ${totalSwaps}+ 幣種` : "OKX 即時 K 線"}）
                    </div>
                    {filteredCoins.slice(0, 12).map((c) => {
                      const picked = selectedMap.get(c.instId);
                      return (
                        <button
                          key={c.instId}
                          type="button"
                          onClick={() => {
                            onToggleOverlay(c.instId, c.base);
                            setQuery("");
                          }}
                          className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left hover:bg-white/[0.04] cursor-pointer"
                          style={{ background: picked ? `${picked.color}12` : undefined }}
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className="grid size-4 shrink-0 place-items-center rounded"
                              style={{
                                border: picked
                                  ? `1px solid ${picked.color}`
                                  : "1px solid var(--v2-border-strong)",
                                background: picked ? picked.color : "transparent",
                                color: "#090A0D",
                              }}
                            >
                              {picked && <Check className="size-3" strokeWidth={2.8} />}
                            </span>
                            <span className="text-t2 font-semibold text-foreground">{c.base}</span>
                            <span className="v2-num text-t1 text-muted-foreground">{c.tag}</span>
                          </div>
                          {c.change24h !== undefined && (
                            <span
                              className="v2-num text-t1"
                              style={{ color: c.change24h >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                            >
                              {c.change24h >= 0 ? "+" : ""}
                              {c.change24h.toFixed(2)}%
                            </span>
                          )}
                        </button>
                      );
                    })}
                    {customCoinOptions.map((c) => {
                      const picked = selectedMap.get(c.instId);
                      return (
                        <button
                          key={c.instId}
                          type="button"
                          onClick={() => {
                            onToggleOverlay(c.instId, c.base);
                            setQuery("");
                          }}
                          className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left hover:bg-white/[0.05] cursor-pointer"
                        >
                          <div className="min-w-0">
                            <div className="text-t2 font-semibold text-foreground truncate">{c.instId}</div>
                            <div className="text-t1 text-muted-foreground">向 OKX 即時抓取高解析度走勢</div>
                          </div>
                          <span
                            className="rounded px-1.5 py-0.5 text-t1 shrink-0"
                            style={{ background: "var(--v2-accent-soft)", color: "var(--v2-accent)" }}
                          >
                            {picked ? "已疊加" : c.tag}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </>
              ) : (
                <>
                  {/* 分頁 1：市場基準 */}
                  {tab === "market" && (
                    <div className="py-1">
                      <div className="flex items-center justify-between px-3 py-1 text-t1 text-muted-foreground">
                        <span>
                          {totalSwaps ? `OKX 全市場 ${totalSwaps}+ 幣種皆可直搜` : "OKX 即時基準走勢"}
                        </span>
                        <span className="v2-num">已選 {overlays.length}</span>
                      </div>
                      {candidates.map((c) => {
                        const picked = selectedMap.get(c.instId);
                        return (
                          <button
                            key={c.instId}
                            type="button"
                            onClick={() => onToggleOverlay(c.instId, c.base)}
                            className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left hover:bg-white/[0.05] transition-colors cursor-pointer"
                            style={{ background: picked ? `${picked.color}12` : undefined }}
                          >
                            <div className="flex items-center gap-2 min-w-0">
                              <span
                                className="grid size-4 shrink-0 place-items-center rounded"
                                style={{
                                  border: picked
                                    ? `1px solid ${picked.color}`
                                    : "1px solid var(--v2-border-strong)",
                                  background: picked ? picked.color : "transparent",
                                  color: "#090A0D",
                                }}
                              >
                                {picked && <Check className="size-3" strokeWidth={2.8} />}
                              </span>
                              <span className="text-t2 font-semibold text-foreground">{c.base}</span>
                              <span className="v2-num text-t1 text-muted-foreground">{c.tag}</span>
                            </div>

                            <div className="flex items-center gap-2.5 shrink-0 v2-num">
                              {c.last !== undefined && (
                                <span className="text-t1 text-foreground/85">
                                  $
                                  {c.last.toLocaleString("en-US", {
                                    maximumFractionDigits: c.last < 10 ? 4 : 2,
                                  })}
                                </span>
                              )}
                              {c.change24h !== undefined && (
                                <span
                                  className="w-13 text-right text-t1 font-medium"
                                  style={{
                                    color: c.change24h >= 0 ? "var(--v2-up)" : "var(--v2-down)",
                                  }}
                                >
                                  {c.change24h >= 0 ? "+" : ""}
                                  {c.change24h.toFixed(2)}%
                                </span>
                              )}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}

                  {/* 分頁 2：Bot 交易員曲線 */}
                  {tab === "bots" && (
                    <div className="py-1">
                      <div className="px-3 py-1 text-t1 text-muted-foreground">
                        單擊勾選疊加至主圖，或點準星單獨聚焦該 Bot
                      </div>
                      {botRows.length === 0 ? (
                        <div className="px-3 py-6 text-center text-t2 text-muted-foreground">
                          目前模式無可疊加的多策略實例
                        </div>
                      ) : (
                        botRows.map((b) => {
                          const overlaid = strategyOverlays.includes(b.sid);
                          const focused = focusedStrategyId === b.sid;
                          return (
                            <div
                              key={b.sid}
                              className="flex items-center justify-between gap-2 px-3 py-2 hover:bg-white/[0.04]"
                              style={{
                                background: focused
                                  ? `${b.color}1C`
                                  : overlaid
                                  ? `${b.color}10`
                                  : undefined,
                              }}
                            >
                              <button
                                type="button"
                                onClick={() => onToggleStrategyOverlay(b.sid)}
                                className="flex flex-1 min-w-0 items-center gap-2.5 text-left cursor-pointer"
                              >
                                <span
                                  className="grid size-4 shrink-0 place-items-center rounded"
                                  style={{
                                    border: overlaid
                                      ? `1px solid ${b.color}`
                                      : "1px solid var(--v2-border-strong)",
                                    background: overlaid ? b.color : "transparent",
                                    color: "#090A0D",
                                  }}
                                >
                                  {overlaid && <Check className="size-3" strokeWidth={2.8} />}
                                </span>
                                <BotAvatarBadge
                                  icon={b.icon}
                                  color={b.color}
                                  size="sm"
                                  statusDot={b.state}
                                />
                                <div className="min-w-0">
                                  <div className="text-t2 font-medium text-foreground truncate">
                                    {b.name}
                                  </div>
                                  <div className="text-t1 text-muted-foreground truncate">
                                    {b.sub}
                                  </div>
                                </div>
                              </button>

                              <V2Tooltip label={focused ? "取消單獨聚焦" : `單獨聚焦 ${b.name}`} side="left">
                                <button
                                  type="button"
                                  onClick={() => onFocusStrategy(focused ? null : b.sid)}
                                  aria-label={`聚焦 ${b.name}`}
                                  className="grid size-7 place-items-center rounded-md transition-colors cursor-pointer"
                                  style={{
                                    border: focused
                                      ? `1px solid ${b.color}`
                                      : "1px solid var(--v2-border)",
                                    background: focused ? `${b.color}20` : "transparent",
                                    color: focused ? b.color : "var(--v2-muted)",
                                  }}
                                >
                                  <Crosshair className="size-3.5" />
                                </button>
                              </V2Tooltip>
                            </div>
                          );
                        })
                      )}
                    </div>
                  )}

                  {/* 分頁 3：風控與回撤 */}
                  {tab === "risk" && (
                    <div className="py-1">
                      <div className="flex items-center justify-between px-3 py-1 text-t1 text-muted-foreground">
                        <span>疊加風控基準線與水下回撤參考層</span>
                        <span className="v2-num">
                          已開 {riskActiveCount}/{riskToggleRows.length}
                        </span>
                      </div>
                      {riskToggleRows.map((item) => renderToggleItem(item))}
                    </div>
                  )}

                  {/* 分頁 4：交易與進階 */}
                  {tab === "advanced" && (
                    <div className="py-1">
                      <div className="flex items-center justify-between px-3 py-1 text-t1 text-muted-foreground">
                        <span>成交位置標記、超額報酬與座標尺度</span>
                        <span className="v2-num">
                          已開 {advActiveCount}/{advToggleRows.length}
                        </span>
                      </div>
                      {advToggleRows.map((item) => renderToggleItem(item))}
                    </div>
                  )}
                </>
              )}
            </div>

            {/* 底部狀態與重設列 */}
            <div
              className="flex shrink-0 items-center justify-between px-3 py-2 text-t1"
              style={{
                borderTop: "1px solid var(--v2-border)",
                background: "var(--v2-sidebar)",
              }}
            >
              <span className="text-muted-foreground v2-num">已啟用 {activeCount} 個圖層</span>
              <button
                type="button"
                onClick={onResetAll}
                className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground cursor-pointer"
              >
                <RotateCcw className="size-3" />
                <span>恢復預設圖層</span>
              </button>
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}
