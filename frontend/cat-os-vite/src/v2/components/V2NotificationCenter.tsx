import { useEffect, useState, useCallback, useRef } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import {
  Activity,
  Bell,
  ExternalLink,
  Newspaper,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Wallet,
  X,
} from "lucide-react";
import { useRouter } from "@/lib/router";
import { useCatStore } from "@/state/catStore";
import { useIsMobile } from "@/hooks/use-mobile";
import {
  fetchLiveHyperliquid,
  fetchLiveMacro,
  fetchLiveOkxMarket,
  type LiveCrossExchangeArbRow,
  type LiveMacroResponse,
  type LiveOkxTickerRow,
} from "@/adapters/pro-analytics-adapter";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2IconButton, V2Tooltip } from "./V2Tooltip";

type NotifTab = "intel" | "news" | "wallets" | "alerts";

interface WatchedWallet {
  id: string;
  label: string;
  address: string;
  chain: "ETH" | "SOL" | "BTC" | "HL";
  addedAt: string;
}

const STORAGE_WALLETS_KEY = "catos_v2_watched_wallets_v1";

function loadWallets(): WatchedWallet[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(STORAGE_WALLETS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

/**
 * V2 情報與通知中心
 * - 桌機：右上錨定無暗幕 Popover（點外部空白 / Esc / 再點鈴鐺立即平滑收合）
 * - 手機：底部圓角工作表 Bottom Sheet
 */
export function V2NotificationCenter() {
  const open = useV2WorkspaceStore((s) => s.notificationsOpen);
  const setOpen = useV2WorkspaceStore((s) => s.setNotificationsOpen);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";
  const isMobile = useIsMobile();
  const { navigate } = useRouter();

  const killSwitch = useCatStore((s) => s.killSwitch);
  const connection = useCatStore((s) => s.connection);

  const [tab, setTab] = useState<NotifTab>("intel");
  const [loading, setLoading] = useState(false);
  const [tickers, setTickers] = useState<LiveOkxTickerRow[]>([]);
  const [arbs, setArbs] = useState<LiveCrossExchangeArbRow[]>([]);
  const [macro, setMacro] = useState<LiveMacroResponse | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  const [wallets, setWallets] = useState<WatchedWallet[]>(loadWallets);
  const [newLabel, setNewLabel] = useState("");
  const [newAddr, setNewAddr] = useState("");
  const [newChain, setNewChain] = useState<WatchedWallet["chain"]>("HL");

  const panelRef = useRef<HTMLDivElement>(null);
  const { mounted, state } = usePresence(open, 170);

  const loadIntel = useCallback(async (force = false) => {
    setLoading(true);
    try {
      const [okxRes, hlRes, macroRes] = await Promise.allSettled([
        fetchLiveOkxMarket(force),
        fetchLiveHyperliquid(force),
        fetchLiveMacro(force),
      ]);
      if (okxRes.status === "fulfilled" && okxRes.value) {
        const merged = [...(okxRes.value.core_rows ?? []), ...(okxRes.value.top_volume_rows ?? [])];
        const dedup = Array.from(new Map(merged.map((r) => [r.symbol, r])).values());
        setTickers(dedup);
      }
      if (hlRes.status === "fulfilled" && hlRes.value?.cross_exchange_arb) {
        setArbs(hlRes.value.cross_exchange_arb);
      }
      if (macroRes.status === "fulfilled" && macroRes.value) {
        setMacro(macroRes.value);
      }
      setLastUpdated(
        new Date().toLocaleTimeString("zh-TW", { hour12: false, hour: "2-digit", minute: "2-digit" })
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open && !lastUpdated) {
      void loadIntel(false);
    }
  }, [open, lastUpdated, loadIntel]);

  // 桌機無暗幕點空白秒關（排除觸發鈴鐺與 Toast）
  useEffect(() => {
    if (!open || isMobile) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (target instanceof Element) {
        if (target.closest("[data-notifications-trigger]")) return;
        if (target.closest("[data-sonner-toaster]")) return;
      }
      if (panelRef.current && !panelRef.current.contains(target)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open, isMobile, setOpen]);

  if (!mounted || typeof document === "undefined") return null;

  const marketAlerts = tickers
    .filter((t) => Math.abs(t.change_24h_pct) >= 3 || (t.funding_apr_pct !== null && Math.abs(t.funding_apr_pct) >= 18))
    .sort((a, b) => Math.abs(b.change_24h_pct) - Math.abs(a.change_24h_pct))
    .slice(0, 8);

  const topArbs = [...arbs]
    .sort((a, b) => Math.abs(b.spread_apr_pct) - Math.abs(a.spread_apr_pct))
    .slice(0, 4);

  const hasCriticalAlert =
    Boolean(killSwitch?.engaged) || connection.status === "error" || connection.status === "unavailable";

  const persistWallets = (list: WatchedWallet[]) => {
    setWallets(list);
    try {
      localStorage.setItem(STORAGE_WALLETS_KEY, JSON.stringify(list));
    } catch {}
  };

  const addWallet = () => {
    const addr = newAddr.trim();
    if (!addr) return;
    const item: WatchedWallet = {
      id: `w-${Date.now()}`,
      label: newLabel.trim() || `${newChain} 監控地址`,
      address: addr,
      chain: newChain,
      addedAt: new Date().toISOString().slice(0, 10),
    };
    persistWallets([item, ...wallets]);
    setNewLabel("");
    setNewAddr("");
    toast.success(`已加入監控「${item.label}」`);
  };

  const removeWallet = (target: WatchedWallet) => {
    const prev = [...wallets];
    persistWallets(wallets.filter((w) => w.id !== target.id));
    toast(`已移除「${target.label}」`, {
      action: {
        label: "復原",
        onClick: () => persistWallets(prev),
      },
    });
  };

  const go = (to: string) => {
    setOpen(false);
    navigate(to);
  };

  const content = (
    <div
      ref={panelRef}
      role="dialog"
      aria-label={isZh ? "情報與通知" : "Intelligence & Alerts"}
      data-state={state}
      data-testid="v2-notification-panel"
      className={
        isMobile
          ? "v2-sheet-surface relative z-10 flex w-full max-h-[82dvh] flex-col overflow-hidden rounded-t-2xl"
          : "v2-popover-surface fixed right-4 top-[58px] z-[92] flex w-[396px] max-w-[calc(100vw-24px)] h-[min(76dvh,600px)] flex-col overflow-hidden rounded-xl"
      }
      style={{
        background: "color-mix(in srgb, var(--v2-popover) 96%, transparent)",
        backdropFilter: "blur(24px)",
        WebkitBackdropFilter: "blur(24px)",
        border: isMobile ? undefined : "1px solid var(--v2-border-strong)",
        borderTop: isMobile ? "1px solid var(--v2-border-strong)" : undefined,
        boxShadow: "0 20px 56px rgba(0, 0, 0, 0.80)",
        paddingBottom: isMobile ? "var(--safe-bottom)" : undefined,
      }}
    >
      {isMobile && <div className="mx-auto mt-2 mb-0.5 h-1 w-9 rounded-full bg-white/20" aria-hidden="true" />}

      {/* 精簡頂部標題列 */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-4 py-2.5"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <Bell className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
          <h2 className="text-t3 font-semibold text-foreground truncate">
            {isZh ? "情報與通知" : "Intelligence & Alerts"}
          </h2>
          {lastUpdated && (
            <span className="v2-num text-t1 text-muted-foreground/80 shrink-0">
              {lastUpdated}
            </span>
          )}
        </div>

        <div className="flex items-center gap-0.5 shrink-0">
          <V2IconButton
            size="sm"
            tooltip={isZh ? "重新整理即時情報" : "Refresh"}
            onClick={() => void loadIntel(true)}
            className="v2-icon-hover"
          >
            <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
          </V2IconButton>
          <V2IconButton
            size="sm"
            tooltip={isZh ? "關閉" : "Close"}
            shortcut="Esc"
            onClick={() => setOpen(false)}
            className="v2-icon-hover"
          >
            <X className="size-4" />
          </V2IconButton>
        </div>
      </div>

      {/* 4 類分頁 */}
      <div
        className="grid shrink-0 grid-cols-4 px-2 pt-1"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
        role="tablist"
      >
        {(
          [
            { id: "intel", label: isZh ? "市場異動" : "Market", icon: Activity, badge: marketAlerts.length },
            { id: "news", label: isZh ? "新聞總經" : "Macro", icon: Newspaper, badge: 0 },
            { id: "wallets", label: isZh ? "監控錢包" : "Wallets", icon: Wallet, badge: wallets.length },
            { id: "alerts", label: isZh ? "系統告警" : "Alerts", icon: ShieldAlert, badge: hasCriticalAlert ? 1 : 0 },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setTab(item.id)}
              className="relative flex items-center justify-center gap-1 py-2 text-t1 font-medium transition-colors cursor-pointer"
              style={{ color: active ? "var(--v2-fg)" : "var(--v2-muted)" }}
            >
              <Icon className="size-3.5 shrink-0" style={{ color: active ? "var(--v2-accent)" : undefined }} />
              <span>{item.label}</span>
              {item.badge > 0 && (
                <span
                  className="v2-num px-1 rounded text-t1 leading-tight"
                  style={{
                    background: item.id === "alerts" ? "var(--v2-down-soft)" : "var(--v2-accent-soft)",
                    color: item.id === "alerts" ? "var(--v2-down)" : "var(--v2-accent)",
                  }}
                >
                  {item.badge}
                </span>
              )}
              {active && (
                <span
                  className="absolute left-2 right-2 bottom-0 h-[2px] rounded-full"
                  style={{ background: "var(--v2-accent)" }}
                />
              )}
            </button>
          );
        })}
      </div>

      {/* 內容區 */}
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto p-3.5 space-y-2.5">
        {tab === "intel" && (
          <>
            {marketAlerts.length === 0 ? (
              <div
                className="rounded-lg p-4 text-t2 text-muted-foreground"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                {loading ? "正在讀取 OKX 公開行情…" : "目前主流合約無 ±3% 急動或極端費率。"}
              </div>
            ) : (
              <div className="space-y-1.5">
                {marketAlerts.map((row) => {
                  const up = row.change_24h_pct >= 0;
                  const apr = row.funding_apr_pct;
                  const hotFunding = apr !== null && Math.abs(apr) >= 18;
                  return (
                    <button
                      key={row.symbol}
                      type="button"
                      onClick={() => go("/radar")}
                      className="w-full rounded-lg p-2.5 text-left transition-colors hover:bg-white/[0.04] cursor-pointer"
                      style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-t2 font-semibold text-foreground">{row.base}-USDT 永續</span>
                        <span
                          className="v2-num text-t2 font-semibold"
                          style={{ color: up ? "var(--v2-up)" : "var(--v2-down)" }}
                        >
                          {up ? "+" : ""}
                          {row.change_24h_pct.toFixed(2)}%
                        </span>
                      </div>
                      <div className="mt-1 flex items-center justify-between text-t1 text-muted-foreground">
                        <span className="v2-num">
                          ${row.last.toLocaleString("en-US", { maximumFractionDigits: row.last < 10 ? 4 : 2 })}
                        </span>
                        <span
                          className="v2-num"
                          style={{ color: hotFunding ? "var(--v2-warn)" : "var(--v2-muted)" }}
                        >
                          費率年化 {apr !== null ? `${apr >= 0 ? "+" : ""}${apr.toFixed(1)}%` : "—"}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}

            {topArbs.length > 0 && (
              <div className="pt-1.5 space-y-1.5">
                <div className="text-t1 font-medium text-muted-foreground">跨所費率差（OKX vs HL）</div>
                {topArbs.map((arb) => (
                  <button
                    key={arb.base}
                    type="button"
                    onClick={() => go("/derivatives")}
                    className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left transition-colors hover:bg-white/[0.04] cursor-pointer"
                    style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                  >
                    <div>
                      <div className="text-t2 font-medium text-foreground">{arb.base}</div>
                      <div className="text-t1 text-muted-foreground">{arb.direction}</div>
                    </div>
                    <span className="v2-num text-t2 font-semibold" style={{ color: "var(--v2-accent)" }}>
                      Δ {arb.spread_apr_pct >= 0 ? "+" : ""}
                      {arb.spread_apr_pct.toFixed(1)}%
                    </span>
                  </button>
                ))}
              </div>
            )}

            <button
              type="button"
              onClick={() => go("/intel-hub")}
              className="flex w-full items-center justify-center gap-1.5 rounded-lg py-2 text-t2 font-medium text-muted-foreground hover:text-foreground hover:bg-white/[0.04] transition-colors cursor-pointer"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              <span>開啟完整情報中樞</span>
              <ExternalLink className="size-3.5" />
            </button>
          </>
        )}

        {tab === "news" && (
          <>
            {macro?.liquidity && (
              <div
                className="rounded-lg p-3.5 space-y-2"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                <div className="flex items-center justify-between">
                  <span className="text-t2 font-semibold text-foreground">美元淨流動性（FRED）</span>
                  <span className="v2-num text-t2 font-semibold" style={{ color: "var(--v2-accent)" }}>
                    {macro.liquidity.net_liquidity_b !== null
                      ? `$${(macro.liquidity.net_liquidity_b / 1000).toFixed(2)}T`
                      : "未取得"}
                  </span>
                </div>
                <p className="text-t1 text-muted-foreground leading-relaxed">
                  {macro.regime?.label || "已串接 FRED 流動性序列"}
                </p>
                <button
                  type="button"
                  onClick={() => go("/macro")}
                  className="inline-flex items-center gap-1 text-t2 font-medium cursor-pointer"
                  style={{ color: "var(--v2-accent)" }}
                >
                  <span>查看總經與美股</span>
                  <ExternalLink className="size-3" />
                </button>
              </div>
            )}

            <div
              className="rounded-lg p-3.5 space-y-2"
              style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
            >
              <div className="text-t2 font-semibold text-foreground">新聞快訊串流</div>
              <p className="text-t1 text-muted-foreground leading-relaxed">
                尚未綁定外部新聞推播來源；接入後將即時呈現重要快訊。
              </p>
              <button
                type="button"
                onClick={() => go("/news")}
                className="inline-flex items-center gap-1 text-t2 font-medium cursor-pointer"
                style={{ color: "var(--v2-accent)" }}
              >
                <span>開啟早報頁</span>
                <ExternalLink className="size-3" />
              </button>
            </div>
          </>
        )}

        {tab === "wallets" && (
          <>
            <div
              className="rounded-lg p-3 space-y-2"
              style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
            >
              <div className="flex gap-1">
                {(["HL", "ETH", "SOL", "BTC"] as const).map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setNewChain(c)}
                    className="v2-num rounded-md px-2 py-0.5 text-t1 font-medium cursor-pointer transition-colors"
                    style={{
                      border: newChain === c ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                      background: newChain === c ? "var(--v2-accent-soft)" : "transparent",
                      color: newChain === c ? "var(--v2-accent)" : "var(--v2-muted)",
                    }}
                  >
                    {c}
                  </button>
                ))}
              </div>
              <input
                type="text"
                value={newLabel}
                onChange={(e) => setNewLabel(e.target.value)}
                placeholder="備註標籤（選填）"
                className="w-full rounded-md px-2.5 py-1.5 text-base sm:text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
                style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-bg)" }}
              />
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={newAddr}
                  onChange={(e) => setNewAddr(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") addWallet();
                  }}
                  placeholder="貼上 0x… 錢包地址"
                  className="v2-num flex-1 min-w-0 rounded-md px-2.5 py-1.5 text-base sm:text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
                  style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-bg)" }}
                />
                <button
                  type="button"
                  onClick={addWallet}
                  className="inline-flex shrink-0 items-center gap-1 rounded-md px-2.5 py-1.5 text-t2 font-semibold cursor-pointer"
                  style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
                >
                  <Plus className="size-3.5" />
                  <span>加入</span>
                </button>
              </div>
            </div>

            {wallets.length === 0 ? (
              <div
                className="rounded-lg p-3.5 text-t2 text-muted-foreground"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                尚未加入監控地址。
              </div>
            ) : (
              <div className="space-y-1.5">
                {wallets.map((w) => (
                  <div
                    key={w.id}
                    className="flex items-center justify-between gap-2 rounded-lg px-3 py-2"
                    style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span
                          className="v2-num rounded px-1.5 py-0.5 text-t1 font-semibold"
                          style={{ background: "var(--v2-accent-soft)", color: "var(--v2-accent)" }}
                        >
                          {w.chain}
                        </span>
                        <span className="text-t2 font-medium text-foreground truncate">{w.label}</span>
                      </div>
                      <div className="v2-num mt-0.5 text-t1 text-muted-foreground truncate">{w.address}</div>
                    </div>
                    <V2Tooltip label="移除地址" side="left">
                      <button
                        type="button"
                        onClick={() => removeWallet(w)}
                        aria-label="移除監控地址"
                        className="grid size-7 place-items-center rounded text-muted-foreground hover:text-down cursor-pointer shrink-0"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </V2Tooltip>
                  </div>
                ))}
              </div>
            )}
          </>
        )}

        {tab === "alerts" && (
          <div className="space-y-2">
            {killSwitch?.engaged && (
              <div
                className="rounded-lg p-3 space-y-1.5"
                style={{ border: "1px solid rgba(217,83,96,0.45)", background: "var(--v2-down-soft)" }}
              >
                <div className="text-t2 font-semibold" style={{ color: "var(--v2-down)" }}>
                  Kill-Switch 總開關已鎖定
                </div>
                <p className="text-t1 text-foreground/90">
                  {killSwitch.engaged_record?.reason || "所有策略已暫停開新倉。"}
                </p>
                <button
                  type="button"
                  onClick={() => go("/risk")}
                  className="text-t2 font-semibold underline cursor-pointer"
                  style={{ color: "var(--v2-down)" }}
                >
                  前往風控頁
                </button>
              </div>
            )}

            {connection.status !== "ok" && connection.status !== "loading" && (
              <div
                className="rounded-lg p-3 space-y-1"
                style={{ border: "1px solid rgba(224,168,75,0.4)", background: "rgba(224,168,75,0.10)" }}
              >
                <div className="text-t2 font-semibold" style={{ color: "var(--v2-warn)" }}>
                  本機後端：{connection.status}
                </div>
                <p className="text-t1 text-muted-foreground">{connection.detail || "請檢查本機 API 服務"}</p>
              </div>
            )}

            {!hasCriticalAlert && (
              <div
                className="rounded-lg p-4 text-t2 text-muted-foreground"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                目前無系統告警。
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );

  if (isMobile) {
    return createPortal(
      <div className="fixed inset-0 z-[94] flex flex-col justify-end">
        <div
          data-state={state}
          onClick={() => setOpen(false)}
          className="v2-backdrop fixed inset-0 bg-black/60 backdrop-blur-[2px]"
        />
        {content}
      </div>,
      document.body
    );
  }

  return createPortal(content, document.body);
}
