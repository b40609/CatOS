import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, Plus, Search, X } from "lucide-react";
import type { LiveOkxTickerRow } from "@/adapters/pro-analytics-adapter";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { TabCount } from "@/v2/components/TabCount";
import {
  COMPARE_PALETTE,
  pickColorForOverlay,
  type OverlaySymbolItem,
} from "@/v2/lib/overlay-palette";

export { COMPARE_PALETTE, pickColorForOverlay, type OverlaySymbolItem };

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

interface CompareSymbolPickerProps {
  selected: OverlaySymbolItem[];
  loadingIds: Set<string>;
  errorByInst: Record<string, string>;
  onToggle: (instId: string, base: string) => void;
  onClearAll: () => void;
}

/**
 * TradingView 風格全幣種可搜尋疊加選單
 * - 支援即時搜尋 OKX 熱門與 Hyperliquid 常見幣種
 * - 任意輸入任何 OKX 幣種代號（全部 500+ 幣種皆可直輸疊加永續或現貨）
 * - 使用 Portal 浮層，不被卡片容器 overflow 裁切
 */
export function CompareSymbolPicker({
  selected,
  loadingIds,
  errorByInst,
  onToggle,
  onClearAll,
}: CompareSymbolPickerProps) {
  const [open, setOpen] = useState(false);
  const { mounted, state: popState } = usePresence(open, 150);
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<MarketCandidate[]>(FALLBACK_POPULAR);
  const [totalSwaps, setTotalSwaps] = useState<number | null>(null);
  const [pos, setPos] = useState<{ top: number; left: number; width: number } | null>(null);

  const btnRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // 載入即時幣種目錄（OKX 公開永續 + Hyperliquid 熱門清單合併去重）
  useEffect(() => {
    if (!open) return;
    let alive = true;
    void import("@/adapters/pro-analytics-adapter").then(({ fetchLiveOkxMarket, fetchLiveHyperliquid }) => {
      if (!alive) return;
      return Promise.allSettled([fetchLiveOkxMarket(false), fetchLiveHyperliquid(false)]).then(([okxRes, hlRes]) => {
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
      });
    });
    return () => {
      alive = false;
    };
  }, [open]);

  // 定位浮層（useLayoutEffect 同步計算避免首幀閃現於 (0,0)）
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
      const popW = Math.min(310, vw - 24);
      const left = Math.max(12, Math.min(vw - popW - 12, rect.right - popW));
      const estH = Math.min(popRef.current?.offsetHeight || 360, 360);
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

  const normalizedQuery = query.trim().toUpperCase().replace(/[^A-Z0-9-]/g, "");
  const queryBase = normalizedQuery.replace(/-USDT-SWAP$/, "").replace(/-USDT$/, "");

  const filtered = useMemo(() => {
    if (!normalizedQuery) return candidates;
    return candidates.filter(
      (c) => c.base.includes(queryBase) || c.instId.includes(normalizedQuery)
    );
  }, [candidates, normalizedQuery, queryBase]);

  // 任意輸入 OKX 幣種直查項目（支援全市場 500+ 幣種，不限熱門名單）
  const customOptions = useMemo(() => {
    if (!queryBase || queryBase.length < 2) return [];
    const swapId = `${queryBase}-USDT-SWAP`;
    const spotId = `${queryBase}-USDT`;
    const out: MarketCandidate[] = [];
    if (!filtered.some((c) => c.instId === swapId)) {
      out.push({ instId: swapId, base: queryBase, tag: "OKX 永續" });
    }
    if (!filtered.some((c) => c.instId === spotId)) {
      out.push({ instId: spotId, base: `${queryBase} 現貨`, tag: "OKX 現貨" });
    }
    return out;
  }, [queryBase, filtered]);

  const selectedMap = useMemo(() => new Map(selected.map((s) => [s.instId, s])), [selected]);

  return (
    <div className="inline-flex items-center gap-1.5" data-no-drag>
      {/* 已選疊加幣種精簡標籤 */}
      {selected.map((item) => {
        const isLoading = loadingIds.has(item.instId);
        const err = errorByInst[item.instId];
        return (
          <V2Tooltip key={item.instId} label={err ? `${item.instId} 載入失敗：${err}` : item.instId} side="top">
            <span
              className="v2-num inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-t1"
              style={{
                border: `1px solid ${err ? "var(--v2-down)" : `${item.color}88`}`,
                background: err ? "var(--v2-down-soft)" : `${item.color}18`,
                color: err ? "var(--v2-down)" : item.color,
              }}
            >
              <span
                className={`size-1.5 rounded-full ${isLoading ? "animate-pulse" : ""}`}
                style={{ background: err ? "var(--v2-down)" : item.color }}
              />
              <span>{item.base}</span>
              <button
                type="button"
                onClick={() => onToggle(item.instId, item.base)}
                aria-label={`移除疊加 ${item.base}`}
                className="hover:opacity-75 cursor-pointer"
              >
                <X className="size-2.5" />
              </button>
            </span>
          </V2Tooltip>
        );
      })}

      {/* 觸發可搜尋全幣種選單的唯一極簡按鈕 */}
      <button
        ref={btnRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="listbox"
        className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-t1 font-medium transition-colors cursor-pointer"
        style={{
          border: open || selected.length > 0 ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
          background: open ? "var(--v2-accent-soft)" : "transparent",
          color: open || selected.length > 0 ? "var(--v2-accent)" : "var(--v2-muted)",
        }}
      >
        <Plus className="size-3" />
        <span>疊加幣種</span>
      </button>

      {/* Portal 浮層選單 */}
      {mounted &&
        createPortal(
          <div
            ref={popRef}
            data-no-drag
            data-state={popState}
            className="v2-popover-surface fixed z-[90] flex flex-col overflow-hidden rounded-lg"
            style={{
              top: pos ? `${pos.top}px` : "-9999px",
              left: pos ? `${pos.left}px` : "-9999px",
              width: `${pos?.width ?? 300}px`,
              visibility: pos ? "visible" : "hidden",
              maxHeight: "360px",
              background: "color-mix(in srgb, var(--v2-popover) 96%, transparent)",
              backdropFilter: "blur(20px)",
              WebkitBackdropFilter: "blur(20px)",
              border: "1px solid var(--v2-border-strong)",
              boxShadow: "0 16px 48px rgba(0, 0, 0, 0.78)",
            }}
          >
            {/* 搜尋輸入欄 */}
            <div
              className="flex items-center gap-2 px-3 py-2.5 shrink-0"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
            >
              <Search className="size-3.5 shrink-0 text-muted-foreground" />
              <input
                ref={inputRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    const exact = filtered.find((c) => c.base === queryBase);
                    const first = exact ?? filtered[0] ?? customOptions[0];
                    if (first) {
                      onToggle(first.instId, first.base);
                      setQuery("");
                    }
                  }
                }}
                placeholder="搜尋任意 OKX 幣種（如 BTC、PEPE、SUI…）"
                className="flex-1 min-w-0 bg-transparent text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => setQuery("")}
                  aria-label="清除搜尋"
                  className="text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <X className="size-3.5" />
                </button>
              )}
            </div>

            {/* 頂部資訊與清除 */}
            <div
              className="flex items-center justify-between px-3 py-1.5 text-t1 text-muted-foreground shrink-0"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
            >
              <span>
                {totalSwaps ? `支援全 OKX ${totalSwaps}+ 幣種直搜` : "支援輸入任意幣種代號"}
              </span>
              {selected.length > 0 && (
                <button
                  type="button"
                  onClick={onClearAll}
                  className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer"
                  style={{ color: "var(--v2-accent)" }}
                >
                  <span>清除已選</span>
                  <TabCount value={selected.length} active />
                </button>
              )}
            </div>

            {/* 幣種清單：先顯示即時匹配之熱門永續，再顯示任意直查（永續／現貨） */}
            <div className="v2-scroll flex-1 min-h-0 overflow-y-auto py-1">
              {/* 熱門與即時匹配幣種 */}
              {filtered.map((c) => {
                const picked = selectedMap.get(c.instId);
                return (
                  <button
                    key={c.instId}
                    type="button"
                    onClick={() => {
                      onToggle(c.instId, c.base);
                      setQuery("");
                    }}
                    className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left hover:bg-white/[0.05] transition-colors cursor-pointer"
                    style={{ background: picked ? `${picked.color}12` : undefined }}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className="grid size-4 shrink-0 place-items-center rounded"
                        style={{
                          border: picked ? `1px solid ${picked.color}` : "1px solid var(--v2-border-strong)",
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
                          ${c.last.toLocaleString("en-US", { maximumFractionDigits: c.last < 10 ? 4 : 2 })}
                        </span>
                      )}
                      {c.change24h !== undefined && (
                        <span
                          className="w-13 text-right text-t1 font-medium"
                          style={{ color: c.change24h >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                        >
                          {c.change24h >= 0 ? "+" : ""}
                          {c.change24h.toFixed(2)}%
                        </span>
                      )}
                    </div>
                  </button>
                );
              })}

              {/* 任意自輸代號直查列（全市場 500+ 幣種，不限熱門名單） */}
              {customOptions.map((c) => {
                const picked = selectedMap.get(c.instId);
                return (
                  <button
                    key={c.instId}
                    type="button"
                    onClick={() => {
                      onToggle(c.instId, c.base);
                      setQuery("");
                    }}
                    className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left hover:bg-white/[0.05] transition-colors cursor-pointer"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className="size-2 rounded-full shrink-0"
                        style={{ background: picked ? picked.color : "var(--v2-accent)" }}
                      />
                      <div className="min-w-0">
                        <div className="text-t2 font-semibold text-foreground truncate">{c.instId}</div>
                        <div className="text-t1 text-muted-foreground">向 OKX 即時抓取高解析度走勢</div>
                      </div>
                    </div>
                    <span
                      className="rounded px-1.5 py-0.5 text-t1 shrink-0"
                      style={{ background: "var(--v2-accent-soft)", color: "var(--v2-accent)" }}
                    >
                      {picked ? "已選" : c.tag}
                    </span>
                  </button>
                );
              })}

              {filtered.length === 0 && customOptions.length === 0 && (
                <div className="px-3 py-6 text-center text-t2 text-muted-foreground">
                  輸入至少 2 碼幣種代號（例如 SUI、WIF、TON）即可疊加
                </div>
              )}
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}
