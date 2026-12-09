import { lazy, Suspense, useEffect, useState } from "react";
import { AlertTriangle, ArrowRightLeft, BookOpen, Coins, Fish, Search, Users } from "lucide-react";

const LazyHlArbPanel = lazy(() =>
  import("./IntelExternalLegacyTabs").then((m) => ({ default: m.IntelExternalHlArbPanel })),
);
import {
  fetchIntelV2Depth,
  fetchIntelV2Etf,
  fetchIntelV2Hyperliquid,
  fetchIntelV2Liq,
  fetchIntelV2Positioning,
  fetchIntelV2Whales,
  isNoSnapshot,
  type IntelV2DepthPayload,
  type IntelV2EtfPayload,
  type IntelV2HlCohortsPayload,
  type IntelV2LiqPayload,
  type IntelV2PositioningPayload,
  type IntelV2WhalesPayload,
} from "@/adapters/intel-v2-adapter";
import { EXCHANGE_LABEL_ZH, fmtIntelPct, fmtIntelPrice, fmtIntelUsd, fmtShortTime } from "./intel-format";

function EtfBarsSvg({ series }: { series: Array<{ date: string; total: number }> }) {
  const recent = series.slice(-20);
  if (!recent.length) return null;
  const maxAbs = Math.max(10, ...recent.map((d) => Math.abs(d.total)));
  const w = 360;
  const h = 76;
  const mid = h / 2;
  const gap = 3;
  const bw = Math.max(4, (w - gap * (recent.length - 1)) / recent.length);
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-[76px] w-full" aria-label="近 20 日現貨 ETF 淨流入柱狀圖">
      <line x1={0} y1={mid} x2={w} y2={mid} stroke="rgba(255,255,255,0.12)" />
      {recent.map((d, i) => {
        const bh = Math.max(1.5, (Math.abs(d.total) / maxAbs) * (mid - 4));
        const x = i * (bw + gap);
        const y = d.total >= 0 ? mid - bh : mid;
        return (
          <rect
            key={d.date}
            x={x}
            y={y}
            width={bw}
            height={bh}
            rx="1.5"
            fill={d.total >= 0 ? "var(--v2-up)" : "var(--v2-down)"}
            opacity={0.85}
          />
        );
      })}
    </svg>
  );
}

function CvdLineSvg({ cvd }: { cvd: Array<{ t: number; cvd_usd: number }> }) {
  if (cvd.length < 2) return null;
  const w = 440;
  const h = 92;
  const pad = 8;
  const vals = cvd.map((d) => d.cvd_usd);
  const minV = Math.min(...vals);
  const maxV = Math.max(...vals);
  const span = Math.max(1, maxV - minV);
  const path = cvd
    .map((d, i) => {
      const x = pad + (i / (cvd.length - 1)) * (w - pad * 2);
      const y = pad + ((maxV - d.cvd_usd) / span) * (h - pad * 2);
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const last = cvd[cvd.length - 1].cvd_usd;
  const stroke = last >= 0 ? "var(--v2-up)" : "var(--v2-down)";
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-[92px] w-full" aria-label="幣安主動買賣累積 CVD 走勢">
      <path d={path} fill="none" stroke={stroke} strokeWidth="1.6" strokeLinejoin="round" />
    </svg>
  );
}

export function IntelOnchainMicroSection() {
  const [etf, setEtf] = useState<IntelV2EtfPayload | null>(null);
  const [whales, setWhales] = useState<IntelV2WhalesPayload | null>(null);
  const [hl, setHl] = useState<IntelV2HlCohortsPayload | null>(null);
  const [showHlArb, setShowHlArb] = useState(false);
  const [liq, setLiq] = useState<IntelV2LiqPayload | null>(null);
  const [loading, setLoading] = useState(true);

  // On-demand microstructure query (六所深度 + 幣安多空比/CVD)
  const [baseCoin, setBaseCoin] = useState("BTC");
  const [coinInput, setCoinInput] = useState("BTC");
  const [depth, setDepth] = useState<IntelV2DepthPayload | null>(null);
  const [positioning, setPositioning] = useState<IntelV2PositioningPayload | null>(null);
  const [microLoading, setMicroLoading] = useState(false);
  const [microErr, setMicroErr] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    void Promise.allSettled([
      fetchIntelV2Etf(),
      fetchIntelV2Whales(),
      fetchIntelV2Hyperliquid(),
      fetchIntelV2Liq(),
    ]).then(([etfR, whR, hlR, liqR]) => {
      if (!alive) return;
      if (etfR.status === "fulfilled" && !isNoSnapshot(etfR.value)) setEtf(etfR.value);
      if (whR.status === "fulfilled" && !isNoSnapshot(whR.value)) setWhales(whR.value);
      if (hlR.status === "fulfilled") setHl(hlR.value);
      if (liqR.status === "fulfilled" && !isNoSnapshot(liqR.value)) setLiq(liqR.value);
      setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, []);

  const queryMicro = (coin: string) => {
    const clean = coin.trim().toUpperCase();
    if (!clean) return;
    setBaseCoin(clean);
    setCoinInput(clean);
    setMicroLoading(true);
    setMicroErr(null);
    void Promise.allSettled([fetchIntelV2Depth(clean, 2), fetchIntelV2Positioning(clean, "1h", "5m")]).then(
      ([dR, pR]) => {
        if (dR.status === "fulfilled") setDepth(dR.value);
        else setMicroErr(dR.reason instanceof Error ? dR.reason.message : "深度查詢失敗");
        if (pR.status === "fulfilled") setPositioning(pR.value);
        setMicroLoading(false);
      },
    );
  };

  useEffect(() => {
    queryMicro("BTC");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const cardStyle = {
    background: "var(--v2-leaf-bg)",
    border: "1px solid var(--v2-leaf-border)",
  };

  const hlCohorts = hl && !isNoSnapshot(hl.cohorts) ? hl.cohorts : null;

  return (
    <div className="space-y-4">
      {/* 第一層：Farside ETF 資金流 ＋ BGeometrics 巨鯨分群 */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <section className="rounded-xl p-4 space-y-3 xl:col-span-6" style={cardStyle}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Coins className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
              <h2 className="text-t3 font-semibold text-foreground">美股現貨 ETF 淨流量</h2>
            </div>
            <span className="text-t1 text-muted-foreground">{etf?.source ?? "Farside Investors（US$m）"}</span>
          </div>

          {loading && !etf ? (
            <div className="py-6 text-center text-t2 text-muted-foreground">讀取 ETF 流量中…</div>
          ) : etf ? (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {(["BTC", "ETH"] as const).map((sym) => {
                const asset = etf.assets?.[sym];
                if (!asset) return null;
                return (
                  <div
                    key={sym}
                    className="rounded-lg p-3 space-y-2"
                    style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-t3 font-semibold text-foreground">{sym} 現貨 ETF</span>
                      <span className="v2-num text-t1 text-muted-foreground">{asset.latest_date ?? "—"}</span>
                    </div>
                    <div className="grid grid-cols-3 gap-1.5 v2-num text-t1">
                      <div>
                        <div className="text-muted-foreground">5D 淨流</div>
                        <div style={{ color: (asset.sum_5d ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }} className="font-semibold">
                          {asset.sum_5d !== null ? `${asset.sum_5d >= 0 ? "+" : ""}${asset.sum_5d.toFixed(1)}M` : "—"}
                        </div>
                      </div>
                      <div>
                        <div className="text-muted-foreground">20D 淨流</div>
                        <div style={{ color: (asset.sum_20d ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }} className="font-semibold">
                          {asset.sum_20d !== null ? `${asset.sum_20d >= 0 ? "+" : ""}${asset.sum_20d.toFixed(1)}M` : "—"}
                        </div>
                      </div>
                      <div className="text-right">
                        <div className="text-muted-foreground">歷史累計</div>
                        <div className="font-semibold text-foreground">
                          {asset.cumulative !== null ? `$${(asset.cumulative / 1000).toFixed(2)}B` : "—"}
                        </div>
                      </div>
                    </div>
                    <EtfBarsSvg series={asset.series ?? []} />
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="py-6 text-center text-t2 text-muted-foreground">尚無 ETF 流量快照。</div>
          )}
        </section>

        <section className="rounded-xl p-4 space-y-3 xl:col-span-6" style={cardStyle}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Fish className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
              <h2 className="text-t3 font-semibold text-foreground">鏈上鯊魚 / 鯨魚 30D 籌碼變化</h2>
            </div>
            <span className="text-t1 text-muted-foreground">BGeometrics · 每日快照</span>
          </div>

          {loading && !whales ? (
            <div className="py-6 text-center text-t2 text-muted-foreground">讀取鏈上巨鯨資料中…</div>
          ) : whales?.cohorts?.length ? (
            <div className="space-y-2">
              {whales.cohorts.map((co) => (
                <div
                  key={co.cohort}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg px-3.5 py-2.5"
                  style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}
                >
                  <div>
                    <div className="text-t2 font-semibold text-foreground">
                      {whales.labels?.[co.cohort] ?? co.cohort}
                    </div>
                    <div className="text-t1 text-muted-foreground">
                      截至 <span className="v2-num">{co.as_of}</span> · 持有 <span className="v2-num">{(co.btc / 1e6).toFixed(3)}M BTC</span>
                    </div>
                  </div>
                  <div className="v2-num text-right">
                    <div
                      className="text-t3 font-semibold"
                      style={{ color: co.net_30d_btc >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                    >
                      {co.net_30d_btc >= 0 ? "+" : ""}
                      {Math.round(co.net_30d_btc).toLocaleString()} BTC
                    </div>
                    <div className="text-t1 text-muted-foreground">
                      30D {fmtIntelPct(co.net_30d_pct, 2)}
                    </div>
                  </div>
                </div>
              ))}
              {whales.rate_limit && (
                <p className="text-t1 text-muted-foreground">{whales.rate_limit}</p>
              )}
            </div>
          ) : (
            <div className="py-6 text-center text-t2 text-muted-foreground">尚無鏈上巨鯨快照。</div>
          )}
        </section>
      </div>

      {/* 第二層：Hyperliquid 排行榜 9 大分群多空籌碼 */}
      <section className="rounded-xl p-4 space-y-3" style={cardStyle}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Users className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
            <h2 className="text-t3 font-semibold text-foreground">Hyperliquid 排行榜分群多空籌碼</h2>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {hlCohorts && (
              <span className="text-t1 text-muted-foreground">
                母體 <span className="v2-num">{hlCohorts.leaderboard_accounts.toLocaleString()}</span> 戶 · 抽樣 <span className="v2-num">{hlCohorts.sampled_addresses}</span> 戶
              </span>
            )}
            <button
              type="button"
              onClick={() => setShowHlArb((v) => !v)}
              className="inline-flex h-7 items-center gap-1 rounded-[7px] px-2.5 text-t1 font-medium cursor-pointer transition-colors"
              style={{
                background: showHlArb ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.04)",
                border: showHlArb ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                color: showHlArb ? "var(--v2-accent)" : "var(--v2-muted)",
              }}
            >
              <ArrowRightLeft className="size-3" />
              <span>{showHlArb ? "收合 OKX 跨所費率差" : "展開 OKX vs HL 跨所費率套利"}</span>
            </button>
          </div>
        </div>

        {hlCohorts?.cohorts?.length ? (
          <>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {hlCohorts.cohorts.map((c) => {
                const longW = Math.max(0, Math.min(100, c.long_pct));
                return (
                  <div
                    key={c.cohort}
                    className="rounded-lg p-3 space-y-2"
                    style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-t2 font-semibold text-foreground">{c.label}</span>
                      <span
                        className="rounded px-1.5 py-0.5 text-t1 font-semibold"
                        style={{
                          background: c.bias.includes("多") ? "var(--v2-up-soft)" : c.bias.includes("空") ? "var(--v2-down-soft)" : "rgba(255,255,255,0.06)",
                          color: c.bias.includes("多") ? "var(--v2-up)" : c.bias.includes("空") ? "var(--v2-down)" : "var(--v2-muted)",
                        }}
                      >
                        {c.bias}
                      </span>
                    </div>
                    <div className="flex h-2 w-full overflow-hidden rounded-full" style={{ background: "rgba(240,90,103,0.45)" }}>
                      <div style={{ width: `${longW}%`, background: "var(--v2-up)" }} />
                    </div>
                    <div className="flex items-center justify-between text-t1 v2-num">
                      <span style={{ color: "var(--v2-up)" }}>多 {c.long_pct.toFixed(1)}% ({fmtIntelUsd(c.long_usd)})</span>
                      <span style={{ color: "var(--v2-down)" }}>空 {(100 - c.long_pct).toFixed(1)}% ({fmtIntelUsd(c.short_usd)})</span>
                    </div>
                    <div className="flex items-center justify-between text-t1 text-muted-foreground v2-num">
                      <span>淨敞口 {fmtIntelUsd(c.net_usd, true)}</span>
                      <span>樣本 {c.sampled}/{c.population}</span>
                    </div>
                  </div>
                );
              })}
            </div>
            <p className="text-t1 text-muted-foreground">{hlCohorts.method}</p>
          </>
        ) : (
          <div className="py-6 text-center text-t2 text-muted-foreground">尚無 Hyperliquid 分群快照。</div>
        )}

        {showHlArb && (
          <div className="pt-2">
            <Suspense
              fallback={
                <div className="py-4 text-center text-t2 text-muted-foreground">載入 OKX vs Hyperliquid 跨所費率表中…</div>
              }
            >
              <LazyHlArbPanel />
            </Suspense>
          </div>
        )}
      </section>

      {/* 第三層：按需微結構查詢（六所深度 + 幣安多空比 & CVD） */}
      <section className="rounded-xl p-4 space-y-3" style={cardStyle}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BookOpen className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
            <h2 className="text-t3 font-semibold text-foreground">
              六所訂單簿深度（±2%）與幣安多空比 / CVD · {baseCoin}
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <div className="v2-seg" role="tablist" aria-label="熱門微結構幣種">
              {["BTC", "ETH", "SOL", "DOGE", "LINK"].map((sym) => {
                const on = baseCoin === sym;
                return (
                  <button
                    key={sym}
                    type="button"
                    role="tab"
                    aria-selected={on}
                    data-active={on}
                    onClick={() => queryMicro(sym)}
                    className="v2-seg-btn"
                  >
                    {sym}
                  </button>
                );
              })}
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                queryMicro(coinInput);
              }}
              className="flex items-center gap-1"
            >
              <div className="relative">
                <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                <input
                  type="text"
                  value={coinInput}
                  onChange={(e) => setCoinInput(e.target.value)}
                  placeholder="幣種"
                  aria-label="查詢微結構幣種"
                  className="h-8 w-24 rounded-[8px] pl-7 pr-2 text-base sm:text-t2 v2-num text-foreground focus:outline-none"
                  style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}
                />
              </div>
              <button
                type="submit"
                disabled={microLoading}
                className="h-8 rounded-[8px] px-2.5 text-t1 font-medium text-foreground hover:bg-white/[0.08] cursor-pointer"
                style={{ background: "rgba(255,255,255,0.05)", border: "1px solid var(--v2-border)" }}
              >
                {microLoading ? "…" : "查詢"}
              </button>
            </form>
          </div>
        </div>

        {microErr && <div className="text-t2 text-down">{microErr}</div>}

        <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
          {/* 六所深度表 */}
          <div className="xl:col-span-7 space-y-2">
            {depth && (
              <>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-t1 text-muted-foreground v2-num">
                  <span>合計買盤 <strong className="text-up">{fmtIntelUsd(depth.total_bid_usd)}</strong></span>
                  <span>合計賣盤 <strong className="text-down">{fmtIntelUsd(depth.total_ask_usd)}</strong></span>
                  <span>總買賣比 <strong className="text-foreground">{depth.total_ratio !== null ? depth.total_ratio.toFixed(3) : "—"}</strong></span>
                </div>
                <div className="overflow-x-auto rounded-lg" style={{ border: "1px solid var(--v2-border)" }}>
                  <table className="w-full text-left text-t2 v2-num">
                    <thead>
                      <tr className="border-b border-white/[0.07] bg-white/[0.02] text-t1 text-muted-foreground whitespace-nowrap font-sans">
                        <th className="px-3 py-2 font-medium">交易所</th>
                        <th className="px-3 py-2 font-medium text-right">中價</th>
                        <th className="px-3 py-2 font-medium text-right">買盤 (±2%)</th>
                        <th className="px-3 py-2 font-medium text-right">賣盤 (±2%)</th>
                        <th className="px-3 py-2 font-medium text-right">買/賣比</th>
                        <th className="px-3 py-2 font-medium text-right">價差 bps</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.05]">
                      {depth.rows.map((r) => (
                        <tr key={r.exchange} className="hover:bg-white/[0.02]">
                          <td className="px-3 py-2 font-sans text-foreground whitespace-nowrap">
                            {EXCHANGE_LABEL_ZH[r.exchange] ?? r.exchange}
                            {r.truncated && <span className="ml-1 text-t1 text-muted-foreground">(截斷)</span>}
                          </td>
                          {r.ok ? (
                            <>
                              <td className="px-3 py-2 text-right text-foreground">{fmtIntelPrice(r.mid)}</td>
                              <td className="px-3 py-2 text-right" style={{ color: "var(--v2-up)" }}>{fmtIntelUsd(r.bid_usd)}</td>
                              <td className="px-3 py-2 text-right" style={{ color: "var(--v2-down)" }}>{fmtIntelUsd(r.ask_usd)}</td>
                              <td className="px-3 py-2 text-right font-semibold" style={{ color: (r.bid_ask_ratio ?? 1) >= 1 ? "var(--v2-up)" : "var(--v2-down)" }}>
                                {r.bid_ask_ratio !== undefined ? r.bid_ask_ratio.toFixed(3) : "—"}
                              </td>
                              <td className="px-3 py-2 text-right text-muted-foreground">
                                {r.spread_bps !== undefined ? r.spread_bps.toFixed(2) : "—"}
                              </td>
                            </>
                          ) : (
                            <td colSpan={5} className="px-3 py-2 text-right text-t1 text-down font-sans">
                              {r.error || "無法取得"}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {depth.note && <p className="text-t1 text-muted-foreground">{depth.note}</p>}
              </>
            )}
          </div>

          {/* 幣安多空比與 CVD */}
          <div className="xl:col-span-5 space-y-2.5">
            {positioning && (
              <>
                <div className="space-y-2">
                  {Object.entries(positioning.rings ?? {}).map(([key, ring]) => (
                    <div
                      key={key}
                      className="rounded-lg px-3 py-2 space-y-1.5"
                      style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}
                    >
                      <div className="flex items-center justify-between text-t1">
                        <span className="font-medium text-foreground">{positioning.labels?.[key] ?? key}</span>
                        <span className="v2-num text-muted-foreground">
                          多 {ring.long_pct.toFixed(1)}% · 比值 {ring.ratio.toFixed(2)}
                        </span>
                      </div>
                      <div className="flex h-1.5 w-full overflow-hidden rounded-full" style={{ background: "rgba(240,90,103,0.45)" }}>
                        <div style={{ width: `${ring.long_pct}%`, background: "var(--v2-up)" }} />
                      </div>
                    </div>
                  ))}
                </div>
                {positioning.cvd?.length > 1 && (
                  <div className="rounded-lg p-3 space-y-1" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
                    <div className="flex items-center justify-between text-t1">
                      <span className="text-muted-foreground">5m 主動買賣累積 CVD（{positioning.cvd.length} 根）</span>
                      <span
                        className="v2-num font-semibold"
                        style={{
                          color:
                            positioning.cvd[positioning.cvd.length - 1].cvd_usd >= 0
                              ? "var(--v2-up)"
                              : "var(--v2-down)",
                        }}
                      >
                        {fmtIntelUsd(positioning.cvd[positioning.cvd.length - 1].cvd_usd, true)}
                      </span>
                    </div>
                    <CvdLineSvg cvd={positioning.cvd} />
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </section>

      {/* 第四層：LIQ 4H 拉伸觀測（附實證 Fail 誠實警示） */}
      {liq && (
        <section className="rounded-xl p-4 space-y-3" style={cardStyle}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <AlertTriangle className="size-4 shrink-0 text-warn" />
              <h2 className="text-t3 font-semibold text-foreground">LIQ 4H 價格拉伸觀測（僅供結構參考）</h2>
            </div>
            <span className="v2-num text-t1 text-muted-foreground">
              大盤中位拉伸 {liq.market_stretch !== null ? liq.market_stretch.toFixed(3) : "—"} · {fmtShortTime(liq.market_bar_ms)}
            </span>
          </div>

          <div
            className="rounded-lg px-3.5 py-2 text-t1 leading-relaxed"
            style={{ background: "rgba(224, 168, 75, 0.09)", border: "1px solid rgba(224, 168, 75, 0.30)", color: "#e8c47a" }}
          >
            <strong>離線實證未過關警示：</strong>LIQ 4H 樣本外 MCPT 置換檢定未顯著（p = 0.787／0.816），{liq.evidence}
          </div>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6 v2-num">
            {(liq.rows ?? []).slice(0, 12).map((r) => (
              <div
                key={r.symbol}
                className="rounded-lg px-3 py-2 flex items-center justify-between gap-2"
                style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}
              >
                <span className="font-sans text-t2 font-semibold text-foreground">{r.symbol}</span>
                <span
                  className="text-t2 font-semibold"
                  style={{
                    color: r.state === "gold" ? "var(--v2-accent)" : r.state === "red" ? "var(--v2-down)" : "var(--v2-muted)",
                  }}
                >
                  {r.stretch.toFixed(2)}
                </span>
              </div>
            ))}
          </div>
          <p className="text-t1 text-muted-foreground">{liq.definition}</p>
        </section>
      )}
    </div>
  );
}
