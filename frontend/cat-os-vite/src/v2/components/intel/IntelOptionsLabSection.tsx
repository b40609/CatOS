import { useEffect, useMemo, useState } from "react";
import { BarChart3, Calculator, FileText, Layers, RefreshCw } from "lucide-react";
import {
  fetchIntelV2Options,
  fetchIntelV2OptionsPayoff,
  fetchIntelV2OptionsReports,
  fetchIntelV2OptionsSurface,
  isNoSnapshot,
  type IntelV2OptionsPayload,
  type IntelV2OptionsPayoffPayload,
  type IntelV2OptionsReport,
  type IntelV2OptionsSurfacePayload,
  type OptionGreekKind,
} from "@/adapters/intel-v2-adapter";
import { fmtIntelPct, fmtIntelPrice, fmtIntelUsd } from "./intel-format";

function GammaProfileSvg({
  profile,
  spot,
  flip,
  maxPain,
}: {
  profile: Array<{ price: number; net_gex_m: number }>;
  spot: number | null;
  flip: number | null;
  maxPain: number | null;
}) {
  if (profile.length < 2) return null;
  const w = 640;
  const h = 190;
  const padL = 48;
  const padR = 16;
  const padT = 18;
  const padB = 26;
  const innerW = w - padL - padR;
  const innerH = h - padT - padB;

  const minP = Math.min(...profile.map((d) => d.price));
  const maxP = Math.max(...profile.map((d) => d.price));
  const maxAbsG = Math.max(1, ...profile.map((d) => Math.abs(d.net_gex_m)));

  const xOf = (p: number) => padL + ((p - minP) / Math.max(1e-6, maxP - minP)) * innerW;
  const yOf = (g: number) => padT + ((maxAbsG - g) / (2 * maxAbsG)) * innerH;
  const zeroY = yOf(0);

  const linePath = profile
    .map((d, i) => `${i === 0 ? "M" : "L"}${xOf(d.price).toFixed(1)},${yOf(d.net_gex_m).toFixed(1)}`)
    .join(" ");

  const markers = [
    spot !== null ? { x: xOf(spot), label: `現價 ${Math.round(spot).toLocaleString()}`, color: "var(--v2-accent)", y: 12 } : null,
    flip !== null && flip >= minP && flip <= maxP
      ? { x: xOf(flip), label: `Flip ${Math.round(flip).toLocaleString()}`, color: "#e0a84b", y: 24 }
      : null,
    maxPain !== null && maxPain >= minP && maxPain <= maxP
      ? { x: xOf(maxPain), label: `MaxPain ${Math.round(maxPain).toLocaleString()}`, color: "#8ba6d9", y: h - 4 }
      : null,
  ].filter(Boolean) as Array<{ x: number; label: string; color: string; y: number }>;

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-[190px] w-full" aria-label="Net GEX 價格分布曲線">
      <line x1={padL} y1={zeroY} x2={w - padR} y2={zeroY} stroke="rgba(255,255,255,0.18)" strokeDasharray="3 3" />
      <text x={padL - 6} y={padT + 4} textAnchor="end" fill="rgba(245,242,235,0.55)" fontSize="9.5" className="v2-num">
        +{maxAbsG.toFixed(0)}M
      </text>
      <text x={padL - 6} y={zeroY + 3} textAnchor="end" fill="rgba(245,242,235,0.55)" fontSize="9.5" className="v2-num">
        0
      </text>
      <text x={padL - 6} y={h - padB} textAnchor="end" fill="rgba(245,242,235,0.55)" fontSize="9.5" className="v2-num">
        -{maxAbsG.toFixed(0)}M
      </text>

      {/* 條形輔助視覺 */}
      {profile.map((d, idx) => {
        if (idx % 2 !== 0) return null;
        const x = xOf(d.price);
        const y = yOf(d.net_gex_m);
        const top = Math.min(y, zeroY);
        const bh = Math.max(1, Math.abs(y - zeroY));
        return (
          <rect
            key={d.price}
            x={x - 2}
            y={top}
            width={4}
            height={bh}
            fill={d.net_gex_m >= 0 ? "rgba(36, 201, 139, 0.28)" : "rgba(240, 90, 103, 0.28)"}
          />
        );
      })}

      <path d={linePath} fill="none" stroke="var(--v2-fg)" strokeWidth="1.6" strokeLinejoin="round" />

      {markers.map((m) => (
        <g key={m.label}>
          <line x1={m.x} y1={padT} x2={m.x} y2={h - padB} stroke={m.color} strokeWidth="1.2" strokeDasharray="4 3" />
          <text
            x={Math.min(w - padR - 4, Math.max(padL + 4, m.x))}
            y={m.y}
            textAnchor={m.x > w * 0.72 ? "end" : m.x < w * 0.28 ? "start" : "middle"}
            fill={m.color}
            fontSize="9.5"
            className="v2-num"
          >
            {m.label}
          </text>
        </g>
      ))}
    </svg>
  );
}

function PayoffSvg({ payoff, spot }: { payoff: Array<{ price: number; pnl: number }>; spot: number }) {
  if (payoff.length < 2) return null;
  const w = 520;
  const h = 156;
  const padL = 52;
  const padR = 14;
  const padT = 14;
  const padB = 22;
  const innerW = w - padL - padR;
  const innerH = h - padT - padB;

  const minP = Math.min(...payoff.map((d) => d.price));
  const maxP = Math.max(...payoff.map((d) => d.price));
  const minY = Math.min(0, ...payoff.map((d) => d.pnl));
  const maxY = Math.max(0, ...payoff.map((d) => d.pnl));
  const spanY = Math.max(1, maxY - minY);

  const xOf = (p: number) => padL + ((p - minP) / Math.max(1e-6, maxP - minP)) * innerW;
  const yOf = (y: number) => padT + ((maxY - y) / spanY) * innerH;
  const zeroY = yOf(0);
  const spotX = xOf(spot);

  const dPath = payoff
    .map((pt, i) => `${i === 0 ? "M" : "L"}${xOf(pt.price).toFixed(1)},${yOf(pt.pnl).toFixed(1)}`)
    .join(" ");

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-[156px] w-full" aria-label="期權到期損益曲線">
      <line x1={padL} y1={zeroY} x2={w - padR} y2={zeroY} stroke="rgba(255,255,255,0.22)" strokeDasharray="3 3" />
      <line x1={spotX} y1={padT} x2={spotX} y2={h - padB} stroke="var(--v2-accent)" strokeDasharray="4 3" />
      <path d={dPath} fill="none" stroke="var(--v2-up)" strokeWidth="1.8" strokeLinejoin="round" />
      <text x={padL - 6} y={padT + 4} textAnchor="end" fill="rgba(245,242,235,0.6)" fontSize="9.5" className="v2-num">
        {fmtIntelUsd(maxY, true)}
      </text>
      <text x={padL - 6} y={h - padB} textAnchor="end" fill="rgba(245,242,235,0.6)" fontSize="9.5" className="v2-num">
        {fmtIntelUsd(minY, true)}
      </text>
      <text x={padL} y={h - 5} textAnchor="start" fill="rgba(245,242,235,0.5)" fontSize="9" className="v2-num">
        {Math.round(minP).toLocaleString()}
      </text>
      <text x={spotX} y={h - 5} textAnchor="middle" fill="var(--v2-accent)" fontSize="9" className="v2-num">
        Spot {Math.round(spot).toLocaleString()}
      </text>
      <text x={w - padR} y={h - 5} textAnchor="end" fill="rgba(245,242,235,0.5)" fontSize="9" className="v2-num">
        {Math.round(maxP).toLocaleString()}
      </text>
    </svg>
  );
}

export function IntelOptionsLabSection() {
  const [currency, setCurrency] = useState<"BTC" | "ETH">("BTC");
  const [data, setData] = useState<IntelV2OptionsPayload | null>(null);
  const [noSnapHint, setNoSnapHint] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [liveBusy, setLiveBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [reportMode, setReportMode] = useState<"plain" | "advanced">("plain");
  const [reports, setReports] = useState<IntelV2OptionsReport[]>([]);

  // Surface controls
  const [greek, setGreek] = useState<OptionGreekKind>("gamma");
  const [ivShift, setIvShift] = useState<number>(0);
  const [surface, setSurface] = useState<IntelV2OptionsSurfacePayload | null>(null);
  const [surfaceErr, setSurfaceErr] = useState<string | null>(null);

  // Payoff calculator
  const [legsInput, setLegsInput] = useState("C:50000:1:1200,P:45000:1:950");
  const [ivInput, setIvInput] = useState("65");
  const [daysInput, setDaysInput] = useState("7");
  const [payoffRes, setPayoffRes] = useState<IntelV2OptionsPayoffPayload | null>(null);
  const [payoffErr, setPayoffErr] = useState<string | null>(null);
  const [payoffBusy, setPayoffBusy] = useState(false);

  const loadOptions = (cur: "BTC" | "ETH", live = false) => {
    if (live) setLiveBusy(true);
    else setLoading(true);
    setError(null);
    setNoSnapHint(null);
    void fetchIntelV2Options(cur, live, live)
      .then((res) => {
        if (isNoSnapshot(res)) {
          setData(null);
          setNoSnapHint(res.hint);
        } else {
          setData(res);
          const sp = res.cards?.spot;
          if (sp && Number.isFinite(sp)) {
            const step = cur === "BTC" ? 1000 : 100;
            const atm = Math.round(sp / step) * step;
            const hi = atm + step * 3;
            const lo = Math.max(step, atm - step * 3);
            setLegsInput(`C:${hi}:1:${cur === "BTC" ? 1200 : 80},P:${lo}:1:${cur === "BTC" ? 950 : 75}`);
            if (res.cards.atm_iv_1w) setIvInput(String(Math.round(res.cards.atm_iv_1w)));
          }
        }
      })
      .catch((e: Error) => setError(e.message || "無法載入期權實驗室資料"))
      .finally(() => {
        setLoading(false);
        setLiveBusy(false);
      });
  };

  useEffect(() => {
    loadOptions(currency, false);
    void fetchIntelV2OptionsReports(currency, 6)
      .then((res) => setReports(res.items ?? []))
      .catch(() => setReports([]));
  }, [currency]);

  useEffect(() => {
    let alive = true;
    setSurfaceErr(null);
    void fetchIntelV2OptionsSurface(currency, greek, ivShift)
      .then((res) => {
        if (alive) setSurface(res);
      })
      .catch((e: Error) => {
        if (alive) setSurfaceErr(e.message || "尚無期權鏈快照可供計算曲面");
      });
    return () => {
      alive = false;
    };
  }, [currency, greek, ivShift, data?.fetched_at]);

  const runPayoff = (customLegs?: string) => {
    const legs = (customLegs ?? legsInput).trim();
    const iv = Number(ivInput);
    const days = Number(daysInput);
    if (!legs || !Number.isFinite(iv) || !Number.isFinite(days)) {
      setPayoffErr("請填寫正確的腿格式、IV 與到期天數");
      return;
    }
    setPayoffBusy(true);
    setPayoffErr(null);
    void fetchIntelV2OptionsPayoff({ currency, legs, iv, days, spanPct: 20 })
      .then((res) => setPayoffRes(res))
      .catch((e: Error) => setPayoffErr(e.message || "試算失敗"))
      .finally(() => setPayoffBusy(false));
  };

  const maxAbsSurf = useMemo(() => {
    if (!surface?.rows?.length) return 1;
    let m = 1e-6;
    for (const r of surface.rows) {
      for (const v of r.values_m) m = Math.max(m, Math.abs(v));
    }
    return m;
  }, [surface]);

  const cardStyle = {
    background: "var(--v2-leaf-bg)",
    border: "1px solid var(--v2-leaf-border)",
  };

  const latestReport = data?.report ?? reports[0] ?? null;
  const c = data?.cards;

  return (
    <div className="space-y-4">
      {/* 幣種切換與即時重算 */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-3" style={cardStyle}>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center rounded-[9px] p-0.5" style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}>
            {(["BTC", "ETH"] as const).map((sym) => (
              <button
                key={sym}
                type="button"
                onClick={() => setCurrency(sym)}
                className="rounded-[7px] px-3 py-1 text-t2 font-semibold cursor-pointer"
                style={{
                  background: currency === sym ? "rgba(255,255,255,0.10)" : "transparent",
                  color: currency === sym ? "var(--v2-accent)" : "var(--v2-muted)",
                }}
              >
                {sym} 期權實驗室
              </button>
            ))}
          </div>
          {data && (
            <span className="v2-num text-t1 text-muted-foreground">
              {data.contracts} 檔合約 · Black-76 + SABR
            </span>
          )}
        </div>

        <button
          type="button"
          disabled={liveBusy}
          onClick={() => loadOptions(currency, true)}
          className="inline-flex h-8 items-center gap-1.5 rounded-[8px] px-3 text-t2 font-medium text-foreground hover:bg-white/[0.06] disabled:opacity-50 cursor-pointer"
          style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}
        >
          <RefreshCw className={`size-3.5 ${liveBusy ? "animate-spin" : ""}`} />
          <span>{liveBusy ? "即時重算中…" : "即時重算期權簿"}</span>
        </button>
      </div>

      {error && (
        <div className="rounded-xl p-4 text-t2 text-down" style={{ background: "rgba(240,90,103,0.08)", border: "1px solid rgba(240,90,103,0.3)" }}>
          {error}
        </div>
      )}

      {noSnapHint && (
        <div className="rounded-xl p-6 text-center space-y-2" style={cardStyle}>
          <div className="text-t3 font-medium text-foreground">尚無 {currency} 期權本機快照</div>
          <p className="text-t2 text-muted-foreground">
            點擊右上「即時重算期權簿」，或執行掃描器 <code className="v2-num">{noSnapHint}</code>。
          </p>
        </div>
      )}

      {loading && !data && !noSnapHint && (
        <div className="rounded-xl p-10 text-center text-t2 text-muted-foreground" style={cardStyle}>
          正在讀取 {currency} 期權曲面與結構資料…
        </div>
      )}

      {data && c && (
        <>
          {/* 8 項核心指標格 */}
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4 xl:grid-cols-8">
            {[
              { label: `${currency} 現價`, val: fmtIntelPrice(c.spot), sub: `MaxPain ${fmtIntelPrice(c.max_pain_nearest)}` },
              {
                label: "Gamma Flip",
                val: fmtIntelPrice(c.gamma_flip),
                sub: c.spot && c.gamma_flip ? (c.spot >= c.gamma_flip ? "正 Gamma 區" : "負 Gamma 區") : "—",
                tone: c.spot && c.gamma_flip ? (c.spot >= c.gamma_flip ? "var(--v2-up)" : "var(--v2-down)") : undefined,
              },
              {
                label: "Net GEX",
                val: c.net_gex_m !== null ? `${c.net_gex_m >= 0 ? "+" : ""}${c.net_gex_m.toFixed(1)}M` : "—",
                sub: `正牆 ${fmtIntelPrice(data.levels?.max_positive_gamma_strike)}`,
                tone: (c.net_gex_m ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)",
              },
              {
                label: "DVOL",
                val: c.dvol !== null ? c.dvol.toFixed(2) : "—",
                sub: `24h ${c.dvol_change_24h !== null ? `${c.dvol_change_24h >= 0 ? "+" : ""}${c.dvol_change_24h.toFixed(2)}` : "—"}`,
              },
              {
                label: "1W ATM IV",
                val: c.atm_iv_1w !== null ? `${c.atm_iv_1w.toFixed(1)}%` : "—",
                sub: `7D RV ${c.rv_7d !== null ? `${c.rv_7d.toFixed(1)}%` : "—"}`,
              },
              {
                label: "IV − RV",
                val: fmtIntelPct(c.iv_minus_rv, 1),
                sub: (c.iv_minus_rv ?? 0) > 0 ? "波動率溢價" : "波動率折價",
                tone: (c.iv_minus_rv ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)",
              },
              {
                label: "25Δ RR / Fly",
                val: `${c.rr25_1w !== null ? c.rr25_1w.toFixed(1) : "—"}`,
                sub: `Fly ${c.fly25_1w !== null ? c.fly25_1w.toFixed(2) : "—"}`,
              },
              {
                label: "Put/Call OI",
                val: c.pc_oi_ratio !== null ? c.pc_oi_ratio.toFixed(2) : "—",
                sub: `24h 量 ${fmtIntelUsd(c.volume_24h_usd)}`,
              },
            ].map((item) => (
              <div key={item.label} className="rounded-xl p-3" style={cardStyle}>
                <div className="text-t1 text-muted-foreground">{item.label}</div>
                <div className="v2-num mt-1 text-t4 font-semibold" style={{ color: item.tone ?? "var(--v2-fg)" }}>
                  {item.val}
                </div>
                <div className="v2-num mt-0.5 truncate text-t1 text-muted-foreground">{item.sub}</div>
              </div>
            ))}
          </div>

          {/* Net GEX 曲線 ＋ 8H 解讀報告 */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <section className="rounded-xl p-4 space-y-2.5 xl:col-span-7" style={cardStyle}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <BarChart3 className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
                  <h3 className="text-t3 font-semibold text-foreground">造市商 Net GEX 價格分布</h3>
                </div>
                <span className="v2-num text-t1 text-muted-foreground">
                  最大正Γ {fmtIntelPrice(data.levels?.max_positive_gamma_strike)} · 最大負Γ {fmtIntelPrice(data.levels?.max_negative_gamma_strike)}
                </span>
              </div>
              <GammaProfileSvg
                profile={data.gamma_profile ?? []}
                spot={c.spot}
                flip={c.gamma_flip}
                maxPain={c.max_pain_nearest}
              />
            </section>

            <section className="rounded-xl p-4 space-y-2.5 xl:col-span-5" style={cardStyle}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <FileText className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
                  <h3 className="text-t3 font-semibold text-foreground">8H 確定性期權解讀</h3>
                </div>
                <div className="inline-flex items-center rounded-[8px] p-0.5" style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}>
                  {(
                    [
                      { id: "plain" as const, label: "白話重點" },
                      { id: "advanced" as const, label: "原始參數" },
                    ] as const
                  ).map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => setReportMode(m.id)}
                      className="rounded-[6px] px-2 py-0.5 text-t1 font-medium cursor-pointer"
                      style={{
                        background: reportMode === m.id ? "rgba(255,255,255,0.10)" : "transparent",
                        color: reportMode === m.id ? "var(--v2-fg)" : "var(--v2-muted)",
                      }}
                    >
                      {m.label}
                    </button>
                  ))}
                </div>
              </div>

              {latestReport ? (
                <ul className="space-y-2 text-t2 text-foreground/90 leading-relaxed">
                  {(reportMode === "plain" ? latestReport.plain : latestReport.advanced).map((line, i) => (
                    <li
                      key={i}
                      className={`rounded-lg px-3 py-2 ${reportMode === "advanced" ? "v2-num text-t1 break-all" : ""}`}
                      style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}
                    >
                      {line}
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="py-6 text-center text-t2 text-muted-foreground">尚無 8H 報告。</div>
              )}
            </section>
          </div>

          {/* 二階 Greeks 曲面熱力矩陣 ＋ 恆定期限結構表 */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <section className="rounded-xl p-4 space-y-3 xl:col-span-7" style={cardStyle}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Layers className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
                  <h3 className="text-t3 font-semibold text-foreground">二階 Greeks 曲面與 IV 壓測</h3>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  <div className="inline-flex items-center rounded-[8px] p-0.5" style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}>
                    {(["gamma", "delta", "vanna", "charm", "volga"] as OptionGreekKind[]).map((g) => (
                      <button
                        key={g}
                        type="button"
                        onClick={() => setGreek(g)}
                        className="rounded-[6px] px-2 py-0.5 text-t1 font-medium uppercase cursor-pointer"
                        style={{
                          background: greek === g ? "rgba(255,255,255,0.10)" : "transparent",
                          color: greek === g ? "var(--v2-accent)" : "var(--v2-muted)",
                        }}
                      >
                        {g}
                      </button>
                    ))}
                  </div>

                  <div className="inline-flex items-center rounded-[8px] p-0.5 v2-num" style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}>
                    {[-2, -1, 0, 1, 2].map((s) => (
                      <button
                        key={s}
                        type="button"
                        onClick={() => setIvShift(s)}
                        className="rounded-[6px] px-1.5 py-0.5 text-t1 font-medium cursor-pointer"
                        style={{
                          background: ivShift === s ? "rgba(255,255,255,0.10)" : "transparent",
                          color: ivShift === s ? "var(--v2-fg)" : "var(--v2-muted)",
                        }}
                      >
                        {s > 0 ? `+${s}` : s}v
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {surfaceErr ? (
                <div className="rounded-lg p-3 text-t2 text-muted-foreground" style={{ background: "rgba(255,255,255,0.025)" }}>
                  {surfaceErr}
                </div>
              ) : surface ? (
                <div className="space-y-2">
                  <div className="text-t1 text-muted-foreground v2-num">
                    單位：{surface.unit} · IV 平移 {surface.iv_shift_pts >= 0 ? `+${surface.iv_shift_pts}` : surface.iv_shift_pts} vol pts
                  </div>
                  <div className="overflow-x-auto rounded-lg" style={{ border: "1px solid var(--v2-border)" }}>
                    <table className="w-full text-center text-t1 v2-num">
                      <thead>
                        <tr className="border-b border-white/[0.07] bg-white/[0.02] text-muted-foreground whitespace-nowrap">
                          <th className="px-2 py-2 text-left font-medium">天數</th>
                          {surface.price_pcts.map((pct, i) => (
                            <th key={pct} className="px-1.5 py-2 font-medium">
                              <div>{pct > 0 ? `+${pct}%` : `${pct}%`}</div>
                              <div className="text-muted-foreground/70">{Math.round(surface.prices[i] ?? 0).toLocaleString()}</div>
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.05]">
                        {surface.rows.map((row) => (
                          <tr key={row.days_forward}>
                            <td className="px-2 py-2 text-left font-semibold text-foreground whitespace-nowrap">
                              +{row.days_forward}D
                            </td>
                            {row.values_m.map((v, i) => {
                              const intensity = Math.min(0.42, (Math.abs(v) / maxAbsSurf) * 0.42);
                              const bg =
                                v >= 0
                                  ? `rgba(36, 201, 139, ${intensity.toFixed(2)})`
                                  : `rgba(240, 90, 103, ${intensity.toFixed(2)})`;
                              return (
                                <td key={i} className="px-1.5 py-2 font-medium text-foreground" style={{ background: bg }}>
                                  {v >= 0 ? "+" : ""}
                                  {v.toFixed(1)}
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : (
                <div className="py-6 text-center text-t2 text-muted-foreground">計算二階曲面中…</div>
              )}
            </section>

            {/* 恆定期限結構表 */}
            <section className="rounded-xl p-4 space-y-3 xl:col-span-5" style={cardStyle}>
              <h3 className="text-t3 font-semibold text-foreground">恆定期限結構（ATM IV · 25Δ RR · Fly）</h3>
              <div className="overflow-x-auto rounded-lg" style={{ border: "1px solid var(--v2-border)" }}>
                <table className="w-full text-left text-t2 v2-num">
                  <thead>
                    <tr className="border-b border-white/[0.07] bg-white/[0.02] text-t1 text-muted-foreground whitespace-nowrap">
                      <th className="px-3 py-2 font-medium font-sans">期限</th>
                      <th className="px-3 py-2 font-medium text-right">ATM IV</th>
                      <th className="px-3 py-2 font-medium text-right">25Δ RR</th>
                      <th className="px-3 py-2 font-medium text-right">25Δ Fly</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05]">
                    {(data.constant_maturity ?? []).map((row) => (
                      <tr key={row.tenor} className="hover:bg-white/[0.02]">
                        <td className="px-3 py-2 font-semibold text-foreground">
                          {row.tenor}
                          {row.extrapolated && <span className="ml-1 text-t1 text-muted-foreground">*</span>}
                        </td>
                        <td className="px-3 py-2 text-right text-foreground">
                          {row.atm_iv !== null ? `${row.atm_iv.toFixed(2)}%` : "—"}
                        </td>
                        <td
                          className="px-3 py-2 text-right"
                          style={{ color: (row.rr_25 ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                        >
                          {row.rr_25 !== null ? `${row.rr_25 >= 0 ? "+" : ""}${row.rr_25.toFixed(2)}` : "—"}
                        </td>
                        <td className="px-3 py-2 text-right text-muted-foreground">
                          {row.fly_25 !== null ? row.fly_25.toFixed(2) : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {data.methodology && (
                <p className="text-t1 text-muted-foreground leading-relaxed">{data.methodology}</p>
              )}
            </section>
          </div>

          {/* 互動到期損益與 Delta 避險試算 */}
          <section className="rounded-xl p-4 space-y-3" style={cardStyle}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Calculator className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
                <h3 className="text-t3 font-semibold text-foreground">到期損益與 Delta 避險試算器</h3>
              </div>
              <span className="text-t1 text-muted-foreground">
                格式：<code className="v2-num">C|P|F:履約價:張數:權利金</code>，多腿以逗號分隔
              </span>
            </div>

            <div className="grid grid-cols-1 gap-2.5 md:grid-cols-12">
              <label className="md:col-span-6 space-y-1">
                <span className="text-t1 text-muted-foreground">部位腿設定</span>
                <input
                  type="text"
                  value={legsInput}
                  onChange={(e) => setLegsInput(e.target.value)}
                  className="h-9 w-full rounded-[8px] px-3 text-base sm:text-t2 v2-num text-foreground focus:outline-none"
                  style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}
                />
              </label>
              <label className="md:col-span-2 space-y-1">
                <span className="text-t1 text-muted-foreground">IV (%)</span>
                <input
                  type="text"
                  value={ivInput}
                  onChange={(e) => setIvInput(e.target.value)}
                  className="h-9 w-full rounded-[8px] px-3 text-base sm:text-t2 v2-num text-foreground focus:outline-none"
                  style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}
                />
              </label>
              <label className="md:col-span-2 space-y-1">
                <span className="text-t1 text-muted-foreground">到期天數</span>
                <input
                  type="text"
                  value={daysInput}
                  onChange={(e) => setDaysInput(e.target.value)}
                  className="h-9 w-full rounded-[8px] px-3 text-base sm:text-t2 v2-num text-foreground focus:outline-none"
                  style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}
                />
              </label>
              <div className="md:col-span-2 flex items-end">
                <button
                  type="button"
                  disabled={payoffBusy}
                  onClick={() => runPayoff()}
                  className="h-9 w-full rounded-[8px] font-semibold text-t2 transition-colors cursor-pointer disabled:opacity-50"
                  style={{
                    background: "var(--v2-accent-soft)",
                    border: "1px solid var(--v2-accent-ring)",
                    color: "var(--v2-accent)",
                  }}
                >
                  {payoffBusy ? "計算中…" : "試算損益"}
                </button>
              </div>
            </div>

            {payoffErr && <div className="text-t2 text-down">{payoffErr}</div>}

            {payoffRes && (
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-12 pt-1">
                <div className="lg:col-span-8">
                  <PayoffSvg payoff={payoffRes.payoff} spot={payoffRes.spot} />
                </div>
                <div className="lg:col-span-4 grid grid-cols-2 gap-2 content-start v2-num">
                  <div className="rounded-lg p-2.5" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
                    <div className="text-t1 text-muted-foreground font-sans">淨 Delta</div>
                    <div className="mt-0.5 text-t3 font-semibold text-foreground">{payoffRes.hedge.net_delta.toFixed(4)}</div>
                  </div>
                  <div className="rounded-lg p-2.5" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
                    <div className="text-t1 text-muted-foreground font-sans">建議永續避險量</div>
                    <div className="mt-0.5 text-t3 font-semibold" style={{ color: "var(--v2-accent)" }}>
                      {payoffRes.hedge.hedge_perp_qty >= 0 ? "+" : ""}
                      {payoffRes.hedge.hedge_perp_qty.toFixed(4)} {currency}
                    </div>
                  </div>
                  <div className="rounded-lg p-2.5" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
                    <div className="text-t1 text-muted-foreground font-sans">淨 Gamma</div>
                    <div className="mt-0.5 text-t3 font-semibold text-foreground">{payoffRes.hedge.net_gamma.toFixed(6)}</div>
                  </div>
                  <div className="rounded-lg p-2.5" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
                    <div className="text-t1 text-muted-foreground font-sans">Vega ($ / 1v)</div>
                    <div className="mt-0.5 text-t3 font-semibold text-foreground">${payoffRes.hedge.net_vega_usd_per_pt.toFixed(2)}</div>
                  </div>
                </div>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
