import { useEffect, useMemo, useState } from "react";
import { ArrowUpDown, Compass, Flame, Gauge, Search, Sparkles } from "lucide-react";
import {
  fetchIntelV2Regime,
  type IntelV2RadarPayload,
  type IntelV2RegimeResponse,
} from "@/adapters/intel-v2-adapter";
import {
  fmtIntelPct,
  fmtIntelPrice,
  fmtIntelUsd,
  GRADE_STYLE,
  REGIME_COLORS,
  trendCellTone,
} from "./intel-format";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

type MatrixSortKey = "smf" | "chg24h_pct" | "funding_apr" | "resonance" | "rs_24h";
type SubView = "matrix" | "funding" | "oi" | "desync";

function formatHistLabel(lo: number, hi: number): string {
  if (lo < -1e6) return `< ${hi}%`;
  if (hi > 1e6) return `> ${lo}%`;
  return `${lo}~${hi}%`;
}

function FearGreedSvg({ series }: { series: Array<{ value: number; label: string; ts: number }> }) {
  const ordered = useMemo(() => [...series].reverse(), [series]);
  if (ordered.length < 2) return null;
  const w = 260;
  const h = 58;
  const padX = 6;
  const padY = 6;
  const pts = ordered.map((d, i) => {
    const x = padX + (i / (ordered.length - 1)) * (w - padX * 2);
    const y = padY + ((100 - Math.max(0, Math.min(100, d.value))) / 100) * (h - padY * 2);
    return { x, y, v: d.value };
  });
  const line = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const last = pts[pts.length - 1];
  const color = last.v <= 25 ? "var(--v2-down)" : last.v >= 70 ? "var(--v2-up)" : "var(--v2-accent)";
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-[58px] w-full overflow-visible" aria-label="30 日恐懼貪婪走勢">
      <line x1={padX} y1={padY + 0.5 * (h - padY * 2)} x2={w - padX} y2={padY + 0.5 * (h - padY * 2)} stroke="rgba(255,255,255,0.08)" strokeDasharray="3 3" />
      <path d={line} fill="none" stroke={color} strokeWidth="1.75" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={last.x} cy={last.y} r="3" fill={color} />
    </svg>
  );
}

function FundingHistogramSvg({
  bins,
}: {
  bins: Array<{ lo: number; hi: number; count: number }>;
}) {
  if (!bins.length) return null;
  const maxCount = Math.max(1, ...bins.map((b) => b.count));
  const w = 520;
  const h = 112;
  const padL = 8;
  const padR = 8;
  const padT = 14;
  const padB = 22;
  const innerW = w - padL - padR;
  const innerH = h - padT - padB;
  const gap = 4;
  const barW = Math.max(8, (innerW - gap * (bins.length - 1)) / bins.length);

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-[112px] w-full" aria-label="全市場資金費年化分布直方圖">
      {bins.map((b, i) => {
        const bh = Math.max(2, (b.count / maxCount) * innerH);
        const x = padL + i * (barW + gap);
        const y = padT + innerH - bh;
        const mid = b.lo < -1e6 ? b.hi - 50 : b.hi > 1e6 ? b.lo + 50 : (b.lo + b.hi) / 2;
        const fill =
          mid <= -100
            ? "var(--v2-up)"
            : mid >= 100
            ? "var(--v2-down)"
            : mid < 0
            ? "rgba(36, 201, 139, 0.52)"
            : mid > 0
            ? "rgba(240, 90, 103, 0.52)"
            : "rgba(255, 255, 255, 0.28)";
        return (
          <g key={`${b.lo}-${b.hi}`}>
            <rect x={x} y={y} width={barW} height={bh} rx="2" fill={fill} />
            <text
              x={x + barW / 2}
              y={Math.max(10, y - 3)}
              textAnchor="middle"
              fill="rgba(245, 242, 235, 0.72)"
              fontSize="9"
              className="v2-num"
            >
              {b.count}
            </text>
            {i % 2 === 0 && (
              <text
                x={x + barW / 2}
                y={h - 6}
                textAnchor="middle"
                fill="rgba(245, 242, 235, 0.48)"
                fontSize="8.5"
                className="v2-num"
              >
                {formatHistLabel(b.lo, b.hi)}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

export function IntelRadarSection({ radar }: { radar: IntelV2RadarPayload }) {
  const [subView, setSubView] = useState<SubView>("matrix");
  const [regimeHours, setRegimeHours] = useState<24 | 48 | 168>(48);
  const [regimeTimeline, setRegimeTimeline] = useState<IntelV2RegimeResponse | null>(null);
  const [query, setQuery] = useState("");
  const [gradeFilter, setGradeFilter] = useState<string>("ALL");
  const [sortKey, setSortKey] = useState<MatrixSortKey>("smf");
  const [sortDesc, setSortDesc] = useState(true);
  const [fundingIntervalFilter, setFundingIntervalFilter] = useState<string>("all");

  useEffect(() => {
    let alive = true;
    void fetchIntelV2Regime(regimeHours)
      .then((res) => {
        if (alive) setRegimeTimeline(res);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [regimeHours]);

  const nowRegime = radar.regime?.now;
  const regimeTone = (nowRegime && REGIME_COLORS[nowRegime.state]) || {
    fg: "var(--v2-accent)",
    bg: "rgba(200, 169, 110, 0.14)",
  };
  const segments = regimeTimeline?.segments ?? radar.regime?.segments_24h ?? [];
  const totalSegBuckets = Math.max(1, segments.reduce((acc, s) => acc + Math.max(1, s.buckets), 0));
  const latestFng = radar.fear_greed?.[0] ?? null;

  const toggleSort = (k: MatrixSortKey) => {
    if (sortKey === k) setSortDesc((v) => !v);
    else {
      setSortKey(k);
      setSortDesc(true);
    }
  };

  const filteredMatrix = useMemo(() => {
    const q = query.trim().toUpperCase();
    const list = (radar.matrix ?? []).filter((row) => {
      if (gradeFilter !== "ALL" && row.grade !== gradeFilter) return false;
      if (q && !row.symbol.toUpperCase().includes(q)) return false;
      return true;
    });
    return [...list].sort((a, b) => {
      const av =
        sortKey === "rs_24h" ? (a.vs_btc?.rs_24h_pp ?? -999) : (a[sortKey] ?? -999);
      const bv =
        sortKey === "rs_24h" ? (b.vs_btc?.rs_24h_pp ?? -999) : (b[sortKey] ?? -999);
      return sortDesc ? bv - av : av - bv;
    });
  }, [radar.matrix, query, gradeFilter, sortKey, sortDesc]);

  const filteredFunding = useMemo(() => {
    const q = query.trim().toUpperCase();
    const src = q ? (radar.funding?.table ?? []) : (radar.funding?.extreme ?? []);
    return src
      .filter((r) => {
        if (fundingIntervalFilter !== "all" && `${r.interval_h}h` !== fundingIntervalFilter) return false;
        if (q && !r.symbol.toUpperCase().includes(q)) return false;
        return true;
      })
      .slice(0, 60);
  }, [radar.funding, query, fundingIntervalFilter]);

  const filteredOi = useMemo(() => {
    const q = query.trim().toUpperCase();
    return (radar.oi_water?.rows ?? [])
      .filter((r) => !q || r.symbol.toUpperCase().includes(q))
      .slice(0, 50);
  }, [radar.oi_water, query]);

  const filteredDesync = useMemo(() => {
    const q = query.trim().toUpperCase();
    return (radar.desync ?? []).filter((r) => !q || r.symbol.toUpperCase().includes(q));
  }, [radar.desync, query]);

  const cardStyle = {
    background: "var(--v2-leaf-bg)",
    border: "1px solid var(--v2-leaf-border)",
  };

  return (
    <div className="space-y-4">
      {/* 第一層：五態市況時間軸 ＋ 恐懼貪婪 ＋ 全市場資金費光譜 */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        {/* 五態市況 */}
        <section className="rounded-xl p-4 space-y-3 xl:col-span-5" style={cardStyle}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Compass className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
              <h2 className="text-t3 font-semibold text-foreground">五態市場結構</h2>
              {nowRegime && (
                <span
                  className="rounded-md px-2 py-0.5 text-t1 font-semibold"
                  style={{ background: regimeTone.bg, color: regimeTone.fg }}
                >
                  {nowRegime.state}
                </span>
              )}
            </div>
            <div className="inline-flex items-center rounded-[9px] p-0.5" style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}>
              {([24, 48, 168] as const).map((h) => (
                <button
                  key={h}
                  type="button"
                  onClick={() => setRegimeHours(h)}
                  className="rounded-[7px] px-2 py-0.5 text-t1 font-medium cursor-pointer transition-colors"
                  style={{
                    background: regimeHours === h ? "rgba(255,255,255,0.10)" : "transparent",
                    color: regimeHours === h ? "var(--v2-fg)" : "var(--v2-muted)",
                  }}
                >
                  {h === 168 ? "7D" : `${h}H`}
                </button>
              ))}
            </div>
          </div>

          {nowRegime && (
            <div className="grid grid-cols-3 gap-2">
              {[
                { label: "主流 (BTC/ETH)", val: nowRegime.major },
                { label: "山寨廣度", val: nowRegime.alt },
                { label: "4H 脈絡", val: nowRegime.context },
              ].map((m) => (
                <div key={m.label} className="rounded-lg px-3 py-2" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
                  <div className="text-t1 text-muted-foreground">{m.label}</div>
                  <div
                    className="v2-num mt-0.5 text-t4 font-semibold"
                    style={{ color: m.val >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                  >
                    {m.val >= 0 ? "+" : ""}
                    {m.val.toFixed(1)}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* 市況區段時間色帶 */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-t1 text-muted-foreground">
              <span>市況演變色帶（每桶 15m）</span>
              <span className="v2-num">{segments.length} 個區段</span>
            </div>
            <div className="flex h-3 w-full overflow-hidden rounded-md" style={{ background: "rgba(255,255,255,0.05)" }}>
              {segments.map((seg, i) => {
                const c = REGIME_COLORS[seg.state]?.fg ?? "var(--v2-muted)";
                const pct = (Math.max(1, seg.buckets) / totalSegBuckets) * 100;
                return (
                  <V2Tooltip key={`${seg.start_ms}-${i}`} label={`${seg.state} · ${seg.buckets * 15} 分鐘`} side="top">
                    <div
                      style={{
                        width: `${pct}%`,
                        background: c,
                        opacity: 0.82,
                        borderRight: "1px solid rgba(0,0,0,0.45)",
                      }}
                    />
                  </V2Tooltip>
                );
              })}
            </div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-t1 text-muted-foreground">
              {Object.entries(REGIME_COLORS).map(([label, style]) => (
                <span key={label} className="inline-flex items-center gap-1">
                  <span className="size-1.5 rounded-full" style={{ background: style.fg }} />
                  <span>{label}</span>
                </span>
              ))}
            </div>
          </div>
        </section>

        {/* 恐懼貪婪 30 日 */}
        <section className="rounded-xl p-4 flex flex-col justify-between gap-2 xl:col-span-3" style={cardStyle}>
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Gauge className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
              <h2 className="text-t3 font-semibold text-foreground">恐懼與貪婪</h2>
            </div>
            <span className="text-t1 text-muted-foreground">30 日</span>
          </div>
          <div className="flex items-baseline justify-between gap-2">
            <div className="v2-num text-2xl font-semibold text-foreground">
              {latestFng ? latestFng.value : "—"}
            </div>
            <span
              className="rounded-md px-2 py-0.5 text-t1 font-semibold"
              style={{
                background:
                  (latestFng?.value ?? 50) <= 25
                    ? "rgba(240, 90, 103, 0.14)"
                    : (latestFng?.value ?? 50) >= 70
                    ? "rgba(36, 201, 139, 0.14)"
                    : "rgba(200, 169, 110, 0.14)",
                color:
                  (latestFng?.value ?? 50) <= 25
                    ? "var(--v2-down)"
                    : (latestFng?.value ?? 50) >= 70
                    ? "var(--v2-up)"
                    : "var(--v2-accent)",
              }}
            >
              {latestFng?.label ?? "無資料"}
            </span>
          </div>
          <FearGreedSvg series={radar.fear_greed ?? []} />
          <div className="flex items-center justify-between text-t1 text-muted-foreground v2-num">
            <span>
              OI/市值中位 {radar.oi_water?.median_pct !== null && radar.oi_water?.median_pct !== undefined ? `${radar.oi_water.median_pct}%` : "—"}
            </span>
            <span>P90 警戒 {radar.oi_water?.p90_pct ?? "—"}%</span>
          </div>
        </section>

        {/* 全市場資金費光譜 */}
        <section className="rounded-xl p-4 space-y-2.5 xl:col-span-4" style={cardStyle}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Flame className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
              <h2 className="text-t3 font-semibold text-foreground">全市場資金費光譜</h2>
            </div>
            <span className="v2-num text-t1 text-muted-foreground">
              {radar.funding?.count ?? 0} 檔 · 極端 {radar.funding?.extreme_count ?? 0} 檔
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-t1 text-muted-foreground v2-num">
            <span style={{ color: "var(--v2-down)" }}>正費率 {radar.funding?.positive ?? 0}</span>
            <span>近零 {radar.funding?.zero ?? 0}</span>
            <span style={{ color: "var(--v2-up)" }}>負費率 {radar.funding?.negative ?? 0}</span>
            <span className="ml-auto">
              主流均值 {fmtIntelPct(radar.funding?.majors_avg_apr, 2, true)}
            </span>
          </div>
          <FundingHistogramSvg bins={radar.funding?.histogram_apr ?? []} />
        </section>
      </div>

      {/* 第二層：四大分析切頁（SMF 60 檔矩陣 / 資金費極值 / OI 水位 / 相對 BTC 脫鉤） */}
      <section className="rounded-xl overflow-hidden" style={cardStyle}>
        <div
          className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
        >
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5 md:overflow-visible" role="tablist" aria-label="全市場雷達子視圖">
            {(
              [
                { id: "matrix" as const, label: `SMF 評分矩陣 (${radar.matrix?.length ?? 0})` },
                { id: "funding" as const, label: `極端資金費 (${radar.funding?.extreme_count ?? 0})` },
                { id: "oi" as const, label: `OI/市值水位 (${radar.oi_water?.count ?? 0})` },
                { id: "desync" as const, label: `相對 BTC 脫鉤 (${radar.desync?.length ?? 0})` },
              ] as const
            ).map((t) => {
              const active = subView === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setSubView(t.id)}
                  className="h-8 shrink-0 whitespace-nowrap rounded-[8px] px-3 text-t2 font-medium transition-colors cursor-pointer"
                  style={{
                    background: active ? "rgba(255, 255, 255, 0.095)" : "transparent",
                    border: active ? "1px solid var(--v2-accent-ring)" : "1px solid transparent",
                    color: active ? "var(--v2-fg)" : "var(--v2-muted)",
                  }}
                >
                  {t.label}
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {subView === "matrix" && (
              <div className="inline-flex items-center gap-1">
                {["ALL", "S", "A", "B", "C", "D"].map((g) => (
                  <button
                    key={g}
                    type="button"
                    onClick={() => setGradeFilter(g)}
                    className="h-7 rounded-[7px] px-2 text-t1 font-semibold cursor-pointer transition-colors"
                    style={{
                      background: gradeFilter === g ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.03)",
                      color: gradeFilter === g ? "var(--v2-accent)" : "var(--v2-muted)",
                      border: "1px solid var(--v2-border)",
                    }}
                  >
                    {g === "ALL" ? "全部" : g}
                  </button>
                ))}
              </div>
            )}

            {subView === "funding" && (
              <div className="inline-flex items-center gap-1">
                {["all", "1h", "4h", "8h"].map((iv) => (
                  <button
                    key={iv}
                    type="button"
                    onClick={() => setFundingIntervalFilter(iv)}
                    className="h-7 rounded-[7px] px-2 text-t1 font-medium cursor-pointer"
                    style={{
                      background: fundingIntervalFilter === iv ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.03)",
                      color: fundingIntervalFilter === iv ? "var(--v2-accent)" : "var(--v2-muted)",
                      border: "1px solid var(--v2-border)",
                    }}
                  >
                    {iv === "all" ? "全週期" : iv}
                  </button>
                ))}
              </div>
            )}

            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="篩選代號…"
                aria-label="篩選幣種代號"
                className="h-8 w-36 sm:w-44 rounded-[8px] pl-8 pr-2.5 text-base sm:text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
                style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}
              />
            </div>
          </div>
        </div>

        {/* SubView 1: SMF 60 檔矩陣 */}
        {subView === "matrix" && (
          <>
            {/* 手機卡片清單 */}
            <div className="divide-y divide-white/[0.06] md:hidden">
              {filteredMatrix.map((row) => {
                const gs = GRADE_STYLE[row.grade] ?? GRADE_STYLE.B;
                return (
                  <div key={row.symbol} className="space-y-2 px-3.5 py-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="text-t3 font-semibold text-foreground">{row.symbol}</span>
                        <span className="rounded px-1.5 py-0.5 text-t1 font-semibold v2-num" style={{ background: gs.bg, color: gs.fg }}>
                          {row.grade} · {row.smf.toFixed(1)}
                        </span>
                        {row.vs_btc?.independent && (
                          <span className="rounded px-1.5 py-0.5 text-t1 text-muted-foreground" style={{ background: "rgba(255,255,255,0.05)" }}>
                            獨立 {row.vs_btc.independent}
                          </span>
                        )}
                      </div>
                      <div className="v2-num text-right shrink-0">
                        <div className="text-t3 font-semibold text-foreground">{fmtIntelPrice(row.price)}</div>
                        <div className="text-t1 font-semibold" style={{ color: row.chg24h_pct >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>
                          {fmtIntelPct(row.chg24h_pct)}
                        </div>
                      </div>
                    </div>
                    <div className="grid grid-cols-4 gap-1.5 text-center v2-num">
                      {(["15m", "1h", "4h", "1d"] as const).map((tf) => {
                        const v = row.trend?.[tf];
                        const tone = trendCellTone(v);
                        return (
                          <div key={tf} className="rounded py-1 text-t1" style={{ background: tone.bg, color: tone.fg }}>
                            {tf} {v !== undefined ? v : "—"}
                          </div>
                        );
                      })}
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 text-t1 text-muted-foreground v2-num">
                      <span>費率年化 {fmtIntelPct(row.funding_apr, 1)}</span>
                      <span>共振 {row.resonance} · vs BTC {fmtIntelPct(row.vs_btc?.rs_24h_pp, 1)}</span>
                    </div>
                  </div>
                );
              })}
              {filteredMatrix.length === 0 && (
                <div className="px-4 py-8 text-center text-t2 text-muted-foreground">沒有符合條件的幣種。</div>
              )}
            </div>

            {/* 桌機高密度表格 */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full text-left text-t2">
                <thead>
                  <tr className="border-b border-white/[0.07] bg-white/[0.02] text-t1 text-muted-foreground whitespace-nowrap">
                    <th className="px-3.5 py-2.5 font-medium">幣種 / 型態</th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("smf")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>SMF / 評級</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium text-right">現價</th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("chg24h_pct")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>24H</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium text-center">多週期趨勢 (15m / 1h / 4h / 1d)</th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("funding_apr")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>費率年化</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("rs_24h")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>vs BTC / 相關</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("resonance")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>共振燈</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3.5 py-2.5 font-medium text-right">最近關鍵價 / ATR%</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05] v2-num">
                  {filteredMatrix.map((row) => {
                    const gs = GRADE_STYLE[row.grade] ?? GRADE_STYLE.B;
                    const nearest = row.key_levels?.nearest;
                    return (
                      <tr key={row.symbol} className="hover:bg-white/[0.025] transition-colors">
                        <td className="px-3.5 py-2.5 font-sans">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-foreground">{row.symbol}</span>
                            {row.patterns?.slice(0, 2).map((p) => (
                              <span key={p} className="rounded px-1.5 py-0.5 text-t1 text-muted-foreground" style={{ background: "rgba(255,255,255,0.05)" }}>
                                {p}
                              </span>
                            ))}
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-right whitespace-nowrap">
                          <span className="inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-t1 font-semibold" style={{ background: gs.bg, color: gs.fg }}>
                            <span>{row.grade}</span>
                            <span>{row.smf.toFixed(1)}</span>
                          </span>
                        </td>
                        <td className="px-3 py-2.5 text-right text-foreground">{fmtIntelPrice(row.price)}</td>
                        <td className="px-3 py-2.5 text-right font-semibold" style={{ color: row.chg24h_pct >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>
                          {fmtIntelPct(row.chg24h_pct)}
                        </td>
                        <td className="px-3 py-2.5">
                          <div className="flex items-center justify-center gap-1">
                            {(["15m", "1h", "4h", "1d"] as const).map((tf) => {
                              const v = row.trend?.[tf];
                              const tone = trendCellTone(v);
                              return (
                                <span
                                  key={tf}
                                  className="inline-block w-10 rounded py-0.5 text-center text-t1 font-medium"
                                  style={{ background: tone.bg, color: tone.fg }}
                                >
                                  {v !== undefined ? v : "—"}
                                </span>
                              );
                            })}
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-right" style={{ color: row.funding_apr <= -100 ? "var(--v2-up)" : row.funding_apr >= 100 ? "var(--v2-down)" : "var(--v2-fg)" }}>
                          {fmtIntelPct(row.funding_apr, 1)}
                        </td>
                        <td className="px-3 py-2.5 text-right whitespace-nowrap">
                          <span style={{ color: (row.vs_btc?.rs_24h_pp ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>
                            {fmtIntelPct(row.vs_btc?.rs_24h_pp, 1)}
                          </span>
                          <span className="ml-1.5 text-t1 text-muted-foreground">
                            r={row.vs_btc?.corr_1h_7d !== null && row.vs_btc?.corr_1h_7d !== undefined ? row.vs_btc.corr_1h_7d.toFixed(2) : "—"}
                          </span>
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          <span
                            className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-t1 font-semibold"
                            style={{
                              background: row.resonance >= 3 ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.05)",
                              color: row.resonance >= 3 ? "var(--v2-accent)" : "var(--v2-muted)",
                            }}
                          >
                            {row.resonance >= 3 && <Sparkles className="size-3" />}
                            <span>{row.resonance}</span>
                          </span>
                        </td>
                        <td className="px-3.5 py-2.5 text-right whitespace-nowrap text-t1 text-muted-foreground">
                          {nearest ? `${nearest.level} (${fmtIntelPct(nearest.dist_pct, 1)})` : "—"}
                          {row.atr_pct !== null ? ` · ATR ${row.atr_pct.toFixed(1)}%` : ""}
                        </td>
                      </tr>
                    );
                  })}
                  {filteredMatrix.length === 0 && (
                    <tr>
                      <td colSpan={9} className="px-4 py-8 text-center text-t2 text-muted-foreground font-sans">
                        沒有符合條件的幣種。
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </>
        )}

        {/* SubView 2: 極端資金費排行 */}
        {subView === "funding" && (
          <div className="p-4 space-y-2.5">
            <p className="text-t1 text-muted-foreground">
              規則：{radar.funding?.extreme_rule} · 結算週期分布：
              {Object.entries(radar.funding?.by_interval ?? {})
                .map(([k, v]) => `${k}=${v}`)
                .join(" · ")}
              （輸入代號可搜尋全部 {radar.funding?.count ?? 0} 檔）
            </p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {filteredFunding.map((r) => (
                <div
                  key={`${r.symbol}-${r.interval_h}`}
                  className="rounded-lg p-3 space-y-1.5"
                  style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-t3 font-semibold text-foreground">{r.symbol}</span>
                    <span className="rounded px-1.5 py-0.5 text-t1 text-muted-foreground v2-num" style={{ background: "rgba(255,255,255,0.06)" }}>
                      {r.interval_h}h
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between gap-2 v2-num">
                    <span
                      className="text-t4 font-semibold"
                      style={{ color: r.funding_apr < 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                    >
                      {fmtIntelPct(r.funding_apr, 1)}
                    </span>
                    <span className="text-t1 text-muted-foreground">
                      7D 均 {fmtIntelPct(r.apr_7d, 1)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-t1 text-muted-foreground v2-num">
                    <span style={{ color: (r.chg24h_pct ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>
                      24H {fmtIntelPct(r.chg24h_pct, 1)}
                    </span>
                    <span>OI {fmtIntelUsd(r.oi_usd)}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* SubView 3: OI / 市值水位 */}
        {subView === "oi" && (
          <div className="p-4 space-y-2.5">
            <p className="text-t1 text-muted-foreground">
              {radar.oi_water?.rule} · 中位數 {radar.oi_water?.median_pct ?? "—"}% · P90 警戒線 {radar.oi_water?.p90_pct ?? "—"}%
            </p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {filteredOi.map((r) => (
                <div
                  key={r.symbol}
                  className="rounded-lg p-3 space-y-1.5"
                  style={{
                    background: "rgba(255,255,255,0.025)",
                    border: r.above_p90 ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                  }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-t3 font-semibold text-foreground">{r.symbol}</span>
                    {r.above_p90 && (
                      <span className="rounded px-1.5 py-0.5 text-t1 font-semibold" style={{ background: "var(--v2-accent-soft)", color: "var(--v2-accent)" }}>
                        高于 P90
                      </span>
                    )}
                  </div>
                  <div className="flex items-baseline justify-between v2-num">
                    <span className="text-t4 font-semibold text-foreground">{r.oi_mcap_pct.toFixed(2)}%</span>
                    <span className="text-t1 text-muted-foreground">費率 {fmtIntelPct(r.funding_apr, 1)}</span>
                  </div>
                  <div className="flex items-center justify-between text-t1 text-muted-foreground v2-num">
                    <span>OI {fmtIntelUsd(r.oi_usd)}</span>
                    <span>市值 {fmtIntelUsd(r.mcap_usd)}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* SubView 4: 相對 BTC 脫鉤 */}
        {subView === "desync" && (
          <div className="p-4">
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {filteredDesync.map((r) => (
                <div
                  key={r.symbol}
                  className="rounded-lg p-3 space-y-1.5"
                  style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-t3 font-semibold text-foreground">{r.symbol}</span>
                    <span
                      className="rounded px-1.5 py-0.5 text-t1 font-semibold"
                      style={{
                        background: r.independent === "強" ? "rgba(36,201,139,0.16)" : "rgba(240,90,103,0.14)",
                        color: r.independent === "強" ? "var(--v2-up)" : "var(--v2-down)",
                      }}
                    >
                      獨立{r.independent}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between v2-num">
                    <span
                      className="text-t4 font-semibold"
                      style={{ color: (r.rs_24h_pp ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                    >
                      {fmtIntelPct(r.rs_24h_pp, 2)}
                    </span>
                    <span className="text-t1 text-muted-foreground">
                      7D 相關 {r.corr_1h_7d !== null ? r.corr_1h_7d.toFixed(3) : "—"}
                    </span>
                  </div>
                  <div className="text-t1 text-muted-foreground">
                    脫鉤週期：{r.desync_tfs?.join(" · ") || "—"}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>

      {radar.methodology && (
        <div className="rounded-xl px-4 py-3 text-t1 text-muted-foreground space-y-1" style={cardStyle}>
          <div className="font-semibold text-foreground/85">演算法口徑（確定性規則）</div>
          {Object.entries(radar.methodology).map(([k, v]) => (
            <div key={k}>
              <span className="v2-num text-foreground/75">{k}：</span>
              <span>{v}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
