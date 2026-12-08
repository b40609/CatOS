import { useEffect, useState, useCallback } from "react";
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
 * 需求 5：明確分工的通知中心（與「待處理與事件審計卡」零重疊）
 * - 審計卡專責：策略待辦 DEV/GATE/IDEA、成交流水 BUY/SELL、風控對帳 RISK
 * - 本通知中心專責：外部市場情報異動、宏觀/新聞快訊、監控錢包動作、重大系統告警推播
 */
export function V2NotificationCenter() {
  const open = useV2WorkspaceStore((s) => s.notificationsOpen);
  const setOpen = useV2WorkspaceStore((s) => s.setNotificationsOpen);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";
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

  if (!open) return null;

  // 篩出高信噪比市場異動（24H 漲跌 >= 3% 或費率年化絕對值 >= 18%）
  const marketAlerts = tickers
    .filter((t) => Math.abs(t.change_24h_pct) >= 3 || (t.funding_apr_pct !== null && Math.abs(t.funding_apr_pct) >= 18))
    .sort((a, b) => Math.abs(b.change_24h_pct) - Math.abs(a.change_24h_pct))
    .slice(0, 8);

  const topArbs = [...arbs]
    .sort((a, b) => Math.abs(b.spread_apr_pct) - Math.abs(a.spread_apr_pct))
    .slice(0, 4);

  const hasCriticalAlert =
    Boolean(killSwitch?.engaged) || connection.status === "error" || connection.status === "unavailable";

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
    const next = [item, ...wallets];
    setWallets(next);
    try {
      localStorage.setItem(STORAGE_WALLETS_KEY, JSON.stringify(next));
    } catch {}
    setNewLabel("");
    setNewAddr("");
  };

  const removeWallet = (id: string) => {
    const next = wallets.filter((w) => w.id !== id);
    setWallets(next);
    try {
      localStorage.setItem(STORAGE_WALLETS_KEY, JSON.stringify(next));
    } catch {}
  };

  const go = (to: string) => {
    setOpen(false);
    navigate(to);
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label="情報與通知中心">
      <div className="absolute inset-0 bg-black/50" onClick={() => setOpen(false)} />

      <aside
        className="relative z-10 flex h-full w-full max-w-[400px] flex-col"
        style={{
          background: "var(--v2-popover)",
          borderLeft: "1px solid var(--v2-border-strong)",
        }}
      >
        {/* 頂部 */}
        <div
          className="flex shrink-0 items-center justify-between px-4 py-3.5"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <Bell className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-foreground truncate">
                {isZh ? "情報與通知中心" : "Intelligence & Alerts"}
              </h2>
              <p className="text-t1 text-muted-foreground truncate">
                {isZh ? "市場異動 · 新聞 · 監控錢包（與審計流水獨立）" : "Market · News · Wallets (separate from Audit Log)"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => void loadIntel(true)}
              title={isZh ? "重新整理即時情報" : "Refresh"}
              className="grid size-8 place-items-center rounded-md text-muted-foreground hover:text-foreground cursor-pointer"
            >
              <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
            </button>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="關閉通知中心"
              className="grid size-8 place-items-center rounded-md text-muted-foreground hover:text-foreground cursor-pointer"
            >
              <X className="size-4" />
            </button>
          </div>
        </div>

        {/* 4 類分頁 */}
        <div
          className="grid shrink-0 grid-cols-4 px-2 pt-1.5"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
          role="tablist"
        >
          {(
            [
              { id: "intel", label: isZh ? "市場情報" : "Intel", icon: Activity, badge: marketAlerts.length },
              { id: "news", label: isZh ? "新聞總經" : "News", icon: Newspaper, badge: 0 },
              { id: "wallets", label: isZh ? "監控錢包" : "Wallets", icon: Wallet, badge: wallets.length },
              { id: "alerts", label: isZh ? "告警推播" : "Alerts", icon: ShieldAlert, badge: hasCriticalAlert ? 1 : 0 },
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
                className="relative flex flex-col items-center gap-1 py-2 text-t1 font-medium transition-colors cursor-pointer"
                style={{ color: active ? "var(--v2-fg)" : "var(--v2-muted)" }}
              >
                <div className="relative flex items-center gap-1">
                  <Icon className="size-3.5" style={{ color: active ? "var(--v2-accent)" : undefined }} />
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
                </div>
                <span>{item.label}</span>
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
        <div className="v2-scroll flex-1 min-h-0 overflow-y-auto p-4 space-y-3">
          {tab === "intel" && (
            <>
              <div className="flex items-center justify-between text-t1 text-muted-foreground">
                <span>OKX 永續異動與費率極值</span>
                <span className="v2-num">{lastUpdated ? `更新 ${lastUpdated}` : loading ? "讀取中…" : "尚未讀取"}</span>
              </div>

              {marketAlerts.length === 0 ? (
                <div
                  className="rounded-md p-4 text-t2 text-muted-foreground"
                  style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                >
                  {loading
                    ? "正在抓取 OKX 公開行情與費率…"
                    : "目前主流永續合約無超過 ±3% 急動或極端費率異動。"}
                </div>
              ) : (
                <div className="space-y-2">
                  {marketAlerts.map((row) => {
                    const up = row.change_24h_pct >= 0;
                    const apr = row.funding_apr_pct;
                    const hotFunding = apr !== null && Math.abs(apr) >= 18;
                    return (
                      <button
                        key={row.symbol}
                        type="button"
                        onClick={() => go("/radar")}
                        className="w-full rounded-md p-3 text-left transition-colors cursor-pointer"
                        style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-t3 font-semibold text-foreground">{row.base}-USDT 永續</span>
                          <span
                            className="v2-num text-t2 font-semibold"
                            style={{ color: up ? "var(--v2-up)" : "var(--v2-down)" }}
                          >
                            {up ? "+" : ""}
                            {row.change_24h_pct.toFixed(2)}%
                          </span>
                        </div>
                        <div className="mt-1 flex items-center justify-between text-t1 text-muted-foreground">
                          <span className="v2-num">現價 ${row.last.toLocaleString("en-US", { maximumFractionDigits: row.last < 10 ? 4 : 2 })}</span>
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
                <div className="pt-2 space-y-2">
                  <div className="text-t2 font-medium text-foreground/85">OKX vs Hyperliquid 跨所費率差</div>
                  {topArbs.map((arb) => (
                    <button
                      key={arb.base}
                      type="button"
                      onClick={() => go("/derivatives")}
                      className="flex w-full items-center justify-between rounded-md px-3 py-2 text-left cursor-pointer"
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
                className="flex w-full items-center justify-center gap-1.5 rounded-md py-2 text-t2 font-medium text-muted-foreground hover:text-foreground cursor-pointer"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <span>前往完整即時情報中樞</span>
                <ExternalLink className="size-3.5" />
              </button>
            </>
          )}

          {tab === "news" && (
            <>
              {macro?.liquidity && (
                <div
                  className="rounded-md p-3.5 space-y-2"
                  style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                >
                  <div className="flex items-center justify-between">
                    <span className="text-t3 font-semibold text-foreground">美元淨流動性脈動（FRED）</span>
                    <span className="v2-num text-t2" style={{ color: "var(--v2-accent)" }}>
                      {macro.liquidity.net_liquidity_b !== null
                        ? `$${(macro.liquidity.net_liquidity_b / 1000).toFixed(2)}T`
                        : "未取得"}
                    </span>
                  </div>
                  <p className="text-t2 text-muted-foreground leading-relaxed">
                    {macro.regime?.label || "已串接 FRED 資產負債表、TGA 與 RRP 公開序列"}
                  </p>
                  <button
                    type="button"
                    onClick={() => go("/macro")}
                    className="inline-flex items-center gap-1 text-t2 font-medium cursor-pointer"
                    style={{ color: "var(--v2-accent)" }}
                  >
                    <span>查看總經與美股板塊</span>
                    <ExternalLink className="size-3" />
                  </button>
                </div>
              )}

              <div
                className="rounded-md p-4 space-y-2"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                <div className="text-t3 font-semibold text-foreground">新聞快訊與 Yaozi / OmniKeep 串接槽位</div>
                <p className="text-t2 text-muted-foreground leading-relaxed">
                  已保留專屬新聞與早報推播流。目前尚未綁定外部即時新聞串流（不造假頭條），後續接上 OmniKeep 收藏與 intel-v2 情報掃描事件後會直接推播於此。
                </p>
                <button
                  type="button"
                  onClick={() => go("/news")}
                  className="inline-flex items-center gap-1.5 text-t2 font-medium cursor-pointer"
                  style={{ color: "var(--v2-accent)" }}
                >
                  <span>檢視資訊早報規劃頁</span>
                  <ExternalLink className="size-3" />
                </button>
              </div>
            </>
          )}

          {tab === "wallets" && (
            <>
              <div
                className="rounded-md p-3.5 space-y-2.5"
                style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
              >
                <div className="text-t3 font-semibold text-foreground">新增監控錢包 / 聰明錢地址</div>
                <div className="flex gap-1.5">
                  {(["HL", "ETH", "SOL", "BTC"] as const).map((c) => (
                    <button
                      key={c}
                      type="button"
                      onClick={() => setNewChain(c)}
                      className="v2-num rounded px-2 py-1 text-t1 font-medium cursor-pointer"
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
                  placeholder="備註標籤（例：Hyperliquid 巨鯨 #1）"
                  className="w-full rounded px-2.5 py-1.5 text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
                  style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-bg)" }}
                />
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={newAddr}
                    onChange={(e) => setNewAddr(e.target.value)}
                    placeholder="貼上 0x... 或錢包地址"
                    className="v2-num flex-1 min-w-0 rounded px-2.5 py-1.5 text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
                    style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-bg)" }}
                  />
                  <button
                    type="button"
                    onClick={addWallet}
                    className="inline-flex shrink-0 items-center gap-1 rounded px-3 py-1.5 text-t2 font-semibold cursor-pointer"
                    style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
                  >
                    <Plus className="size-3.5" />
                    <span>加入</span>
                  </button>
                </div>
              </div>

              {wallets.length === 0 ? (
                <div
                  className="rounded-md p-4 text-t2 text-muted-foreground leading-relaxed"
                  style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                >
                  尚未加入監控錢包。名單會儲存在本機，待鏈上事件推送模組接入後，自動於此通知大額開平倉與轉帳動作。
                </div>
              ) : (
                <div className="space-y-2">
                  {wallets.map((w) => (
                    <div
                      key={w.id}
                      className="flex items-center justify-between gap-2 rounded-md px-3 py-2.5"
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
                        <div className="v2-num mt-0.5 text-t1 text-muted-foreground truncate">
                          {w.address}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => removeWallet(w.id)}
                        aria-label="移除監控地址"
                        className="p-1.5 text-muted-foreground hover:text-down cursor-pointer shrink-0"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {tab === "alerts" && (
            <div className="space-y-2.5">
              {killSwitch?.engaged && (
                <div
                  className="rounded-md p-3.5 space-y-1.5"
                  style={{ border: "1px solid rgba(217,83,96,0.45)", background: "var(--v2-down-soft)" }}
                >
                  <div className="text-t3 font-semibold" style={{ color: "var(--v2-down)" }}>
                    Kill-Switch 總開關已鎖定
                  </div>
                  <p className="text-t2 text-foreground/90">
                    {killSwitch.engaged_record?.reason || "所有策略已停止開新倉，僅允許減倉保護。"}
                  </p>
                  <button
                    type="button"
                    onClick={() => go("/risk")}
                    className="text-t2 font-semibold underline cursor-pointer"
                    style={{ color: "var(--v2-down)" }}
                  >
                    前往風控頁檢視
                  </button>
                </div>
              )}

              {connection.status !== "ok" && connection.status !== "loading" && (
                <div
                  className="rounded-md p-3.5 space-y-1"
                  style={{ border: "1px solid rgba(224,168,75,0.4)", background: "rgba(224,168,75,0.10)" }}
                >
                  <div className="text-t3 font-semibold" style={{ color: "var(--v2-warn)" }}>
                    本機後端狀態：{connection.status}
                  </div>
                  <p className="text-t2 text-muted-foreground">{connection.detail || "請確認本機 API 服務運作狀態"}</p>
                </div>
              )}

              {!hasCriticalAlert && (
                <div
                  className="rounded-md p-4 space-y-1.5"
                  style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                >
                  <div className="text-t3 font-medium text-foreground">目前無嚴重告警</div>
                  <p className="text-t2 text-muted-foreground leading-relaxed">
                    日常成交（BUY/SELL）、風控對帳（RISK）與策略待辦（DEV/GATE/IDEA）已統一收在總覽「待處理與事件審計」卡片，不在此重複干擾。
                  </p>
                </div>
              )}
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
