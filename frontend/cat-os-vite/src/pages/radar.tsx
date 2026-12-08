import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowUpDown,
  CandlestickChart,
  Filter,
  Flame,
  Radar,
  Radio,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { V2IconButton, V2Tooltip } from "@/v2/components/V2Tooltip";
import {
  fetchLiveOkxMarket,
  fetchProRadar,
  getCachedLiveOkxMarket,
  getCachedProRadar,
  type LiveOkxMarketResponse,
  type LiveOkxTickerRow,
  type ProRadarResponse,
  type ProRadarRow,
} from "@/adapters/pro-analytics-adapter";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/radar")({
  component: RadarPage,
});

type RadarTab = "overview" | "live-top20" | "accum" | "crowding" | "custom";
type SortKey = "change_24h_pct" | "change_7d_pct" | "rsi_4h" | "funding_apr_pct" | "atr_pct_4h";

function fmtNum(v: number, digits = 2, signed = false) {
  const s = v.toFixed(digits);
  return signed && v > 0 ? `+${s}` : s;
}

function fmtPrice(v: number) {
  if (!Number.isFinite(v)) return "—";
  if (v >= 1000) return v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  if (v >= 100) return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (v >= 1) return v.toFixed(4);
  return v.toFixed(5);
}

function fmtUsd(v: number | null | undefined) {
  if (v === null || v === undefined || !Number.isFinite(v) || v <= 0) return "—";
  if (v >= 1e9) return `$${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `$${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `$${(v / 1e3).toFixed(0)}K`;
  return `$${v.toFixed(0)}`;
}

function fmtCountdown(sec: number | null | undefined) {
  if (sec === null || sec === undefined || sec <= 0) return "—";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return `${String(h).padStart(2, "0")}h${String(m).padStart(2, "0")}m`;
}

interface MergedRadarRow extends ProRadarRow {
  liveOverlay: boolean;
  oi_usd?: number;
  vol_24h_usd?: number;
  countdown_sec?: number | null;
}

function RadarPage() {
  const [tab, setTab] = useState<RadarTab>("overview");
  const [activeTemplate, setActiveTemplate] = useState("all");
  const [sortKey, setSortKey] = useState<SortKey>("change_24h_pct");
  const [sortDesc, setSortDesc] = useState(true);
  const [useLiveOverlay, setUseLiveOverlay] = useState(true);

  const [data, setData] = useState<ProRadarResponse | null>(() => getCachedProRadar("all") ?? null);
  const [liveMarket, setLiveMarket] = useState<LiveOkxMarketResponse | null>(() => getCachedLiveOkxMarket() ?? null);
  const [loading, setLoading] = useState(() => !getCachedProRadar("all"));
  const [liveLoading, setLiveLoading] = useState(() => !getCachedLiveOkxMarket());
  const [error, setError] = useState<string | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);

  const loadRadar = (tpl = activeTemplate, force = false) => {
    const cached = force ? undefined : getCachedProRadar(tpl);
    if (cached) {
      setData(cached);
      setLoading(false);
    } else {
      setLoading(true);
    }
    setError(null);
    fetchProRadar(tpl, force)
      .then((res) => setData(res))
      .catch((err: Error) => setError(err.message || "載入雷達資料失敗"))
      .finally(() => setLoading(false));
  };

  const loadLive = (refresh = false) => {
    if (!refresh && getCachedLiveOkxMarket()) {
      setLiveLoading(false);
    } else {
      setLiveLoading(true);
    }
    setLiveError(null);
    fetchLiveOkxMarket(refresh)
      .then((res) => {
        setLiveMarket(res);
        if (res.status === "degraded") {
          setLiveError(res.errors?.join(" / ") || "OKX 公開行情暫時不可達");
        }
      })
      .catch((err: Error) => setLiveError(err.message || "OKX 公開即時行情連線失敗"))
      .finally(() => setLiveLoading(false));
  };

  useEffect(() => {
    loadRadar(activeTemplate);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTemplate]);

  useEffect(() => {
    loadLive(false);
  }, []);

  const liveBySymbol = useMemo(() => {
    const map = new Map<string, LiveOkxTickerRow>();
    for (const r of liveMarket?.core_rows ?? []) map.set(r.symbol, r);
    for (const r of liveMarket?.top_volume_rows ?? []) {
      if (!map.has(r.symbol)) map.set(r.symbol, r);
    }
    return map;
  }, [liveMarket]);

  const mergedRows = useMemo<MergedRadarRow[]>(() => {
    const src = tab === "custom" ? (data?.rows ?? []) : (data?.all_rows ?? []);
    return src.map((row) => {
      const lv = useLiveOverlay ? liveBySymbol.get(row.symbol) : undefined;
      if (!lv) return { ...row, liveOverlay: false };
      return {
        ...row,
        price: lv.last > 0 ? lv.last : row.price,
        change_24h_pct: lv.change_24h_pct,
        funding_rate_pct: lv.funding_rate_pct ?? row.funding_rate_pct,
        funding_apr_pct: lv.funding_apr_pct ?? row.funding_apr_pct,
        oi_usd: lv.oi_usd,
        vol_24h_usd: lv.vol_24h_usd,
        countdown_sec: lv.countdown_sec,
        liveOverlay: true,
      };
    });
  }, [data, tab, useLiveOverlay, liveBySymbol]);

  const sortedRows = useMemo<MergedRadarRow[]>(() => {
    if (tab === "accum") {
      return [...mergedRows].sort(
        (a, b) => Math.abs(b.funding_apr_pct) - Math.abs(a.funding_apr_pct)
      );
    }
    return [...mergedRows].sort((a, b) => {
      const diff = a[sortKey] - b[sortKey];
      return sortDesc ? -diff : diff;
    });
  }, [mergedRows, tab, sortKey, sortDesc]);

  const crowdingRows = useMemo(() => {
    const src = data?.all_rows ?? [];
    return [...src].sort(
      (a, b) => Math.max(b.crowding_long, b.crowding_short) - Math.max(a.crowding_long, a.crowding_short)
    );
  }, [data]);

  const toggleSort = (k: SortKey) => {
    if (sortKey === k) setSortDesc((v) => !v);
    else {
      setSortKey(k);
      setSortDesc(true);
    }
  };

  const handleRefreshAll = () => {
    loadRadar(activeTemplate);
    loadLive(true);
  };

  const isLiveConnected = Boolean(liveMarket && liveMarket.status !== "degraded" && !liveError);
  const liveTimeStr = liveMarket?.fetched_at
    ? new Date(liveMarket.fetched_at).toLocaleTimeString("zh-TW", { hour12: false })
    : null;

  const tabs: { id: RadarTab; label: string }[] = [
    { id: "overview", label: "主力 10 檔行情與結構" },
    { id: "live-top20", label: "OKX 全市場熱門 Top 20" },
    { id: "accum", label: "吸籌與資金費率極值" },
    { id: "crowding", label: "多空擁擠雙向排行" },
    { id: "custom", label: "自訂雷達（11 套專家範本）" },
  ];

  return (
    <AppShell>
      <div className="space-y-4">
        {/* 頂部控制列 */}
        <section className="panel p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <Radar className="size-4.5 text-primary shrink-0" />
                <span className="text-base font-semibold text-foreground">
                  行情雷達與自訂條件選幣
                </span>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.10] bg-white/[0.03] px-2.5 py-0.5 text-t1 text-muted-foreground num">
                  <span
                    className={cn(
                      "size-1.5 rounded-full",
                      isLiveConnected ? "bg-emerald-400" : liveLoading ? "bg-muted-foreground/60" : "bg-amber-400"
                    )}
                  />
                  {isLiveConnected
                    ? `OKX 公開即時 · ${liveMarket?.total_usdt_swaps ?? 0} 檔永續${liveTimeStr ? ` · ${liveTimeStr}` : ""}`
                    : liveLoading
                    ? "同步 OKX 公開行情中"
                    : "OKX 離線 · 顯示本機切面"}
                </span>
              </div>
              <p className="mt-1 text-t2 text-muted-foreground">
                結合 OKX 公開即時報價／OI／即時資金費率，與本機授權 10 檔 4H 歷史結構、RSI、ATR 波動分位及 11 套專家選幣條件。
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div
                role="radiogroup"
                aria-label="報價疊加模式"
                className="inline-flex h-8 items-center rounded-full border border-white/[0.10] bg-white/[0.04] p-0.5"
              >
                <button
                  type="button"
                  role="radio"
                  aria-checked={useLiveOverlay}
                  onClick={() => setUseLiveOverlay(true)}
                  className={cn(
                    "inline-flex h-full items-center gap-1 rounded-full px-2.5 text-t1 font-medium cursor-pointer",
                    useLiveOverlay ? "bg-primary/20 text-primary font-semibold" : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Radio className="size-3" />
                  <span>含 OKX 即時報價</span>
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={!useLiveOverlay}
                  onClick={() => setUseLiveOverlay(false)}
                  className={cn(
                    "inline-flex h-full items-center rounded-full px-2.5 text-t1 font-medium cursor-pointer",
                    !useLiveOverlay ? "bg-white/[0.14] text-foreground font-semibold" : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <span>僅本機資料</span>
                </button>
              </div>

              <V2IconButton
                tooltip="重新整理即時行情"
                onClick={handleRefreshAll}
                className="v2-icon-hover"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <RefreshCw className={cn("size-3.5", (loading || liveLoading) && "animate-spin")} />
              </V2IconButton>
            </div>
          </div>

          <div className="mt-3 flex items-center gap-1.5 overflow-x-auto border-t border-white/[0.07] pt-3 pb-0.5 md:flex-wrap md:overflow-visible">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={cn(
                  "h-9 md:h-8 shrink-0 whitespace-nowrap rounded-full px-3.5 text-t2 font-medium transition-colors cursor-pointer",
                  tab === t.id
                    ? "bg-primary/20 text-primary font-semibold"
                    : "bg-white/[0.04] text-muted-foreground hover:text-foreground"
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
        </section>

        {error && (
          <div className="panel border-rose-500/35 bg-rose-500/[0.08] p-4 text-t3 text-rose-300">
            {error}
          </div>
        )}

        {liveError && (
          <div className="panel flex items-center gap-2 border-amber-500/35 bg-amber-500/[0.06] px-4 py-2.5 text-t2 text-amber-200">
            <AlertTriangle className="size-4 shrink-0 text-amber-400" />
            <span>
              OKX 公開即時行情同步失敗（{liveError}），以下主力表維持顯示本機授權歸檔切面。
            </span>
          </div>
        )}

        {/* Tab 2: OKX 全市場熱門 Top 20（純即時公開資料） */}
        {tab === "live-top20" && (
          <section className="panel overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] px-4 py-3">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <Radio className="size-4 text-primary" />
                <span>OKX 全市場 USDT 永續 24h 成交額 Top 20</span>
              </div>
              <span className="text-t1 text-muted-foreground num">
                共掃描 {liveMarket?.total_usdt_swaps ?? 0} 檔合約 · 零金鑰唯讀公開端點
              </span>
            </div>

            {/* 手機版卡片清單 */}
            <div className="divide-y divide-white/[0.06] md:hidden">
              {(liveMarket?.top_volume_rows ?? []).map((r, idx) => (
                <div key={r.symbol} className="space-y-2 px-3.5 py-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-mono text-t1 text-muted-foreground num">#{idx + 1}</span>
                      <span className="font-semibold text-foreground">{r.base}</span>
                      <span className="text-t1 text-muted-foreground whitespace-nowrap">USDT-SWAP</span>
                    </div>
                    <div className="flex items-baseline gap-2 shrink-0 num">
                      <span className="font-semibold text-foreground">{fmtPrice(r.last)}</span>
                      <span className={cn("text-t2 font-semibold", r.change_24h_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtNum(r.change_24h_pct, 2, true)}%
                      </span>
                    </div>
                  </div>
                  <div className="grid grid-cols-3 gap-2 rounded-lg bg-white/[0.02] px-2.5 py-2 text-t1 num">
                    <div>
                      <div className="text-muted-foreground">24h 成交額</div>
                      <div className="mt-0.5 font-medium text-foreground/90">{fmtUsd(r.vol_24h_usd)}</div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">OI</div>
                      <div className="mt-0.5 font-medium text-foreground/90">{fmtUsd(r.oi_usd)}</div>
                    </div>
                    <div className="text-right">
                      <div className="text-muted-foreground">資金費率</div>
                      <div className={cn("mt-0.5 font-medium", (r.funding_rate_pct ?? 0) < 0 ? "text-emerald-400" : "text-foreground/90")}>
                        {r.funding_rate_pct !== null ? `${fmtNum(r.funding_rate_pct, 4, true)}%` : "—"}
                      </div>
                    </div>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-t1 text-muted-foreground num">
                      結算 {fmtCountdown(r.countdown_sec)}
                      {r.funding_apr_pct !== null ? ` · 年化 ${fmtNum(r.funding_apr_pct, 1, true)}%` : ""}
                    </span>
                    <Link
                      to="/pro-chart"
                      className="inline-flex h-8 items-center gap-1 rounded-md border border-white/[0.10] px-2.5 text-t1 text-foreground/85 hover:bg-white/[0.06]"
                    >
                      <CandlestickChart className="size-3.5" />
                      <span>看圖</span>
                    </Link>
                  </div>
                </div>
              ))}
              {!liveLoading && (liveMarket?.top_volume_rows?.length ?? 0) === 0 && (
                <div className="px-4 py-8 text-center text-t3 text-muted-foreground">
                  目前無法取得 OKX 公開行情，請稍後點擊「即時同步」重試。
                </div>
              )}
            </div>

            {/* 桌機版完整表格 */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full text-left text-t2">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-t1 text-muted-foreground whitespace-nowrap">
                    <th className="px-3.5 py-2.5 font-medium">#</th>
                    <th className="px-3.5 py-2.5 font-medium">合約</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">最新價</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">24h 漲跌幅</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">24h 成交額</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">OI</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">即時資金費率 / 年化</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">結算倒數</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06] num">
                  {(liveMarket?.top_volume_rows ?? []).map((r, idx) => (
                    <tr key={r.symbol} className="hover:bg-white/[0.03] transition-colors">
                      <td className="px-3.5 py-2.5 text-muted-foreground">{idx + 1}</td>
                      <td className="px-3.5 py-2.5">
                        <span className="font-semibold text-foreground">{r.base}</span>
                        <span className="ml-1.5 text-t1 text-muted-foreground">USDT-SWAP</span>
                      </td>
                      <td className="px-3.5 py-2.5 text-right font-medium text-foreground">
                        {fmtPrice(r.last)}
                      </td>
                      <td
                        className={cn(
                          "px-3.5 py-2.5 text-right font-semibold",
                          r.change_24h_pct >= 0 ? "text-up" : "text-down"
                        )}
                      >
                        {fmtNum(r.change_24h_pct, 2, true)}%
                      </td>
                      <td className="px-3.5 py-2.5 text-right text-foreground/90">
                        {fmtUsd(r.vol_24h_usd)}
                      </td>
                      <td className="px-3.5 py-2.5 text-right text-foreground/90">
                        {fmtUsd(r.oi_usd)}
                      </td>
                      <td className="px-3.5 py-2.5 text-right">
                        {r.funding_rate_pct !== null && r.funding_apr_pct !== null ? (
                          <div>
                            <span
                              className={
                                r.funding_rate_pct < 0
                                  ? "text-emerald-400 font-semibold"
                                  : "text-foreground"
                              }
                            >
                              {fmtNum(r.funding_rate_pct, 4, true)}%
                            </span>
                            <span className="ml-1.5 text-t1 text-muted-foreground">
                              ({fmtNum(r.funding_apr_pct, 1, true)}%)
                            </span>
                          </div>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </td>
                      <td className="px-3.5 py-2.5 text-right text-muted-foreground">
                        {fmtCountdown(r.countdown_sec)}
                      </td>
                      <td className="px-3.5 py-2.5 text-right font-sans">
                        <Link
                          to="/pro-chart"
                          className="inline-flex h-7 items-center gap-1 rounded-md border border-white/[0.10] px-2 text-t1 text-foreground/85 hover:bg-white/[0.06]"
                        >
                          <CandlestickChart className="size-3" />
                          <span>看圖</span>
                        </Link>
                      </td>
                    </tr>
                  ))}
                  {!liveLoading && (liveMarket?.top_volume_rows?.length ?? 0) === 0 && (
                    <tr>
                      <td colSpan={9} className="px-4 py-8 text-center text-t3 text-muted-foreground">
                        目前無法取得 OKX 公開行情，請稍後點擊「即時同步」重試。
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* Tab 5: 11 套自訂雷達範本選擇器 */}
        {tab === "custom" && data && (
          <section className="panel p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <Filter className="size-4 text-primary" />
                <span>專家自訂雷達範本（點擊即時篩選）</span>
              </div>
              {activeTemplate !== "all" && (
                <button
                  type="button"
                  onClick={() => setActiveTemplate("all")}
                  className="text-t2 text-primary hover:underline cursor-pointer"
                >
                  顯示全部 10 檔
                </button>
              )}
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {data.templates.map((tpl) => {
                const selected = activeTemplate === tpl.id;
                return (
                  <button
                    key={tpl.id}
                    type="button"
                    onClick={() => setActiveTemplate(selected ? "all" : tpl.id)}
                    className={cn(
                      "rounded-xl border p-3 text-left transition-all cursor-pointer",
                      selected
                        ? "border-primary/75 bg-primary/[0.10]"
                        : "border-white/[0.08] bg-white/[0.02] hover:bg-white/[0.05]"
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-t3 font-semibold text-foreground">{tpl.name}</span>
                      <span
                        className={cn(
                          "rounded-full px-2 py-0.5 text-t1 font-semibold num",
                          (tpl.hits ?? 0) > 0
                            ? "bg-primary/18 text-primary"
                            : "bg-white/[0.06] text-muted-foreground"
                        )}
                      >
                        {tpl.hits ?? 0} 檔
                      </span>
                    </div>
                    <p className="mt-1 text-t1 text-muted-foreground leading-relaxed">
                      {tpl.description}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-1">
                      {tpl.conditions.map((c) => (
                        <span
                          key={c}
                          className="rounded bg-white/[0.05] px-1.5 py-0.5 text-t1 text-foreground/80 num"
                        >
                          {c}
                        </span>
                      ))}
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
        )}

        {/* Tab 4: 多空擁擠雙向條形圖（對標 Sentrix /tool/crowding） */}
        {tab === "crowding" && (
          <section className="panel p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <Flame className="size-4 text-primary" />
                <span>合約多空擁擠度雙向排行（左：軋空風險 ｜ 右：多殺多風險）</span>
              </div>
              <span className="text-t1 text-muted-foreground">門檻 45 為偏擠警戒線 · 評分不是預測</span>
            </div>

            <div className="divide-y divide-white/[0.06]">
              {crowdingRows.map((row, idx) => (
                <div
                  key={row.symbol}
                  className="grid grid-cols-12 items-center gap-2 py-2.5 text-t2 num"
                >
                  <div className="col-span-3 sm:col-span-2 flex items-center gap-2">
                    <span className="w-4 text-t1 text-muted-foreground">{idx + 1}</span>
                    <span className="font-semibold text-foreground">{row.base}</span>
                  </div>

                  {/* 左：空單擠（軋空風險） */}
                  <div className="col-span-4 flex items-center justify-end gap-2">
                    <span className="w-7 text-right text-emerald-400 font-medium">
                      {row.crowding_short}
                    </span>
                    <div className="relative h-2.5 w-full max-w-[180px] overflow-hidden rounded-full bg-white/[0.06]">
                      <div
                        className="absolute inset-y-0 right-0 rounded-full bg-emerald-400/80"
                        style={{ width: `${row.crowding_short}%` }}
                      />
                    </div>
                  </div>

                  <div className="col-span-1 text-center text-t1 text-muted-foreground">｜</div>

                  {/* 右：多單擠（多殺多風險） */}
                  <div className="col-span-4 sm:col-span-5 flex items-center gap-2">
                    <div className="relative h-2.5 w-full max-w-[180px] overflow-hidden rounded-full bg-white/[0.06]">
                      <div
                        className="absolute inset-y-0 left-0 rounded-full bg-rose-400/80"
                        style={{ width: `${row.crowding_long}%` }}
                      />
                    </div>
                    <span className="w-7 text-rose-400 font-medium">{row.crowding_long}</span>
                    <span className="hidden md:inline text-t1 text-muted-foreground">
                      費率年化 {fmtNum(row.funding_apr_pct, 1, true)}%
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* 主表格（適用於 主力 10 檔 / 吸籌費率極值 / 自訂雷達結果） */}
        {tab !== "crowding" && tab !== "live-top20" && (
          <section className="panel overflow-hidden">
            {/* 手機版排序條 ＋ 卡片清單（避免 9 欄硬塞造成直排折字與切半） */}
            <div className="md:hidden">
              <div className="flex items-center gap-1.5 overflow-x-auto border-b border-white/[0.07] bg-white/[0.02] px-3 py-2">
                <span className="shrink-0 text-t1 text-muted-foreground">排序：</span>
                {(
                  [
                    { key: "change_24h_pct", label: "24H" },
                    { key: "change_7d_pct", label: "7D" },
                    { key: "rsi_4h", label: "RSI(4H)" },
                    { key: "funding_apr_pct", label: "費率年化" },
                    { key: "atr_pct_4h", label: "ATR%" },
                  ] as const
                ).map((s) => (
                  <button
                    key={s.key}
                    type="button"
                    onClick={() => toggleSort(s.key)}
                    className={cn(
                      "inline-flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2.5 text-t1 font-medium cursor-pointer",
                      sortKey === s.key
                        ? "bg-primary/20 text-primary font-semibold"
                        : "bg-white/[0.04] text-muted-foreground"
                    )}
                  >
                    <span>{s.label}</span>
                    <ArrowUpDown className="size-3" />
                  </button>
                ))}
              </div>

              <div className="divide-y divide-white/[0.06]">
                {sortedRows.map((row) => (
                  <div key={row.symbol} className="space-y-2.5 px-3.5 py-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="text-sm font-bold text-foreground">{row.base}</span>
                        <span className="shrink-0 whitespace-nowrap rounded bg-white/[0.07] px-2 py-0.5 text-t1 text-foreground/85">
                          {row.regime}
                        </span>
                      </div>
                      <div className="flex items-baseline gap-2 shrink-0 num">
                        <span className="text-sm font-semibold text-foreground">{fmtPrice(row.price)}</span>
                        <span className={cn("text-t2 font-semibold", row.change_24h_pct >= 0 ? "text-up" : "text-down")}>
                          {fmtNum(row.change_24h_pct, 2, true)}%
                        </span>
                      </div>
                    </div>

                    <div className="grid grid-cols-3 gap-2 rounded-lg bg-white/[0.02] px-2.5 py-2 text-t1 num">
                      <div>
                        <div className="text-muted-foreground">7D / OI</div>
                        <div className={cn("mt-0.5 font-medium", row.change_7d_pct >= 0 ? "text-up" : "text-down")}>
                          {fmtNum(row.change_7d_pct, 2, true)}%
                        </div>
                        {row.liveOverlay && (
                          <div className="text-muted-foreground">{fmtUsd(row.oi_usd)}</div>
                        )}
                      </div>
                      <div>
                        <div className="text-muted-foreground">RSI(4H) / ATR</div>
                        <div
                          className={cn(
                            "mt-0.5 font-medium",
                            row.rsi_4h >= 65
                              ? "text-amber-300"
                              : row.rsi_4h <= 35
                              ? "text-emerald-400"
                              : "text-foreground/90"
                          )}
                        >
                          {row.rsi_4h.toFixed(1)}
                        </div>
                        <div className="text-muted-foreground">{row.atr_pct_4h.toFixed(2)}%</div>
                      </div>
                      <div className="text-right">
                        <div className="text-muted-foreground">費率 / 年化</div>
                        <div className={cn("mt-0.5 font-medium", row.funding_rate_pct < 0 ? "text-emerald-400" : "text-foreground")}>
                          {fmtNum(row.funding_rate_pct, 4, true)}%
                        </div>
                        <div className="text-muted-foreground">{fmtNum(row.funding_apr_pct, 1, true)}%</div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1 min-w-0">
                        {row.risk_flags.length > 0 ? (
                          row.risk_flags.map((f) => (
                            <span
                              key={f}
                              className="inline-flex items-center gap-1 whitespace-nowrap rounded bg-amber-500/12 px-1.5 py-0.5 text-t1 text-amber-300"
                            >
                              <AlertTriangle className="size-3 shrink-0" />
                              {f}
                            </span>
                          ))
                        ) : (
                          <span className="text-t1 text-muted-foreground">
                            命中 {row.matched_templates.length} 項條件
                          </span>
                        )}
                      </div>
                      <div className="inline-flex items-center gap-1.5 shrink-0">
                        <Link
                          to="/pro-chart"
                          className="inline-flex h-8 items-center gap-1 rounded-md border border-white/[0.10] px-2.5 text-t1 text-foreground/85 hover:bg-white/[0.06]"
                        >
                          <CandlestickChart className="size-3.5" />
                          <span>看圖</span>
                        </Link>
                        <Link
                          to="/ai-lab"
                          className="inline-flex h-8 items-center gap-1 rounded-md border border-primary/35 bg-primary/10 px-2.5 text-t1 text-primary hover:bg-primary/20"
                        >
                          <Sparkles className="size-3.5" />
                          <span>審查</span>
                        </Link>
                      </div>
                    </div>
                  </div>
                ))}
                {!loading && sortedRows.length === 0 && (
                  <div className="px-4 py-8 text-center text-t3 text-muted-foreground">
                    目前沒有符合此條件範本的幣種，請切換其他專家範本檢視。
                  </div>
                )}
              </div>
            </div>

            {/* 桌機版完整表格 */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full text-left text-t2">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-t1 text-muted-foreground whitespace-nowrap">
                    <th className="px-3.5 py-2.5 font-medium">幣種 / 結構</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">
                      {useLiveOverlay && isLiveConnected ? "OKX 最新價 / OI" : "歸檔收盤價"}
                    </th>
                    <th className="px-3.5 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("change_24h_pct")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>24H</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3.5 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("change_7d_pct")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>7D</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3.5 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("rsi_4h")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>RSI(4H)</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3.5 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("funding_apr_pct")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>資金費率 / 年化</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3.5 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("atr_pct_4h")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>ATR% / 乖離</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3.5 py-2.5 font-medium">風險提醒 / 命中範本</th>
                    <th className="px-3.5 py-2.5 font-medium text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06] num">
                  {sortedRows.map((row) => (
                    <tr key={row.symbol} className="hover:bg-white/[0.03] transition-colors">
                      <td className="px-3.5 py-2.5 whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-foreground">{row.base}</span>
                          <span className="whitespace-nowrap rounded bg-white/[0.06] px-1.5 py-0.5 text-t1 text-muted-foreground font-sans">
                            {row.regime}
                          </span>
                        </div>
                      </td>
                      <td className="px-3.5 py-2.5 text-right">
                        <div className="font-medium text-foreground">{fmtPrice(row.price)}</div>
                        {row.liveOverlay && (
                          <div className="text-t1 text-muted-foreground">
                            OI {fmtUsd(row.oi_usd)}
                          </div>
                        )}
                      </td>
                      <td className={cn("px-3.5 py-2.5 text-right font-semibold", row.change_24h_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtNum(row.change_24h_pct, 2, true)}%
                      </td>
                      <td className={cn("px-3.5 py-2.5 text-right", row.change_7d_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtNum(row.change_7d_pct, 2, true)}%
                      </td>
                      <td className="px-3.5 py-2.5 text-right">
                        <span
                          className={cn(
                            "font-medium",
                            row.rsi_4h >= 65
                              ? "text-amber-300"
                              : row.rsi_4h <= 35
                              ? "text-emerald-400"
                              : "text-foreground/90"
                          )}
                        >
                          {row.rsi_4h.toFixed(1)}
                        </span>
                      </td>
                      <td className="px-3.5 py-2.5 text-right">
                        <div className={row.funding_rate_pct < 0 ? "text-emerald-400 font-semibold" : "text-foreground"}>
                          {fmtNum(row.funding_rate_pct, 4, true)}%
                        </div>
                        <div className="text-t1 text-muted-foreground font-sans">
                          年化 {fmtNum(row.funding_apr_pct, 1, true)}% ·{" "}
                          {row.liveOverlay && row.countdown_sec
                            ? `結算 ${fmtCountdown(row.countdown_sec)}`
                            : row.funding_trend}
                        </div>
                      </td>
                      <td className="px-3.5 py-2.5 text-right">
                        <div>{row.atr_pct_4h.toFixed(2)}%</div>
                        <div className="text-t1 text-muted-foreground">
                          {fmtNum(row.extension_atr, 2, true)} ATR
                        </div>
                      </td>
                      <td className="px-3.5 py-2.5 font-sans">
                        {row.risk_flags.length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {row.risk_flags.map((f) => (
                              <span
                                key={f}
                                className="inline-flex items-center gap-1 rounded bg-amber-500/12 px-1.5 py-0.5 text-t1 text-amber-300"
                              >
                                <AlertTriangle className="size-3" />
                                {f}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-t1 text-muted-foreground">
                            命中 {row.matched_templates.length} 項條件
                          </span>
                        )}
                      </td>
                      <td className="px-3.5 py-2.5 text-right font-sans">
                        <div className="inline-flex items-center gap-1">
                          <V2Tooltip label="開啟專業圖表" side="top">
                            <Link
                              to="/pro-chart"
                              aria-label="開啟專業圖表"
                              className="grid size-7 place-items-center rounded-md border border-white/[0.10] text-foreground/85 hover:bg-white/[0.06] transition-colors"
                            >
                              <CandlestickChart className="size-3.5" />
                            </Link>
                          </V2Tooltip>
                          <V2Tooltip label="開啟 SMC 與計畫審查" side="top">
                            <Link
                              to="/ai-lab"
                              aria-label="開啟 SMC 與計畫審查"
                              className="grid size-7 place-items-center rounded-md border border-primary/35 bg-primary/10 text-primary hover:bg-primary/20 transition-colors"
                            >
                              <Sparkles className="size-3.5" />
                            </Link>
                          </V2Tooltip>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {!loading && sortedRows.length === 0 && (
                    <tr>
                      <td colSpan={9} className="px-4 py-8 text-center text-t3 text-muted-foreground">
                        目前沒有符合此條件範本的幣種，請切換其他專家範本檢視。
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </div>
    </AppShell>
  );
}
