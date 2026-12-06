import { useMemo } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRightLeft,
  BarChart3,
  Globe,
  RefreshCw,
  TrendingUp,
} from "lucide-react";
import type {
  LiveHyperliquidResponse,
  LiveMacroResponse,
  LiveOptionsResponse,
  LiveUsStocksResponse,
} from "@/adapters/pro-analytics-adapter";
import { cn } from "@/lib/utils";

function fmtSigned(v: number | null | undefined, digits = 2, suffix = "") {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const sign = v > 0 ? "+" : "";
  return `${sign}${v.toFixed(digits)}${suffix}`;
}

function fmtUsd(v: number | null | undefined) {
  if (v === null || v === undefined || !Number.isFinite(v) || v === 0) return "—";
  const abs = Math.abs(v);
  const sign = v < 0 ? "-" : "";
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(1)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(0)}K`;
  return `${sign}$${abs.toFixed(0)}`;
}

function fmtPrice(v: number | null | undefined) {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  if (v >= 1000) return v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  if (v >= 10) return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
  return v.toFixed(4);
}

function fmtFetched(iso?: string) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleTimeString("zh-TW", { hour12: false });
  } catch {
    return iso;
  }
}

function StatusBanner({
  status,
  errors,
  fetchedAt,
  sourceLabel,
  loading,
  onRefresh,
  extra,
}: {
  status?: "ok" | "partial" | "degraded";
  errors?: string[];
  fetchedAt?: string;
  sourceLabel: string;
  loading: boolean;
  onRefresh: () => void;
  extra?: React.ReactNode;
}) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-t1 text-muted-foreground num">
          <span
            className={cn(
              "size-1.5 rounded-full shrink-0",
              loading
                ? "bg-muted-foreground/60"
                : status === "ok"
                ? "bg-emerald-400"
                : status === "partial"
                ? "bg-amber-400"
                : "bg-rose-400"
            )}
          />
          <span className="font-sans text-foreground/85">{sourceLabel}</span>
          <span>· 更新 {fmtFetched(fetchedAt)}</span>
        </div>
        <div className="flex items-center gap-2">
          {extra}
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.04] px-2.5 text-t1 text-foreground/90 hover:bg-white/[0.08] disabled:opacity-50 cursor-pointer"
          >
            <RefreshCw className={cn("size-3", loading && "animate-spin")} />
            <span>立即刷新</span>
          </button>
        </div>
      </div>

      {errors && errors.length > 0 && (
        <div className="panel flex items-start gap-2 border-amber-500/35 bg-amber-500/[0.06] px-3.5 py-2 text-t1 text-amber-200">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-400" />
          <span className="num break-all">部分公開端點異常（已誠實降級）：{errors.join(" · ")}</span>
        </div>
      )}
    </div>
  );
}

// ============================================================================
// 1. 全球宏觀流動性 (FRED) + CFTC CME BTC COT
// ============================================================================

export function MacroLiquidityPanel({
  data,
  loading,
  error,
  onRefresh,
}: {
  data: LiveMacroResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}) {
  const nlSeries = data?.liquidity.series ?? [];
  const cotSeries = data?.cftc_btc_cot.series ?? [];

  const nlPath = useMemo(() => {
    if (nlSeries.length < 2) return null;
    const vals = nlSeries.map((d) => d.net_liquidity_b);
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    const span = Math.max(max - min, 1);
    const w = 640;
    const h = 170;
    const padX = 12;
    const padY = 14;
    const pts = nlSeries.map((d, i) => {
      const x = padX + (i / (nlSeries.length - 1)) * (w - padX * 2);
      const y = h - padY - ((d.net_liquidity_b - min) / span) * (h - padY * 2);
      return { x, y, date: d.date, val: d.net_liquidity_b };
    });
    const line = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    const area = `${line} L${pts[pts.length - 1].x.toFixed(1)},${(h - padY).toFixed(1)} L${pts[0].x.toFixed(1)},${(h - padY).toFixed(1)} Z`;
    return { w, h, min, max, line, area, first: pts[0], last: pts[pts.length - 1] };
  }, [nlSeries]);

  const cotPath = useMemo(() => {
    if (cotSeries.length < 2) return null;
    const allVals = cotSeries.flatMap((d) => [d.asset_mgr_net, d.lev_money_net, 0]);
    const min = Math.min(...allVals);
    const max = Math.max(...allVals);
    const span = Math.max(max - min, 1);
    const w = 640;
    const h = 160;
    const padX = 12;
    const padY = 14;
    const yOf = (v: number) => h - padY - ((v - min) / span) * (h - padY * 2);
    const amLine = cotSeries
      .map((d, i) => {
        const x = padX + (i / (cotSeries.length - 1)) * (w - padX * 2);
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${yOf(d.asset_mgr_net).toFixed(1)}`;
      })
      .join(" ");
    const levLine = cotSeries
      .map((d, i) => {
        const x = padX + (i / (cotSeries.length - 1)) * (w - padX * 2);
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${yOf(d.lev_money_net).toFixed(1)}`;
      })
      .join(" ");
    return { w, h, min, max, zeroY: yOf(0), amLine, levLine, startDate: cotSeries[0].date, endDate: cotSeries[cotSeries.length - 1].date };
  }, [cotSeries]);

  if (error && !data) {
    return (
      <div className="panel border-rose-500/35 bg-rose-500/[0.07] p-4 text-t3 text-rose-300">
        載入宏觀流動性失敗：{error}
      </div>
    );
  }

  const regime = data?.regime;
  const liq = data?.liquidity;
  const rates = data?.rates;
  const cot = data?.cftc_btc_cot.summary;

  return (
    <div className="space-y-3">
      <StatusBanner
        status={data?.status}
        errors={data?.errors}
        fetchedAt={data?.fetched_at}
        sourceLabel="FRED 公開 CSV ＋ CFTC CME 比特幣期貨 TFF 週報（零金鑰唯讀）"
        loading={loading}
        onRefresh={onRefresh}
      />

      {loading && !data ? (
        <div className="panel p-8 text-center text-t3 text-muted-foreground">
          正在讀取 FRED 7 項流動性指標與 CFTC 156 週機構持倉…
        </div>
      ) : (
        <>
          {/* 頂部 KPI 髮絲帳本帶 */}
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-1 divide-y divide-white/[0.07] sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x">
              <div className="p-4">
                <div className="text-t1 text-muted-foreground">美元流動性體制評分 (0–100)</div>
                <div className="mt-1 flex items-baseline gap-2.5">
                  <span className="text-2xl font-bold num text-foreground">
                    {regime ? regime.score.toFixed(1) : "—"}
                  </span>
                  <span
                    className={cn(
                      "rounded-full px-2 py-0.5 text-t1 font-semibold",
                      (regime?.score ?? 50) >= 65
                        ? "bg-emerald-500/15 text-emerald-400"
                        : (regime?.score ?? 50) >= 40
                        ? "bg-primary/15 text-primary"
                        : "bg-rose-500/15 text-rose-400"
                    )}
                  >
                    {regime?.label ?? "—"}
                  </span>
                </div>
                <div className="mt-1 text-t1 text-muted-foreground">
                  依 4 因子歷史標準化常態分位加權
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">
                  Fed 淨流動性（WALCL − TGA − RRP）
                </div>
                <div className="mt-1 text-2xl font-bold num text-foreground">
                  {liq?.net_liquidity_b != null ? `$${liq.net_liquidity_b.toFixed(1)}B` : "—"}
                </div>
                <div className="mt-1 flex flex-wrap gap-2 text-t1 num text-muted-foreground">
                  <span className={(liq?.chg_1w_b ?? 0) >= 0 ? "text-up" : "text-down"}>
                    1W {fmtSigned(liq?.chg_1w_b, 1, "B")}
                  </span>
                  <span className={(liq?.chg_4w_b ?? 0) >= 0 ? "text-up" : "text-down"}>
                    4W {fmtSigned(liq?.chg_4w_b, 1, "B")}
                  </span>
                  <span className={(liq?.chg_13w_b ?? 0) >= 0 ? "text-up" : "text-down"}>
                    13W {fmtSigned(liq?.chg_13w_b, 1, "B")}
                  </span>
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">短期資金壓力 (SOFR − IORB)</div>
                <div className="mt-1 text-2xl font-bold num text-foreground">
                  {rates?.sofr_iorb_spread_bps != null
                    ? `${rates.sofr_iorb_spread_bps >= 0 ? "+" : ""}${rates.sofr_iorb_spread_bps.toFixed(1)} bps`
                    : "—"}
                </div>
                <div className="mt-1 text-t1 num text-muted-foreground">
                  SOFR {rates?.sofr != null ? `${rates.sofr.toFixed(2)}%` : "—"} · IORB{" "}
                  {rates?.iorb != null ? `${rates.iorb.toFixed(2)}%` : "—"}
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">長端美債殖利率 (10Y / 30Y)</div>
                <div className="mt-1 text-2xl font-bold num text-foreground">
                  {rates?.dgs10 != null ? `${rates.dgs10.toFixed(2)}%` : "—"}
                  <span className="ml-1.5 text-sm font-medium text-muted-foreground">
                    / {rates?.dgs30 != null ? `${rates.dgs30.toFixed(2)}%` : "—"}
                  </span>
                </div>
                <div className="mt-1 text-t1 num text-muted-foreground">
                  30Y−10Y 斜率 {fmtSigned(rates?.curve_30_10_bps, 0, " bps")} · {rates?.dgs10_date ?? "—"}
                </div>
              </div>
            </div>
          </section>

          {/* 中段：左 52 週淨流動性趨勢圖 ＋ 右 4 因子權重分解 */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <section className="panel p-4 space-y-3 xl:col-span-7">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                  <Globe className="size-4 text-primary" />
                  <span>Fed 淨流動性 52 週走勢（億美元 USD Billions）</span>
                </div>
                <div className="flex flex-wrap gap-3 text-t1 num text-muted-foreground">
                  <span>資產 {liq?.walcl_b != null ? `$${liq.walcl_b.toFixed(0)}B` : "—"}</span>
                  <span>TGA {liq?.tga_b != null ? `$${liq.tga_b.toFixed(0)}B` : "—"}</span>
                  <span>RRP {liq?.rrp_b != null ? `$${liq.rrp_b.toFixed(1)}B` : "—"}</span>
                </div>
              </div>

              {nlPath ? (
                <div className="w-full overflow-hidden">
                  <svg viewBox={`0 0 ${nlPath.w} ${nlPath.h}`} className="h-44 w-full">
                    <defs>
                      <linearGradient id="nlGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="var(--primary)" stopOpacity="0.28" />
                        <stop offset="100%" stopColor="var(--primary)" stopOpacity="0.01" />
                      </linearGradient>
                    </defs>
                    <line x1="12" y1="14" x2={nlPath.w - 12} y2="14" stroke="rgba(255,255,255,0.06)" strokeDasharray="3 3" />
                    <line x1="12" y1={nlPath.h / 2} x2={nlPath.w - 12} y2={nlPath.h / 2} stroke="rgba(255,255,255,0.06)" strokeDasharray="3 3" />
                    <line x1="12" y1={nlPath.h - 14} x2={nlPath.w - 12} y2={nlPath.h - 14} stroke="rgba(255,255,255,0.08)" />
                    <path d={nlPath.area} fill="url(#nlGrad)" />
                    <path d={nlPath.line} fill="none" stroke="var(--primary)" strokeWidth="2" />
                    <circle cx={nlPath.last.x} cy={nlPath.last.y} r="3.5" fill="var(--primary)" />
                  </svg>
                  <div className="mt-1 flex flex-wrap items-center justify-between gap-x-3 gap-y-0.5 text-t1 num text-muted-foreground">
                    <span className="whitespace-nowrap">{nlPath.first.date}（低點 ${nlPath.min.toFixed(0)}B）</span>
                    <span className="whitespace-nowrap">高點 ${nlPath.max.toFixed(0)}B · 最新 {nlPath.last.date}</span>
                  </div>
                </div>
              ) : (
                <div className="py-10 text-center text-t2 text-muted-foreground">暫無淨流動性歷史序列</div>
              )}
            </section>

            <section className="panel p-4 space-y-3 xl:col-span-5">
              <div className="flex items-center justify-between">
                <h2 className="text-t4 font-semibold text-foreground">4 因子流動性體制拆解</h2>
                <span className="text-t1 text-muted-foreground">分數越高越偏寬鬆</span>
              </div>
              <div className="divide-y divide-white/[0.06]">
                {(regime?.factors ?? []).map((f) => (
                  <div key={f.id} className="py-2.5 first:pt-0 last:pb-0 space-y-1.5">
                    <div className="flex items-center justify-between gap-2 text-t2">
                      <span className="font-medium text-foreground">{f.name}</span>
                      <div className="flex items-center gap-2 num">
                        <span className="text-muted-foreground">{f.value}</span>
                        <span className="font-semibold text-primary">{f.score.toFixed(1)}</span>
                      </div>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.07]">
                      <div
                        className={cn(
                          "h-full rounded-full",
                          f.score >= 60 ? "bg-emerald-400" : f.score >= 35 ? "bg-primary" : "bg-rose-400"
                        )}
                        style={{ width: `${Math.max(2, Math.min(100, f.score))}%` }}
                      />
                    </div>
                    <div className="flex items-center justify-between text-t1 text-muted-foreground">
                      <span>{f.note}</span>
                      <span className="num shrink-0 ml-2">權重 {(f.weight * 100).toFixed(0)}%</span>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </div>

          {/* 下段：CFTC CME 比特幣期貨 COT（機構 vs 槓桿基金） */}
          <section className="panel p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] pb-2.5">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <Activity className="size-4 text-primary" />
                <span>CFTC CME 比特幣期貨籌碼週報（每口 = 5 BTC）</span>
              </div>
              {cot && (
                <span className="text-t1 num text-muted-foreground">
                  報告日 {cot.report_date} · 總未平倉 {cot.open_interest.toLocaleString()} 口（約{" "}
                  {cot.open_interest_btc.toLocaleString()} BTC）· 樣本 {cot.history_weeks} 週
                </span>
              )}
            </div>

            {cot ? (
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                <div className="space-y-3 xl:col-span-5">
                  <div className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07]">
                    <div className="p-3 space-y-1.5">
                      <div className="flex items-center justify-between text-t2">
                        <span className="font-semibold text-emerald-400">資產管理機構 (Asset Manager)</span>
                        <span className="num font-bold text-foreground">
                          {cot.asset_mgr_net >= 0 ? "+" : ""}
                          {cot.asset_mgr_net.toLocaleString()} 口
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-t1 num text-muted-foreground">
                        <span>週變動 {cot.asset_mgr_wow >= 0 ? "+" : ""}{cot.asset_mgr_wow.toLocaleString()} 口</span>
                        <span>3 年分位 {cot.asset_mgr_percentile.toFixed(1)}%</span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.07]">
                        <div
                          className="h-full rounded-full bg-emerald-400"
                          style={{ width: `${Math.max(2, Math.min(100, cot.asset_mgr_percentile))}%` }}
                        />
                      </div>
                    </div>

                    <div className="p-3 space-y-1.5">
                      <div className="flex items-center justify-between text-t2">
                        <span className="font-semibold text-amber-300">槓桿基金 (Leveraged Money)</span>
                        <span className="num font-bold text-foreground">
                          {cot.lev_money_net >= 0 ? "+" : ""}
                          {cot.lev_money_net.toLocaleString()} 口
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-t1 num text-muted-foreground">
                        <span>週變動 {cot.lev_money_wow >= 0 ? "+" : ""}{cot.lev_money_wow.toLocaleString()} 口</span>
                        <span>3 年分位 {cot.lev_money_percentile.toFixed(1)}%</span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.07]">
                        <div
                          className="h-full rounded-full bg-amber-300"
                          style={{ width: `${Math.max(2, Math.min(100, cot.lev_money_percentile))}%` }}
                        />
                      </div>
                    </div>
                  </div>
                  <p className="text-t1 text-muted-foreground leading-relaxed">
                    註：資產管理機構多代表現貨 ETF 與長線配置資金；槓桿基金空單多對應基差套利對沖，兩者方向背離與歷史極端分位常反映期現套利擁擠度。
                  </p>
                </div>

                <div className="xl:col-span-7">
                  {cotPath && (
                    <div>
                      <div className="mb-1 flex items-center justify-between text-t1 text-muted-foreground">
                        <span>近 26 週淨持倉走勢（口數）</span>
                        <div className="flex items-center gap-3">
                          <span className="inline-flex items-center gap-1 text-emerald-400">
                            <span className="size-2 rounded-full bg-emerald-400" />
                            資產管理
                          </span>
                          <span className="inline-flex items-center gap-1 text-amber-300">
                            <span className="size-2 rounded-full bg-amber-300" />
                            槓桿基金
                          </span>
                        </div>
                      </div>
                      <svg viewBox={`0 0 ${cotPath.w} ${cotPath.h}`} className="h-40 w-full">
                        <line
                          x1="12"
                          y1={cotPath.zeroY}
                          x2={cotPath.w - 12}
                          y2={cotPath.zeroY}
                          stroke="rgba(255,255,255,0.18)"
                          strokeDasharray="4 4"
                        />
                        <path d={cotPath.amLine} fill="none" stroke="#34d399" strokeWidth="2" />
                        <path d={cotPath.levLine} fill="none" stroke="#fcd34d" strokeWidth="2" />
                      </svg>
                      <div className="flex items-center justify-between text-t1 num text-muted-foreground">
                        <span>{cotPath.startDate}</span>
                        <span>區間 {cotPath.min.toLocaleString()} 至 {cotPath.max.toLocaleString()} 口</span>
                        <span>{cotPath.endDate}</span>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="py-6 text-center text-t2 text-muted-foreground">暫無 CFTC CME BTC 週報資料</div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

// ============================================================================
// 2. 加密期權 GEX & Max Pain (Deribit + OKX OI)
// ============================================================================

export function OptionsGexPanel({
  currency,
  onCurrencyChange,
  data,
  loading,
  error,
  onRefresh,
}: {
  currency: "BTC" | "ETH";
  onCurrencyChange: (c: "BTC" | "ETH") => void;
  data: LiveOptionsResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}) {
  if (error && !data) {
    return (
      <div className="panel border-rose-500/35 bg-rose-500/[0.07] p-4 text-t3 text-rose-300">
        載入期權 GEX 失敗：{error}
      </div>
    );
  }

  const s = data?.summary;
  const gexRows = data?.gex_by_strike ?? [];
  const maxAbsGex = Math.max(
    0.1,
    ...gexRows.map((r) => Math.max(Math.abs(r.call_gex_m), Math.abs(r.put_gex_m), Math.abs(r.net_gex_m)))
  );

  return (
    <div className="space-y-3">
      <StatusBanner
        status={data?.status}
        errors={data?.errors}
        fetchedAt={data?.fetched_at}
        sourceLabel="Deribit 公開期權簿 ＋ OKX 期權未平倉參考（Black-Scholes Gamma）"
        loading={loading}
        onRefresh={onRefresh}
        extra={
          <div className="inline-flex h-7 items-center rounded-full border border-white/[0.10] bg-white/[0.04] p-0.5">
            {(["BTC", "ETH"] as const).map((cur) => (
              <button
                key={cur}
                type="button"
                onClick={() => onCurrencyChange(cur)}
                className={cn(
                  "h-full rounded-full px-2.5 text-t1 font-semibold cursor-pointer num",
                  currency === cur
                    ? "bg-primary/20 text-primary"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                {cur}
              </button>
            ))}
          </div>
        }
      />

      {loading && !data ? (
        <div className="panel p-8 text-center text-t3 text-muted-foreground">
          正在即時計算 {currency} 期權全合約 Gamma 敞口與 Max Pain…
        </div>
      ) : (
        <>
          {/* 頂部 KPI 帶 */}
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-1 divide-y divide-white/[0.07] sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x">
              <div className="p-4">
                <div className="text-t1 text-muted-foreground">淨 Gamma 敞口 (Net GEX · 近 4 到期)</div>
                <div className="mt-1 flex items-baseline gap-2">
                  <span
                    className={cn(
                      "text-2xl font-bold num",
                      (s?.net_gex_m ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                    )}
                  >
                    {s?.net_gex_m != null ? `${s.net_gex_m >= 0 ? "+" : ""}${s.net_gex_m.toFixed(2)}M` : "—"}
                  </span>
                  <span className="text-t1 text-muted-foreground">USD / 1%</span>
                </div>
                <div className="mt-1 text-t1 text-muted-foreground leading-snug">
                  {s?.regime_zh ?? "—"}
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">Call Wall / Put Wall / Flip</div>
                <div className="mt-1 text-base font-bold num text-foreground">
                  <span className="text-emerald-400">{fmtPrice(s?.call_wall)}</span>
                  <span className="mx-1.5 text-muted-foreground">/</span>
                  <span className="text-rose-400">{fmtPrice(s?.put_wall)}</span>
                </div>
                <div className="mt-1 text-t1 num text-muted-foreground">
                  現價 {fmtPrice(data?.spot_price)} · Gamma Flip{" "}
                  {s?.gamma_flip != null ? fmtPrice(s.gamma_flip) : "視窗內無翻轉"}
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">
                  最近到期 Max Pain（{s?.nearest_expiry ?? "—"}）
                </div>
                <div className="mt-1 text-2xl font-bold num text-primary">
                  {fmtPrice(s?.nearest_max_pain)}
                </div>
                <div className="mt-1 text-t1 num text-muted-foreground">
                  ATM 隱波 {s?.atm_iv_pct != null ? `${s.atm_iv_pct.toFixed(1)}%` : "—"} · 全市場 PCR{" "}
                  {s?.pcr != null ? s.pcr.toFixed(2) : "—"}
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">期權未平倉規模</div>
                <div className="mt-1 text-2xl font-bold num text-foreground">
                  {fmtUsd(s?.total_oi_usd)}
                </div>
                <div className="mt-1 text-t1 num text-muted-foreground">
                  Deribit {s?.contracts_count ?? 0} 檔 · OKX 參考 OI{" "}
                  {s?.okx_reference_oi_coin != null
                    ? `${Math.round(s.okx_reference_oi_coin).toLocaleString()} ${currency}`
                    : "—"}
                </div>
              </div>
            </div>
          </section>

          {/* 履約價 GEX 雙向分佈條圖 */}
          <section className="panel p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <BarChart3 className="size-4 text-primary" />
                <span>各履約價 Gamma 敞口分佈（左：Put GEX 負敞口 ｜ 右：Call GEX 正敞口）</span>
              </div>
              <span className="text-t1 num text-muted-foreground">
                視窗到期日：{(s?.gex_window_expiries ?? []).join(" · ") || "—"}
              </span>
            </div>

            <div className="max-h-[420px] overflow-y-auto custom-scrollbar divide-y divide-white/[0.05]">
              {gexRows.map((row) => {
                const isCallWall = s?.call_wall === row.strike;
                const isPutWall = s?.put_wall === row.strike;
                const isMaxPain = s?.nearest_max_pain === row.strike;
                const putPct = Math.min(100, (Math.abs(row.put_gex_m) / maxAbsGex) * 100);
                const callPct = Math.min(100, (Math.abs(row.call_gex_m) / maxAbsGex) * 100);
                return (
                  <div
                    key={row.strike}
                    className={cn(
                      "grid grid-cols-12 items-center gap-2 py-1.5 px-1 text-t2 num",
                      (isCallWall || isPutWall || isMaxPain) && "bg-white/[0.03]"
                    )}
                  >
                    <div className="col-span-3 sm:col-span-2 flex items-center gap-1.5">
                      <span className="font-semibold text-foreground">{fmtPrice(row.strike)}</span>
                      {isCallWall && (
                        <span className="rounded bg-emerald-500/15 px-1 text-t1 text-emerald-300 font-sans">CW</span>
                      )}
                      {isPutWall && (
                        <span className="rounded bg-rose-500/15 px-1 text-t1 text-rose-300 font-sans">PW</span>
                      )}
                      {isMaxPain && (
                        <span className="rounded bg-primary/18 px-1 text-t1 text-primary font-sans">MP</span>
                      )}
                    </div>

                    <div className="col-span-4 flex items-center justify-end gap-2">
                      <span className="text-t1 text-rose-400">{row.put_gex_m.toFixed(2)}M</span>
                      <div className="relative h-2.5 w-full max-w-[170px] overflow-hidden rounded-full bg-white/[0.06]">
                        <div
                          className="absolute inset-y-0 right-0 rounded-full bg-rose-400/80"
                          style={{ width: `${putPct}%` }}
                        />
                      </div>
                    </div>

                    <div className="col-span-4 flex items-center gap-2">
                      <div className="relative h-2.5 w-full max-w-[170px] overflow-hidden rounded-full bg-white/[0.06]">
                        <div
                          className="absolute inset-y-0 left-0 rounded-full bg-emerald-400/80"
                          style={{ width: `${callPct}%` }}
                        />
                      </div>
                      <span className="text-t1 text-emerald-400">+{row.call_gex_m.toFixed(2)}M</span>
                    </div>

                    <div
                      className={cn(
                        "hidden sm:block sm:col-span-2 text-right font-medium",
                        row.net_gex_m >= 0 ? "text-emerald-300" : "text-rose-300"
                      )}
                    >
                      淨 {row.net_gex_m >= 0 ? "+" : ""}
                      {row.net_gex_m.toFixed(2)}M
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          {/* 近 6 到期日 Max Pain 結構表 */}
          <section className="panel overflow-hidden">
            <div className="border-b border-white/[0.07] px-4 py-2.5 text-t4 font-semibold text-foreground">
              近期到期日結構與最大痛點 (Max Pain)
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-t2 [&_th]:whitespace-nowrap [&_td]:whitespace-nowrap">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-t1 text-muted-foreground">
                    <th className="px-3.5 py-2 font-medium">到期代碼</th>
                    <th className="px-3.5 py-2 font-medium text-right">DTE (天)</th>
                    <th className="px-3.5 py-2 font-medium text-right">Call OI</th>
                    <th className="px-3.5 py-2 font-medium text-right">Put OI</th>
                    <th className="px-3.5 py-2 font-medium text-right">PCR</th>
                    <th className="px-3.5 py-2 font-medium text-right">名義 OI</th>
                    <th className="px-3.5 py-2 font-medium text-right">Max Pain</th>
                    <th className="px-3.5 py-2 font-medium text-right">相較現價</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06] num">
                  {(data?.expiries ?? []).map((ex) => (
                    <tr key={ex.expiry} className="hover:bg-white/[0.03]">
                      <td className="px-3.5 py-2">
                        <span className="font-semibold text-foreground">{ex.expiry}</span>
                        <span className="ml-1.5 text-t1 text-muted-foreground whitespace-nowrap">{ex.expiry_date}</span>
                        {ex.in_gex_window && (
                          <span className="ml-1.5 rounded bg-primary/15 px-1.5 py-0.5 text-t1 text-primary font-sans">
                            GEX
                          </span>
                        )}
                      </td>
                      <td className="px-3.5 py-2 text-right text-muted-foreground">{ex.dte.toFixed(1)}</td>
                      <td className="px-3.5 py-2 text-right text-emerald-400">{ex.call_oi.toLocaleString()}</td>
                      <td className="px-3.5 py-2 text-right text-rose-400">{ex.put_oi.toLocaleString()}</td>
                      <td className="px-3.5 py-2 text-right text-foreground">{ex.pcr.toFixed(3)}</td>
                      <td className="px-3.5 py-2 text-right text-foreground/90">{fmtUsd(ex.total_oi_usd)}</td>
                      <td className="px-3.5 py-2 text-right font-semibold text-primary">{fmtPrice(ex.max_pain)}</td>
                      <td
                        className={cn(
                          "px-3.5 py-2 text-right font-medium",
                          ex.max_pain_dist_pct >= 0 ? "text-up" : "text-down"
                        )}
                      >
                        {fmtSigned(ex.max_pain_dist_pct, 2, "%")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {data?.methodology && (
              <div className="border-t border-white/[0.07] px-4 py-2 text-t1 text-muted-foreground">
                {data.methodology}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

// ============================================================================
// 3. Hyperliquid 鏈上永續 ＋ OKX vs Hyperliquid 跨所費率套利
// ============================================================================

export function HyperliquidArbPanel({
  data,
  loading,
  error,
  onRefresh,
}: {
  data: LiveHyperliquidResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}) {
  if (error && !data) {
    return (
      <div className="panel border-rose-500/35 bg-rose-500/[0.07] p-4 text-t3 text-rose-300">
        載入 Hyperliquid 資料失敗：{error}
      </div>
    );
  }

  const s = data?.summary;

  return (
    <div className="space-y-3">
      <StatusBanner
        status={data?.status}
        errors={data?.errors}
        fetchedAt={data?.fetched_at}
        sourceLabel="Hyperliquid 鏈上公開 metaAndAssetCtxs ＋ OKX 即時費率對照"
        loading={loading}
        onRefresh={onRefresh}
      />

      {loading && !data ? (
        <div className="panel p-8 text-center text-t3 text-muted-foreground">
          正在同步 Hyperliquid 235 檔永續合約與 OKX 跨所資金費率差…
        </div>
      ) : (
        <>
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-1 divide-y divide-white/[0.07] sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x">
              <div className="p-4">
                <div className="text-t1 text-muted-foreground">鏈上永續總未平倉 (單邊口徑)</div>
                <div className="mt-1 text-2xl font-bold num text-foreground">{fmtUsd(s?.total_oi_usd)}</div>
                <div className="mt-1 text-t1 num text-muted-foreground">
                  雙邊合計口徑 {fmtUsd(s?.total_oi_double_sided_usd)}
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">24H 鏈上永續成交額</div>
                <div className="mt-1 text-2xl font-bold num text-foreground">{fmtUsd(s?.total_vol_24h_usd)}</div>
                <div className="mt-1 text-t1 num text-muted-foreground">
                  已上線 {s?.listed_perps ?? 0} 檔合約
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">Top 30 合約平均年化費率</div>
                <div
                  className={cn(
                    "mt-1 text-2xl font-bold num",
                    (s?.top30_avg_apr_pct ?? 0) >= 0 ? "text-amber-300" : "text-emerald-400"
                  )}
                >
                  {fmtSigned(s?.top30_avg_apr_pct, 2, "%")}
                </div>
                <div className="mt-1 text-t1 text-muted-foreground">
                  正費率偏多擁擠 / 負費率空頭付費
                </div>
              </div>

              <div className="p-4">
                <div className="text-t1 text-muted-foreground">全市場資金費率分布</div>
                <div className="mt-1 text-2xl font-bold num text-foreground">
                  <span className="text-amber-300">{s?.positive_funding_count ?? 0}</span>
                  <span className="mx-1.5 text-muted-foreground">/</span>
                  <span className="text-emerald-400">{s?.negative_funding_count ?? 0}</span>
                </div>
                <div className="mt-1 text-t1 text-muted-foreground">正費率檔數 / 負費率檔數</div>
              </div>
            </div>
          </section>

          {/* OKX vs Hyperliquid 跨所資金費率套利排行 */}
          <section className="panel overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] px-4 py-3">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <ArrowRightLeft className="size-4 text-primary" />
                <span>OKX vs Hyperliquid 跨所資金費率套利排行（核心 10 檔）</span>
              </div>
              <span className="text-t1 text-muted-foreground">僅供研究參考，實務須計入雙邊手續費與滑價</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-t2 [&_th]:whitespace-nowrap [&_td]:whitespace-nowrap">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-t1 text-muted-foreground">
                    <th className="px-3.5 py-2 font-medium">幣種</th>
                    <th className="px-3.5 py-2 font-medium">套利方向</th>
                    <th className="px-3.5 py-2 font-medium text-right">年化費率差</th>
                    <th className="px-3.5 py-2 font-medium text-right">OKX 年化</th>
                    <th className="px-3.5 py-2 font-medium text-right">HL 年化</th>
                    <th className="px-3.5 py-2 font-medium text-right">HL−OKX 價差</th>
                    <th className="px-3.5 py-2 font-medium text-right">OKX / HL OI</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06] num">
                  {(data?.cross_exchange_arb ?? []).map((r) => (
                    <tr key={r.base} className="hover:bg-white/[0.03]">
                      <td className="px-3.5 py-2 font-semibold text-foreground">{r.base}</td>
                      <td className="px-3.5 py-2 font-sans text-foreground/90">{r.direction}</td>
                      <td className="px-3.5 py-2 text-right font-bold text-primary">
                        +{r.spread_apr_pct.toFixed(2)}%
                      </td>
                      <td className="px-3.5 py-2 text-right text-foreground/85">{fmtSigned(r.okx_apr_pct, 2, "%")}</td>
                      <td className="px-3.5 py-2 text-right text-foreground/85">{fmtSigned(r.hl_apr_pct, 2, "%")}</td>
                      <td className="px-3.5 py-2 text-right text-muted-foreground">
                        {fmtSigned(r.price_basis_bps, 1, " bps")}
                      </td>
                      <td className="px-3.5 py-2 text-right text-t1 text-muted-foreground">
                        {fmtUsd(r.okx_oi_usd)} / {fmtUsd(r.hl_oi_usd)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Hyperliquid Top 20 OI 永續市場 */}
          <section className="panel overflow-hidden">
            <div className="border-b border-white/[0.07] px-4 py-2.5 text-t4 font-semibold text-foreground">
              Hyperliquid 鏈上OI 前 20 大永續合約
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-t2 [&_th]:whitespace-nowrap [&_td]:whitespace-nowrap">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-t1 text-muted-foreground">
                    <th className="px-3.5 py-2 font-medium">#</th>
                    <th className="px-3.5 py-2 font-medium">合約</th>
                    <th className="px-3.5 py-2 font-medium text-right">標記價</th>
                    <th className="px-3.5 py-2 font-medium text-right">24h 漲跌幅</th>
                    <th className="px-3.5 py-2 font-medium text-right">單邊 OI</th>
                    <th className="px-3.5 py-2 font-medium text-right">24h 成交額</th>
                    <th className="px-3.5 py-2 font-medium text-right">1H 費率 / 年化</th>
                    <th className="px-3.5 py-2 font-medium text-right">溢價</th>
                    <th className="px-3.5 py-2 font-medium text-right">最大槓桿</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06] num">
                  {(data?.top_markets ?? []).map((m, idx) => (
                    <tr key={m.coin} className="hover:bg-white/[0.03]">
                      <td className="px-3.5 py-2 text-muted-foreground">{idx + 1}</td>
                      <td className="px-3.5 py-2 font-semibold text-foreground">{m.coin}</td>
                      <td className="px-3.5 py-2 text-right text-foreground">{fmtPrice(m.mark_px)}</td>
                      <td className={cn("px-3.5 py-2 text-right font-semibold", m.change_24h_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtSigned(m.change_24h_pct, 2, "%")}
                      </td>
                      <td className="px-3.5 py-2 text-right font-medium text-foreground">{fmtUsd(m.oi_usd)}</td>
                      <td className="px-3.5 py-2 text-right text-muted-foreground">{fmtUsd(m.vol_24h_usd)}</td>
                      <td className="px-3.5 py-2 text-right">
                        <span className={m.funding_apr_pct < 0 ? "text-emerald-400 font-semibold" : "text-foreground"}>
                          {fmtSigned(m.funding_1h_pct, 4, "%")}
                        </span>
                        <span className="ml-1.5 text-t1 text-muted-foreground">
                          ({fmtSigned(m.funding_apr_pct, 1, "%")})
                        </span>
                      </td>
                      <td className="px-3.5 py-2 text-right text-muted-foreground">
                        {fmtSigned(m.premium_pct, 3, "%")}
                      </td>
                      <td className="px-3.5 py-2 text-right text-muted-foreground">{m.max_leverage}x</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {s?.oi_note && (
              <div className="border-t border-white/[0.07] px-4 py-2 text-t1 text-muted-foreground">
                {s.oi_note}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

// ============================================================================
// 4. 美股大盤、加密概念股與 11 大板塊 RRG 相對輪動
// ============================================================================

const QUADRANT_COLOR: Record<string, string> = {
  leading: "#34d399",
  weakening: "#fbbf24",
  improving: "#60a5fa",
  lagging: "#f87171",
};

export function UsStocksRotationPanel({
  data,
  loading,
  error,
  onRefresh,
}: {
  data: LiveUsStocksResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}) {
  const sectors = data?.sector_rotation ?? [];

  const rrgPlot = useMemo(() => {
    if (!sectors.length) return null;
    const xs = sectors.map((s) => s.rs_ratio);
    const ys = sectors.map((s) => s.rs_momentum);
    const maxDx = Math.max(4, ...xs.map((v) => Math.abs(v - 100))) * 1.15;
    const maxDy = Math.max(2.5, ...ys.map((v) => Math.abs(v - 100))) * 1.2;
    const w = 460;
    const h = 300;
    const pad = 28;
    const xOf = (v: number) => pad + ((v - (100 - maxDx)) / (2 * maxDx)) * (w - pad * 2);
    const yOf = (v: number) => h - pad - ((v - (100 - maxDy)) / (2 * maxDy)) * (h - pad * 2);
    return {
      w,
      h,
      pad,
      cx: xOf(100),
      cy: yOf(100),
      points: sectors.map((s) => ({
        ...s,
        px: xOf(s.rs_ratio),
        py: yOf(s.rs_momentum),
      })),
    };
  }, [sectors]);

  if (error && !data) {
    return (
      <div className="panel border-rose-500/35 bg-rose-500/[0.07] p-4 text-t3 text-rose-300">
        載入美股與板塊輪動失敗：{error}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <StatusBanner
        status={data?.status}
        errors={data?.errors}
        fetchedAt={data?.fetched_at}
        sourceLabel="Yahoo Finance 公開圖表端點（4 大指數 ＋ 7 檔加密概念股 ＋ 11 大板塊 RRG）"
        loading={loading}
        onRefresh={onRefresh}
      />

      {loading && !data ? (
        <div className="panel p-8 text-center text-t3 text-muted-foreground">
          正在即時抓取美股四大指數、加密股與 11 大板塊相對 SPY 輪動…
        </div>
      ) : (
        <>
          {/* 四大美股指數髮絲帶 */}
          <section className="panel overflow-hidden">
            <div className="grid grid-cols-1 divide-y divide-white/[0.07] sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x">
              {(data?.indices ?? []).map((idx) => (
                <div key={idx.symbol} className="p-4">
                  <div className="flex items-center justify-between gap-2 text-t1 text-muted-foreground">
                    <span className="truncate">{idx.name}</span>
                    <span className="num">{idx.symbol}</span>
                  </div>
                  <div className="mt-1 flex items-baseline gap-2 num">
                    <span className="text-xl font-bold text-foreground">{fmtPrice(idx.price)}</span>
                    <span
                      className={cn(
                        "text-t2 font-semibold",
                        idx.change_1d_pct >= 0 ? "text-up" : "text-down"
                      )}
                    >
                      {fmtSigned(idx.change_1d_pct, 2, "%")}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-2 text-t1 num text-muted-foreground">
                    <span>5D {fmtSigned(idx.change_5d_pct, 1, "%")}</span>
                    <span>20D {fmtSigned(idx.change_20d_pct, 1, "%")}</span>
                    <span>相較 52 週高點 {fmtSigned(idx.from_52w_high_pct, 1, "%")}</span>
                  </div>
                </div>
              ))}
            </div>
          </section>

          {/* 11 大板塊 RRG 四象限圖 ＋ 排序明細表 */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <section className="panel p-4 space-y-2.5 xl:col-span-5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                  <TrendingUp className="size-4 text-primary" />
                  <span>美股 11 大板塊 RRG 四象限（基準：SPY）</span>
                </div>
              </div>

              {rrgPlot && (
                <div className="w-full overflow-hidden">
                  <svg viewBox={`0 0 ${rrgPlot.w} ${rrgPlot.h}`} className="h-[300px] w-full rounded-lg bg-black/30">
                    {/* 四象限微弱背景 */}
                    <rect
                      x={rrgPlot.cx}
                      y={rrgPlot.pad}
                      width={rrgPlot.w - rrgPlot.pad - rrgPlot.cx}
                      height={rrgPlot.cy - rrgPlot.pad}
                      fill="rgba(52,211,153,0.06)"
                    />
                    <rect
                      x={rrgPlot.cx}
                      y={rrgPlot.cy}
                      width={rrgPlot.w - rrgPlot.pad - rrgPlot.cx}
                      height={rrgPlot.h - rrgPlot.pad - rrgPlot.cy}
                      fill="rgba(251,191,36,0.05)"
                    />
                    <rect
                      x={rrgPlot.pad}
                      y={rrgPlot.pad}
                      width={rrgPlot.cx - rrgPlot.pad}
                      height={rrgPlot.cy - rrgPlot.pad}
                      fill="rgba(96,165,250,0.05)"
                    />
                    <rect
                      x={rrgPlot.pad}
                      y={rrgPlot.cy}
                      width={rrgPlot.cx - rrgPlot.pad}
                      height={rrgPlot.h - rrgPlot.pad - rrgPlot.cy}
                      fill="rgba(248,113,113,0.06)"
                    />

                    {/* 100 基準十字軸 */}
                    <line x1={rrgPlot.pad} y1={rrgPlot.cy} x2={rrgPlot.w - rrgPlot.pad} y2={rrgPlot.cy} stroke="rgba(255,255,255,0.22)" strokeDasharray="4 4" />
                    <line x1={rrgPlot.cx} y1={rrgPlot.pad} x2={rrgPlot.cx} y2={rrgPlot.h - rrgPlot.pad} stroke="rgba(255,255,255,0.22)" strokeDasharray="4 4" />

                    {/* 四象限角標 */}
                    <text x={rrgPlot.w - rrgPlot.pad - 6} y={rrgPlot.pad + 14} textAnchor="end" fill="#34d399" fontSize="11" fontWeight="600">
                      領先 Leading
                    </text>
                    <text x={rrgPlot.pad + 6} y={rrgPlot.pad + 14} textAnchor="start" fill="#60a5fa" fontSize="11" fontWeight="600">
                      改善 Improving
                    </text>
                    <text x={rrgPlot.w - rrgPlot.pad - 6} y={rrgPlot.h - rrgPlot.pad - 6} textAnchor="end" fill="#fbbf24" fontSize="11" fontWeight="600">
                      轉弱 Weakening
                    </text>
                    <text x={rrgPlot.pad + 6} y={rrgPlot.h - rrgPlot.pad - 6} textAnchor="start" fill="#f87171" fontSize="11" fontWeight="600">
                      落後 Lagging
                    </text>

                    {/* 11 板塊節點 */}
                    {rrgPlot.points.map((pt) => {
                      const col = QUADRANT_COLOR[pt.quadrant] ?? "#f08a3e";
                      return (
                        <g key={pt.symbol}>
                          <circle cx={pt.px} cy={pt.py} r="5" fill={col} fillOpacity="0.9" stroke="#000" strokeWidth="1" />
                          <text
                            x={pt.px}
                            y={pt.py - 8}
                            textAnchor="middle"
                            fill="#f2f2f2"
                            fontSize="10"
                            fontFamily="var(--font-mono)"
                          >
                            {pt.symbol}
                          </text>
                        </g>
                      );
                    })}
                  </svg>
                  <div className="mt-1.5 flex items-center justify-between text-t1 text-muted-foreground">
                    <span>橫軸：RS-Ratio（相對強度）</span>
                    <span>縱軸：RS-Momentum（10 日動能）</span>
                  </div>
                </div>
              )}
              {data?.methodology && (
                <p className="text-t1 text-muted-foreground leading-relaxed">{data.methodology}</p>
              )}
            </section>

            <section className="panel overflow-hidden xl:col-span-7">
              <div className="border-b border-white/[0.07] px-4 py-2.5 text-t4 font-semibold text-foreground">
                11 大板塊相對強弱排序
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-t2 whitespace-nowrap">
                  <thead>
                    <tr className="border-b border-white/[0.08] bg-white/[0.02] text-t1 text-muted-foreground">
                      <th className="px-3 py-2 font-medium">板塊 ETF</th>
                      <th className="px-3 py-2 font-medium text-right">最新價</th>
                      <th className="px-3 py-2 font-medium text-right">1D</th>
                      <th className="px-3 py-2 font-medium text-right">20D</th>
                      <th className="px-3 py-2 font-medium text-right">RS-Ratio</th>
                      <th className="px-3 py-2 font-medium text-right">RS-Mom</th>
                      <th className="px-3 py-2 font-medium text-right">象限</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.06] num">
                    {sectors.map((s) => (
                      <tr key={s.symbol} className="hover:bg-white/[0.03]">
                        <td className="px-3 py-2">
                          <span className="font-semibold text-foreground">{s.symbol}</span>
                          <span className="ml-1.5 font-sans text-t1 text-muted-foreground">{s.name}</span>
                        </td>
                        <td className="px-3 py-2 text-right text-foreground">{fmtPrice(s.price)}</td>
                        <td className={cn("px-3 py-2 text-right", s.change_1d_pct >= 0 ? "text-up" : "text-down")}>
                          {fmtSigned(s.change_1d_pct, 2, "%")}
                        </td>
                        <td className={cn("px-3 py-2 text-right", s.change_20d_pct >= 0 ? "text-up" : "text-down")}>
                          {fmtSigned(s.change_20d_pct, 2, "%")}
                        </td>
                        <td className="px-3 py-2 text-right font-semibold text-foreground">{s.rs_ratio.toFixed(2)}</td>
                        <td className="px-3 py-2 text-right text-foreground/85">{s.rs_momentum.toFixed(2)}</td>
                        <td className="px-3 py-2 text-right font-sans">
                          <span
                            className={cn(
                              "rounded px-1.5 py-0.5 text-t1 font-medium",
                              s.quadrant === "leading"
                                ? "bg-emerald-500/15 text-emerald-300"
                                : s.quadrant === "improving"
                                ? "bg-blue-500/15 text-blue-300"
                                : s.quadrant === "weakening"
                                ? "bg-amber-500/15 text-amber-300"
                                : "bg-rose-500/15 text-rose-300"
                            )}
                          >
                            {s.quadrant_zh}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>

          {/* 加密概念股與現貨 ETF */}
          <section className="panel overflow-hidden">
            <div className="border-b border-white/[0.07] px-4 py-2.5 text-t4 font-semibold text-foreground">
              美股加密概念股與比特幣現貨 ETF 追蹤
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-t2">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-t1 text-muted-foreground">
                    <th className="px-3.5 py-2 font-medium">標的</th>
                    <th className="px-3.5 py-2 font-medium text-right">最新價 (USD)</th>
                    <th className="px-3.5 py-2 font-medium text-right">1D 漲跌</th>
                    <th className="px-3.5 py-2 font-medium text-right">5D 漲跌</th>
                    <th className="px-3.5 py-2 font-medium text-right">20D 漲跌</th>
                    <th className="px-3.5 py-2 font-medium text-right">相較 52 週高點</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06] num">
                  {(data?.crypto_equities ?? []).map((eq) => (
                    <tr key={eq.symbol} className="hover:bg-white/[0.03]">
                      <td className="px-3.5 py-2">
                        <span className="font-semibold text-foreground">{eq.symbol}</span>
                        <span className="ml-2 font-sans text-t1 text-muted-foreground">{eq.name}</span>
                      </td>
                      <td className="px-3.5 py-2 text-right font-medium text-foreground">{fmtPrice(eq.price)}</td>
                      <td className={cn("px-3.5 py-2 text-right font-semibold", eq.change_1d_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtSigned(eq.change_1d_pct, 2, "%")}
                      </td>
                      <td className={cn("px-3.5 py-2 text-right", eq.change_5d_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtSigned(eq.change_5d_pct, 2, "%")}
                      </td>
                      <td className={cn("px-3.5 py-2 text-right", eq.change_20d_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtSigned(eq.change_20d_pct, 2, "%")}
                      </td>
                      <td className="px-3.5 py-2 text-right text-muted-foreground">
                        {fmtSigned(eq.from_52w_high_pct, 2, "%")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
