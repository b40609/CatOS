import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Activity,
  Calculator,
  Flame,
  GitCompare,
  Grid3X3,
  ShieldAlert,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { ResearchToolsSubNav } from "@/components/catos/section-subnav";
import {
  fetchProCatalog,
  fetchProLeverageLab,
  fetchProResearchSuite,
  type ProLeverageLabResponse,
  type ProResearchSuiteResponse,
  type ProSymbolMeta,
} from "@/adapters/pro-analytics-adapter";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/research-lab")({
  component: ResearchLabPage,
});

type LabSection = "leverage" | "heatmap" | "compare" | "events" | "calc";
type CalcMode = "kelly" | "position" | "risk" | "funding";

const COMPARE_COLORS = ["#d3b273", "#22d3ee", "#10b981", "#df9452", "#ef4a5c", "#eab308"];
const MONTHS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"];

function fmtShortDate(ts: number) {
  const d = new Date(ts);
  return `${d.getFullYear().toString().slice(2)}/${d.getMonth() + 1}/${d.getDate()}`;
}

function ResearchLabPage() {
  const [section, setSection] = useState<LabSection>("calc");
  const [symbols, setSymbols] = useState<ProSymbolMeta[]>([]);

  // Leverage Lab
  const [levSym, setLevSym] = useState("BTC-USDT-SWAP");
  const [levDays, setLevDays] = useState(365);
  const [levData, setLevData] = useState<ProLeverageLabResponse | null>(null);
  const [levLoading, setLevLoading] = useState(true);

  // Research Suite (Heatmap + Compare + Events)
  const [hmSym, setHmSym] = useState("BTC-USDT-SWAP");
  const [cmpSyms, setCmpSyms] = useState<string[]>([
    "BTC-USDT-SWAP",
    "ETH-USDT-SWAP",
    "SOL-USDT-SWAP",
    "BNB-USDT-SWAP",
  ]);
  const [cmpDays, setCmpDays] = useState(180);
  const [suite, setSuite] = useState<ProResearchSuiteResponse | null>(null);
  const [suiteLoading, setSuiteLoading] = useState(true);

  // 5-in-1 Calculator state
  const [calcMode, setCalcMode] = useState<CalcMode>("kelly");
  const [capital, setCapital] = useState(10000);
  const [winRate, setWinRate] = useState(52);
  const [payoff, setPayoff] = useState(1.8);
  const [kellyFrac, setKellyFrac] = useState(0.5);
  const [calcEntry, setCalcEntry] = useState(60000);
  const [calcStop, setCalcStop] = useState(58500);
  const [calcLev, setCalcLev] = useState(5);
  const [calcSide, setCalcSide] = useState<"long" | "short">("long");
  const [calcMargin, setCalcMargin] = useState(500);
  const [calcTp, setCalcTp] = useState(63000);
  const [fundingRate8h, setFundingRate8h] = useState(0.01);

  useEffect(() => {
    fetchProCatalog()
      .then((c) => setSymbols(c.symbols.filter((s) => s.kind === "swap")))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!symbols.length) return;
    setLevLoading(true);
    fetchProLeverageLab(levSym, levDays)
      .then((d) => setLevData(d))
      .catch(() => {})
      .finally(() => setLevLoading(false));
  }, [symbols, levSym, levDays]);

  useEffect(() => {
    if (!symbols.length) return;
    setSuiteLoading(true);
    fetchProResearchSuite(cmpSyms, cmpDays, hmSym)
      .then((d) => setSuite(d))
      .catch(() => {})
      .finally(() => setSuiteLoading(false));
  }, [symbols, cmpSyms, cmpDays, hmSym]);

  const toggleCmpSymbol = (sym: string) => {
    setCmpSyms((prev) => {
      if (prev.includes(sym)) {
        return prev.length > 2 ? prev.filter((x) => x !== sym) : prev;
      }
      return prev.length >= 6 ? prev : [...prev, sym];
    });
  };

  // Kelly calculation
  const kellyResult = useMemo(() => {
    const p = Math.max(0.01, Math.min(0.99, winRate / 100));
    const q = 1 - p;
    const b = Math.max(0.05, payoff);
    const fullK = (b * p - q) / b;
    const adjK = Math.max(0, fullK) * kellyFrac;
    const riskBudget = capital * adjK;
    const slDist = calcEntry > 0 ? Math.abs(calcEntry - calcStop) / calcEntry : 0;
    const suggestedNotional = slDist > 0 ? riskBudget / slDist : 0;
    const requiredMargin = calcLev > 0 ? suggestedNotional / calcLev : 0;
    const expectancyR = p * b - q;
    return {
      fullKPct: fullK * 100,
      adjKPct: adjK * 100,
      riskBudget,
      suggestedNotional,
      requiredMargin,
      expectancyR,
    };
  }, [capital, winRate, payoff, kellyFrac, calcEntry, calcStop, calcLev]);

  // Position & liquidation calculation
  const posResult = useMemo(() => {
    const notional = calcMargin * calcLev;
    const qty = calcEntry > 0 ? notional / calcEntry : 0;
    const mmr = 0.005;
    const liqDist = Math.max(0.002, 1 / Math.max(calcLev, 1) - mmr);
    const liqPrice = calcSide === "long" ? calcEntry * (1 - liqDist) : calcEntry * (1 + liqDist);
    const fee = notional * 0.001;
    const tpPnl =
      (calcSide === "long" ? calcTp - calcEntry : calcEntry - calcTp) * qty - fee;
    const slPnl =
      (calcSide === "long" ? calcStop - calcEntry : calcEntry - calcStop) * qty - fee;
    const rr = slPnl < 0 ? tpPnl / Math.abs(slPnl) : 0;
    return { notional, qty, liqPrice, fee, tpPnl, slPnl, rr };
  }, [calcMargin, calcLev, calcEntry, calcSide, calcTp, calcStop]);

  const navTabs: { id: LabSection; label: string; icon: typeof Flame }[] = [
    { id: "leverage", label: "槓桿存活實驗室", icon: Flame },
    { id: "heatmap", label: "歷年月度報酬矩陣", icon: Grid3X3 },
    { id: "compare", label: "多幣對比與相關性", icon: GitCompare },
    { id: "events", label: "歷史極端壓力事件", icon: ShieldAlert },
    { id: "calc", label: "5 合 1 專業計算機", icon: Calculator },
  ];

  return (
    <AppShell>
      <ResearchToolsSubNav active="research-lab" />
      <div className="space-y-4">
        {/* 頂部導覽 */}
        <section className="panel p-4">
          <h1 className="text-lg font-semibold text-foreground flex items-center gap-2">
            <Activity className="size-4.5 text-primary" />
            <span>研究工具與交易計算機</span>
          </h1>
          <p className="mt-0.5 text-t2 text-muted-foreground">
            {symbols.length ? "歷史分析使用本機歸檔行情。計算機不會改變模擬帳戶。" : "尚無本機歷史行情。計算機可直接使用，其他分析需要本機歸檔。若要用合成資料試跑策略，請選「歷史回測」。"}
          </p>
          <div className="mt-3 border-t border-white/[0.07] pt-3">
            <div className="v2-seg max-w-full overflow-x-auto no-scrollbar" role="tablist" aria-label="量化研究實驗室分頁">
              {navTabs.map((t) => {
                const Icon = t.icon;
                const active = section === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    data-active={active}
                    disabled={t.id !== "calc" && !symbols.length}
                    onClick={() => setSection(t.id)}
                    className="v2-seg-btn shrink-0 disabled:opacity-50"
                  >
                    <Icon
                      className="size-3.5 shrink-0"
                      style={{ color: active ? "var(--v2-accent)" : undefined }}
                    />
                    <span>{t.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        </section>

        {/* ==================== 1. 槓桿存活實驗室 ==================== */}
        {section === "leverage" && (
          <div className="space-y-4">
            <section className="panel p-4 flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-1.5">
                {(symbols.length > 0 ? symbols : [{ symbol: "BTC-USDT-SWAP", base: "BTC" }]).map((s) => (
                  <button
                    key={s.symbol}
                    type="button"
                    onClick={() => setLevSym(s.symbol)}
                    className={cn(
                      "h-7 rounded-lg border px-2.5 text-t2 font-medium cursor-pointer num",
                      levSym === s.symbol
                        ? "border-primary bg-primary/18 text-primary font-semibold"
                        : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {s.base}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-1.5">
                {[90, 180, 365, 730].map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => setLevDays(d)}
                    className={cn(
                      "h-7 rounded-md px-2.5 text-t2 font-medium cursor-pointer num",
                      levDays === d ? "bg-primary/20 text-primary font-semibold" : "bg-white/[0.04] text-muted-foreground"
                    )}
                  >
                    近 {d} 天
                  </button>
                ))}
              </div>
            </section>

            {levData && !levLoading && (
              <>
                <section className="panel p-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6 num">
                  <div>
                    <div className="text-t1 text-muted-foreground">年化波動率</div>
                    <div className="mt-0.5 text-base font-bold text-foreground">{levData.distribution.annualized_vol_pct}%</div>
                    <div className="text-t1 text-muted-foreground">{levData.interval} · {levData.bars} 根</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">Student-t 自由度 ν</div>
                    <div className="mt-0.5 text-base font-bold text-primary">{levData.distribution.student_t_df}</div>
                    <div className="text-t1 text-muted-foreground">越低尾端越肥</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">超額峰度 / 偏態</div>
                    <div className="mt-0.5 text-base font-bold text-foreground">{levData.distribution.excess_kurtosis}</div>
                    <div className="text-t1 text-muted-foreground">偏態 {levData.distribution.skew}</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">最大單根漲幅</div>
                    <div className="mt-0.5 text-base font-bold text-up">+{levData.distribution.best_bar_pct}%</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">最大單根跌幅</div>
                    <div className="mt-0.5 text-base font-bold text-down">{levData.distribution.worst_bar_pct}%</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">最大盤中針腳跌幅</div>
                    <div className="mt-0.5 text-base font-bold text-down">{levData.distribution.worst_wick_pct}%</div>
                  </div>
                </section>

                <section className="panel p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-t4 font-semibold text-foreground">
                      持有 7 天歷史逐期回放強平統計（共 {levData.trials_7d} 次真實歷史進場樣本）
                    </h2>
                    <span className="text-t1 text-muted-foreground">強平距離 ＝ 1 ÷ 槓桿 − 0.5% MMR</span>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-t2 num">
                      <thead>
                        <tr className="border-b border-white/[0.08] text-t1 text-muted-foreground whitespace-nowrap">
                          <th className="py-2 px-2">槓桿</th>
                          <th className="py-2 px-2 text-right">強平距離</th>
                          <th className="py-2 px-2">做多 7 天存活率</th>
                          <th className="py-2 px-2 text-right">做多爆倉率</th>
                          <th className="py-2 px-2">做空 7 天存活率</th>
                          <th className="py-2 px-2 text-right">做空爆倉率</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.06]">
                        {levData.survival.map((row) => (
                          <tr key={row.leverage} className="hover:bg-white/[0.03]">
                            <td className="py-2 px-2 font-bold text-foreground">{row.leverage}x</td>
                            <td className="py-2 px-2 text-right text-muted-foreground">±{row.liq_distance_pct}%</td>
                            <td className="py-2 px-2 w-48">
                              <div className="flex items-center gap-2">
                                <div className="h-2 flex-1 overflow-hidden rounded-full bg-white/[0.08]">
                                  <div className="h-full rounded-full bg-emerald-400" style={{ width: `${row.long_survival_pct}%` }} />
                                </div>
                                <span className="w-11 text-right font-medium text-emerald-400">{row.long_survival_pct}%</span>
                              </div>
                            </td>
                            <td className="py-2 px-2 text-right text-rose-400">{row.long_liq_pct}%</td>
                            <td className="py-2 px-2 w-48">
                              <div className="flex items-center gap-2">
                                <div className="h-2 flex-1 overflow-hidden rounded-full bg-white/[0.08]">
                                  <div className="h-full rounded-full bg-primary" style={{ width: `${row.short_survival_pct}%` }} />
                                </div>
                                <span className="w-11 text-right font-medium text-primary">{row.short_survival_pct}%</span>
                              </div>
                            </td>
                            <td className="py-2 px-2 text-right text-rose-400">{row.short_liq_pct}%</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <p className="border-t border-white/[0.07] pt-2.5 text-t1 text-muted-foreground leading-relaxed">
                    {levData.methodology}
                  </p>
                </section>
              </>
            )}
          </div>
        )}

        {/* ==================== 2. 歷年月度報酬熱力矩陣 ==================== */}
        {section === "heatmap" && suite && !suiteLoading && (
          <section className="panel p-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-1.5">
                {(symbols.length > 0 ? symbols : [{ symbol: "BTC-USDT-SWAP", base: "BTC" }]).map((s) => (
                  <button
                    key={s.symbol}
                    type="button"
                    onClick={() => setHmSym(s.symbol)}
                    className={cn(
                      "h-7 rounded-lg border px-2.5 text-t2 font-medium cursor-pointer num",
                      hmSym === s.symbol
                        ? "border-primary bg-primary/18 text-primary font-semibold"
                        : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {s.base}
                  </button>
                ))}
              </div>
              <div className="text-t2 num text-muted-foreground">
                歷史盈利天數占比：<span className="font-semibold text-primary">{suite.heatmap.profitable_days_pct}%</span>
                （{suite.heatmap.profitable_days} / {suite.heatmap.total_days} 天）
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-center text-t2 num">
                <thead>
                  <tr className="border-b border-white/[0.08] text-t1 text-muted-foreground">
                    <th className="py-2 px-2 text-left">年份</th>
                    {MONTHS.map((m) => (
                      <th key={m} className="py-2 px-1.5">{m}月</th>
                    ))}
                    <th className="py-2 px-2 text-right">年度</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06]">
                  {suite.heatmap.rows.map((row) => (
                    <tr key={row.year}>
                      <td className="py-2 px-2 text-left font-semibold text-foreground">{row.year}</td>
                      {MONTHS.map((m) => {
                        const v = row.months[m];
                        if (v === null || v === undefined) {
                          return <td key={m} className="py-2 px-1.5 text-muted-foreground/40">—</td>;
                        }
                        const bg =
                          v >= 15
                            ? "bg-emerald-500/30 text-emerald-200"
                            : v > 0
                            ? "bg-emerald-500/14 text-emerald-300"
                            : v <= -15
                            ? "bg-rose-500/30 text-rose-200"
                            : "bg-rose-500/14 text-rose-300";
                        return (
                          <td key={m} className="p-1">
                            <div className={cn("rounded-md py-1.5 font-medium", bg)}>
                              {v > 0 ? `+${v.toFixed(1)}` : v.toFixed(1)}
                            </div>
                          </td>
                        );
                      })}
                      <td
                        className={cn(
                          "py-2 px-2 text-right font-bold",
                          (row.annual_pct ?? 0) >= 0 ? "text-up" : "text-down"
                        )}
                      >
                        {row.annual_pct !== null ? `${row.annual_pct >= 0 ? "+" : ""}${row.annual_pct.toFixed(1)}%` : "—"}
                      </td>
                    </tr>
                  ))}
                  {/* 統計列：平均 / 中位 / 收漲機率 */}
                  <tr className="border-t border-white/[0.14] bg-white/[0.02]">
                    <td className="py-2 px-2 text-left text-t1 text-muted-foreground">平均</td>
                    {MONTHS.map((m) => {
                      const v = suite.heatmap.month_stats[m]?.avg;
                      return (
                        <td key={m} className={cn("py-2 px-1", (v ?? 0) >= 0 ? "text-up" : "text-down")}>
                          {v !== null && v !== undefined ? `${v > 0 ? "+" : ""}${v.toFixed(1)}` : "—"}
                        </td>
                      );
                    })}
                    <td />
                  </tr>
                  <tr className="bg-white/[0.02]">
                    <td className="py-2 px-2 text-left text-t1 text-muted-foreground">收漲%</td>
                    {MONTHS.map((m) => {
                      const v = suite.heatmap.month_stats[m]?.win_rate;
                      return (
                        <td key={m} className="py-2 px-1 text-muted-foreground">
                          {v !== null && v !== undefined ? `${v}%` : "—"}
                        </td>
                      );
                    })}
                    <td />
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* ==================== 3. 多幣組合對比與相關性矩陣 ==================== */}
        {section === "compare" && suite && (
          <div className="space-y-4">
            <section className="panel p-4 flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-1.5">
                {(symbols.length > 0 ? symbols : []).map((s) => {
                  const selected = cmpSyms.includes(s.symbol);
                  return (
                    <button
                      key={s.symbol}
                      type="button"
                      onClick={() => toggleCmpSymbol(s.symbol)}
                      className={cn(
                        "h-7 rounded-lg border px-2.5 text-t2 font-medium cursor-pointer num",
                        selected
                          ? "border-primary bg-primary/18 text-primary font-semibold"
                          : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {s.base}
                    </button>
                  );
                })}
                <span className="ml-1 text-t1 text-muted-foreground">已選 {cmpSyms.length}/6</span>
              </div>
              <div className="flex gap-1.5">
                {[30, 90, 180, 365].map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => setCmpDays(d)}
                    className={cn(
                      "h-7 rounded-md px-2.5 text-t2 font-medium cursor-pointer num",
                      cmpDays === d ? "bg-primary/20 text-primary font-semibold" : "bg-white/[0.04] text-muted-foreground"
                    )}
                  >
                    {d} 天
                  </button>
                ))}
              </div>
            </section>

            <section className="panel p-4 space-y-3">
              <h2 className="text-t4 font-semibold text-foreground">
                正規化績效對比曲線（起點 ＝ 100 · 近 {cmpDays} 天真實 4H 收盤）
              </h2>
              <div className="h-[290px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={suite.compare.points}>
                    <CartesianGrid stroke="rgba(255,255,255,0.06)" strokeDasharray="3 3" />
                    <XAxis dataKey="t" tickFormatter={fmtShortDate} tick={{ fill: "#8a8d96", fontSize: 11 }} />
                    <YAxis domain={["auto", "auto"]} tick={{ fill: "#8a8d96", fontSize: 11 }} width={52} />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#141418",
                        border: "1px solid rgba(255,255,255,0.12)",
                        borderRadius: 10,
                        fontSize: 12,
                      }}
                      labelFormatter={(v) => new Date(Number(v)).toLocaleDateString("zh-TW")}
                    />
                    <Legend />
                    {suite.compare.symbols.map((sym, idx) => (
                      <Line
                        key={sym}
                        type="monotone"
                        dataKey={sym}
                        name={sym.replace("-USDT-SWAP", "")}
                        stroke={COMPARE_COLORS[idx % COMPARE_COLORS.length]}
                        strokeWidth={2}
                        dot={false}
                      />
                    ))}
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </section>

            <section className="panel p-4 space-y-2.5">
              <h2 className="text-t4 font-semibold text-foreground">兩兩 4H 對數報酬相關係數矩陣</h2>
              <div className="overflow-x-auto">
                <table className="w-full text-center text-t2 num">
                  <thead>
                    <tr className="border-b border-white/[0.08] text-t1 text-muted-foreground">
                      <th className="py-2 px-2 text-left">標的</th>
                      {suite.compare.symbols.map((s) => (
                        <th key={s} className="py-2 px-2">{s.replace("-USDT-SWAP", "")}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.06]">
                    {suite.compare.symbols.map((s1) => (
                      <tr key={s1}>
                        <td className="py-2 px-2 text-left font-semibold text-foreground">
                          {s1.replace("-USDT-SWAP", "")}
                        </td>
                        {suite.compare.symbols.map((s2) => {
                          const corr = suite.compare.correlation[s1]?.[s2] ?? 0;
                          return (
                            <td key={s2} className="p-1.5">
                              <div
                                className={cn(
                                  "rounded py-1 font-medium",
                                  s1 === s2
                                    ? "bg-white/[0.08] text-muted-foreground"
                                    : corr >= 0.75
                                    ? "bg-primary/22 text-primary"
                                    : "bg-emerald-500/15 text-emerald-300"
                                )}
                              >
                                {corr.toFixed(2)}
                              </div>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        )}

        {/* ==================== 4. 歷史極端壓力與爆倉事件庫 ==================== */}
        {section === "events" && suite && (
          <section className="panel p-4 space-y-3">
            <div>
              <h2 className="text-t4 font-semibold text-foreground">
                BTC 歷史極端巨震／清算壓力事件前 15 強（自動掃描近 5 年真實 OKX 資料）
              </h2>
              <p className="mt-0.5 text-t1 text-muted-foreground">
                依單日高低振幅排序，附當日收盤漲跌幅與當時資金費率，作為高倍槓桿與策略風控壓力測試基準。
              </p>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-t2 num [&_th]:whitespace-nowrap [&_td]:whitespace-nowrap">
                <thead>
                  <tr className="border-b border-white/[0.08] text-t1 text-muted-foreground">
                    <th className="py-2 px-2.5">日期 (UTC)</th>
                    <th className="py-2 px-2.5">事件性質</th>
                    <th className="py-2 px-2.5 text-right">單日振幅</th>
                    <th className="py-2 px-2.5 text-right">收盤漲跌</th>
                    <th className="py-2 px-2.5 text-right">最低 / 最高</th>
                    <th className="py-2 px-2.5 text-right">當日資金費率</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06]">
                  {suite.stress_events.map((ev) => (
                    <tr key={ev.date} className="hover:bg-white/[0.03]">
                      <td className="py-2 px-2.5 font-semibold text-foreground">{ev.date}</td>
                      <td className="py-2 px-2.5">
                        <span
                          className={cn(
                            "rounded px-2 py-0.5 text-t1 font-semibold",
                            ev.change_pct < 0 ? "bg-rose-500/15 text-rose-400" : "bg-emerald-500/15 text-emerald-400"
                          )}
                        >
                          {ev.direction}
                        </span>
                      </td>
                      <td className="py-2 px-2.5 text-right font-bold text-amber-300">{ev.amplitude_pct.toFixed(1)}%</td>
                      <td className={cn("py-2 px-2.5 text-right font-semibold", ev.change_pct >= 0 ? "text-up" : "text-down")}>
                        {ev.change_pct >= 0 ? "+" : ""}{ev.change_pct.toFixed(2)}%
                      </td>
                      <td className="py-2 px-2.5 text-right text-muted-foreground">
                        {ev.low.toLocaleString()} – {ev.high.toLocaleString()}
                      </td>
                      <td className="py-2 px-2.5 text-right">
                        {ev.funding_rate_pct >= 0 ? "+" : ""}{ev.funding_rate_pct.toFixed(4)}%
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* ==================== 5. 5 合 1 專業計算機 ==================== */}
        {section === "calc" && (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <section className="panel p-4 space-y-4 xl:col-span-6">
              <div className="flex flex-wrap gap-1.5">
                {(
                  [
                    { id: "kelly", label: "凱利倉位" },
                    { id: "position", label: "合約倉位與強平" },
                    { id: "risk", label: "期望值與連虧風險" },
                    { id: "funding", label: "資金費率年化" },
                  ] as const
                ).map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => setCalcMode(c.id)}
                    className={cn(
                      "h-8 rounded-lg border px-3 text-t2 font-medium cursor-pointer",
                      calcMode === c.id
                        ? "border-primary bg-primary/18 text-primary font-semibold"
                        : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {c.label}
                  </button>
                ))}
              </div>

              {calcMode === "kelly" && (
                <div className="space-y-3 text-t2">
                  <div className="grid grid-cols-3 gap-2.5">
                    <label className="space-y-1">
                      <span className="text-muted-foreground">總資金 (USDT)</span>
                      <input type="number" value={capital} onChange={(e) => setCapital(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">勝率 (%)</span>
                      <input type="number" min={1} max={99} value={winRate} onChange={(e) => setWinRate(Number(e.target.value) || 50)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">盈虧比 b</span>
                      <input type="number" step={0.1} value={payoff} onChange={(e) => setPayoff(Number(e.target.value) || 1)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num" />
                    </label>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-muted-foreground">分數凱利：</span>
                    {[
                      { v: 1, label: "全" },
                      { v: 0.5, label: "半 (推薦)" },
                      { v: 0.333, label: "1/3" },
                      { v: 0.25, label: "1/4" },
                    ].map((f) => (
                      <button
                        key={f.label}
                        type="button"
                        onClick={() => setKellyFrac(f.v)}
                        className={cn(
                          "h-7 rounded-md px-2.5 text-t2 cursor-pointer",
                          Math.abs(kellyFrac - f.v) < 0.02
                            ? "bg-primary/20 text-primary font-semibold"
                            : "bg-white/[0.05] text-muted-foreground"
                        )}
                      >
                        {f.label}
                      </button>
                    ))}
                  </div>
                  <div className="grid grid-cols-3 gap-2.5 border-t border-white/[0.07] pt-3">
                    <label className="space-y-1">
                      <span className="text-muted-foreground">進場價</span>
                      <input type="number" value={calcEntry} onChange={(e) => setCalcEntry(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">止損價</span>
                      <input type="number" value={calcStop} onChange={(e) => setCalcStop(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">槓桿 (僅影響保證金)</span>
                      <input type="number" min={1} max={50} value={calcLev} onChange={(e) => setCalcLev(Number(e.target.value) || 1)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num" />
                    </label>
                  </div>
                </div>
              )}

              {calcMode === "position" && (
                <div className="space-y-3 text-t2">
                  <div className="grid grid-cols-2 gap-2">
                    {(["long", "short"] as const).map((s) => (
                      <button
                        key={s}
                        type="button"
                        onClick={() => setCalcSide(s)}
                        className={cn(
                          "h-8 rounded-lg border font-semibold cursor-pointer",
                          calcSide === s ? "border-primary bg-primary/18 text-primary" : "border-white/[0.08] bg-white/[0.03] text-muted-foreground"
                        )}
                      >
                        {s === "long" ? "做多" : "做空"}
                      </button>
                    ))}
                  </div>
                  <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                    <label className="space-y-1">
                      <span className="text-muted-foreground">保證金 (U)</span>
                      <input type="number" value={calcMargin} onChange={(e) => setCalcMargin(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">槓桿</span>
                      <input type="number" value={calcLev} onChange={(e) => setCalcLev(Number(e.target.value) || 1)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">進場價</span>
                      <input type="number" value={calcEntry} onChange={(e) => setCalcEntry(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">止盈價</span>
                      <input type="number" value={calcTp} onChange={(e) => setCalcTp(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">止損價</span>
                      <input type="number" value={calcStop} onChange={(e) => setCalcStop(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num" />
                    </label>
                  </div>
                </div>
              )}

              {calcMode === "risk" && (
                <div className="space-y-3 text-t2">
                  <div className="grid grid-cols-2 gap-2.5">
                    <label className="space-y-1">
                      <span className="text-muted-foreground">實測勝率 (%)</span>
                      <input type="number" min={1} max={99} value={winRate} onChange={(e) => setWinRate(Number(e.target.value) || 50)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">平均盈虧比 R</span>
                      <input type="number" step={0.1} value={payoff} onChange={(e) => setPayoff(Number(e.target.value) || 1)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num" />
                    </label>
                  </div>
                  <p className="text-t1 text-muted-foreground">
                    計算單筆期望值、連虧 5 / 10 筆發生機率與對應回撤。
                  </p>
                </div>
              )}

              {calcMode === "funding" && (
                <div className="space-y-3 text-t2">
                  <div className="grid grid-cols-2 gap-2.5">
                    <label className="space-y-1">
                      <span className="text-muted-foreground">名義倉位 (USDT)</span>
                      <input type="number" value={capital} onChange={(e) => setCapital(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-muted-foreground">單期 8H 資金費率 (%)</span>
                      <input type="number" step={0.005} value={fundingRate8h} onChange={(e) => setFundingRate8h(Number(e.target.value) || 0)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num" />
                    </label>
                  </div>
                </div>
              )}
            </section>

            {/* 計算結果面板 */}
            <section className="panel p-5 space-y-3 xl:col-span-6 num">
              <h2 className="text-t4 font-semibold text-foreground font-sans">即時算術結果</h2>
              {calcMode === "kelly" && (
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <div className="text-t1 text-muted-foreground">全凱利 / 調整後建議風險比例</div>
                    <div className="mt-0.5 text-xl font-bold text-primary">
                      {kellyResult.adjKPct.toFixed(2)}%
                    </div>
                    <div className="text-t1 text-muted-foreground">全凱利 {kellyResult.fullKPct.toFixed(2)}%</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">單筆止損預算</div>
                    <div className="mt-0.5 text-xl font-bold text-foreground">
                      {kellyResult.riskBudget.toFixed(2)} U
                    </div>
                    <div className="text-t1 text-muted-foreground">每筆期望值 {kellyResult.expectancyR >= 0 ? "+" : ""}{kellyResult.expectancyR.toFixed(3)}R</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">依止損換算名義倉位</div>
                    <div className="mt-0.5 text-base font-bold text-foreground">
                      {kellyResult.suggestedNotional.toLocaleString("en-US", { maximumFractionDigits: 2 })} USDT
                    </div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">{calcLev}x 所需保證金</div>
                    <div className="mt-0.5 text-base font-bold text-foreground">
                      {kellyResult.requiredMargin.toLocaleString("en-US", { maximumFractionDigits: 2 })} USDT
                    </div>
                  </div>
                </div>
              )}

              {calcMode === "position" && (
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <div className="text-t1 text-muted-foreground">倉位名義價值 / 數量</div>
                    <div className="mt-0.5 text-base font-bold text-foreground">{posResult.notional.toLocaleString()} USDT</div>
                    <div className="text-t1 text-muted-foreground">{posResult.qty.toFixed(4)} 單位</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">預估強平價</div>
                    <div className="mt-0.5 text-base font-bold text-amber-300">{posResult.liqPrice.toFixed(2)}</div>
                    <div className="text-t1 text-muted-foreground">淨風報比 {posResult.rr.toFixed(2)} : 1</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">止盈淨利（扣 10bps 來回費）</div>
                    <div className="mt-0.5 text-base font-bold text-up">+{posResult.tpPnl.toFixed(2)} USDT</div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">止損淨損（含費 {posResult.fee.toFixed(2)} U）</div>
                    <div className="mt-0.5 text-base font-bold text-down">{posResult.slPnl.toFixed(2)} USDT</div>
                  </div>
                </div>
              )}

              {calcMode === "risk" && (
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <div className="text-t1 text-muted-foreground">單筆期望值 (EV)</div>
                    <div className={cn("mt-0.5 text-xl font-bold", kellyResult.expectancyR >= 0 ? "text-up" : "text-down")}>
                      {kellyResult.expectancyR >= 0 ? "+" : ""}{kellyResult.expectancyR.toFixed(3)} R
                    </div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">損益平衡最低勝率</div>
                    <div className="mt-0.5 text-xl font-bold text-foreground">
                      {(100 / (1 + Math.max(payoff, 0.01))).toFixed(1)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">連續 5 筆虧損機率</div>
                    <div className="mt-0.5 text-base font-bold text-amber-300">
                      {(Math.pow(1 - winRate / 100, 5) * 100).toFixed(2)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">連續 10 筆虧損機率</div>
                    <div className="mt-0.5 text-base font-bold text-rose-400">
                      {(Math.pow(1 - winRate / 100, 10) * 100).toFixed(3)}%
                    </div>
                  </div>
                </div>
              )}

              {calcMode === "funding" && (
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <div className="text-t1 text-muted-foreground">單日費率（3 期）</div>
                    <div className="mt-0.5 text-base font-bold text-foreground">
                      {(fundingRate8h * 3).toFixed(4)}% ({((capital * fundingRate8h * 3) / 100).toFixed(2)} U/日)
                    </div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">年化簡單 APR</div>
                    <div className="mt-0.5 text-xl font-bold text-primary">
                      {(fundingRate8h * 3 * 365).toFixed(2)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">30 天累計費用／收益</div>
                    <div className="mt-0.5 text-base font-bold text-foreground">
                      {((capital * fundingRate8h * 90) / 100).toFixed(2)} USDT
                    </div>
                  </div>
                  <div>
                    <div className="text-t1 text-muted-foreground">365 天累計費用／收益</div>
                    <div className="mt-0.5 text-base font-bold text-up">
                      {((capital * fundingRate8h * 1095) / 100).toFixed(2)} USDT
                    </div>
                  </div>
                </div>
              )}
            </section>
          </div>
        )}
      </div>
    </AppShell>
  );
}
