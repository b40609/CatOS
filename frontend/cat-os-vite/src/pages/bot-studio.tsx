import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Bot, Layers, Play, Scale, ShieldAlert, TrendingUp } from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { ResearchToolsSubNav } from "@/components/catos/section-subnav";
import {
  fetchProCatalog,
  postProBotSimulate,
  type ProBotSimulateResponse,
  type ProSymbolMeta,
} from "@/adapters/pro-analytics-adapter";
import { ACCENT_PALETTE, usePersonalOs } from "@/state/personalOsStore";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/bot-studio")({
  component: BotStudioPage,
});

type BotType = "GRID" | "DCA" | "NEUTRAL";

interface GridLadderRow {
  level: number;
  price: number;
  side: "SELL" | "BUY" | "CURRENT";
  order_usdt: number;
}

interface DcaLayerRow {
  layer: string;
  trigger_price: number;
  order_usdt: number;
  avg_entry: number;
}

interface NeutralLeaderRow {
  symbol: string;
  base: string;
  apr_30d_pct: number;
  positive_ratio_pct: number;
  latest_rate_pct: number;
}

const GRID_PRESETS = [
  { id: "conservative", name: "保守", desc: "寬區間低槓桿，守得住單邊波動", rangePct: 0.14, grids: 20, lev: 2 },
  { id: "balanced", name: "平衡", desc: "收益與回撤折衷，主流設定", rangePct: 0.09, grids: 18, lev: 3 },
  { id: "aggressive", name: "積極", desc: "密格高周轉，回撤風險同步放大", rangePct: 0.06, grids: 24, lev: 5 },
];

const DCA_PRESETS = [
  { id: "conservative", name: "保守", desc: "5 層安全單 · 首次加碼價差 2% · 止盈 1.5%", safety: 5, step: 2.0, tp: 1.5, lev: 2 },
  { id: "balanced", name: "平衡", desc: "6 層安全單 · 首次加碼價差 1.5% · 止盈 1.2%", safety: 6, step: 1.5, tp: 1.2, lev: 3 },
  { id: "aggressive", name: "積極", desc: "8 層安全單 · 首次加碼價差 1% · 止盈 1%", safety: 8, step: 1.0, tp: 1.0, lev: 5 },
];

function fmtDate(ts: number) {
  const d = new Date(ts);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

function BotStudioPage() {
  const accentColor = usePersonalOs((s) => s.accentColor);
  const accentHex = (ACCENT_PALETTE[accentColor] || ACCENT_PALETTE.amber).hex;

  const [botType, setBotType] = useState<BotType>("GRID");
  const [symbols, setSymbols] = useState<ProSymbolMeta[]>([]);
  const [symbol, setSymbol] = useState("BTC-USDT-SWAP");
  const [investment, setInvestment] = useState(1000);
  const [leverage, setLeverage] = useState(3);
  const [days, setDays] = useState(30);

  // Grid state
  const [gridPreset, setGridPreset] = useState("balanced");
  const [grids, setGrids] = useState(18);
  const [spacing, setSpacing] = useState<"GEO" | "ARITH">("GEO");
  const [rangePct, setRangePct] = useState(0.09);

  // DCA state
  const [dcaPreset, setDcaPreset] = useState("balanced");
  const [safetyOrders, setSafetyOrders] = useState(6);
  const [stepPct, setStepPct] = useState(1.5);
  const [tpPct, setTpPct] = useState(1.2);
  const [volScale, setVolScale] = useState(1.5);

  const [result, setResult] = useState<ProBotSimulateResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchProCatalog()
      .then((c) => setSymbols(c.symbols.filter((s) => s.kind === "swap")))
      .catch(() => {});
  }, []);

  const currentPrice =
    symbols.find((s) => s.symbol === symbol)?.last_close ?? result?.current_price ?? 60000;

  const runSimulation = () => {
    setLoading(true);
    setError(null);
    const body =
      botType === "GRID"
        ? {
            bot_type: "GRID" as const,
            symbol,
            investment_usdt: investment,
            leverage,
            days,
            lower: Number((currentPrice * (1 - rangePct)).toFixed(4)),
            upper: Number((currentPrice * (1 + rangePct)).toFixed(4)),
            grids,
            spacing,
          }
        : botType === "DCA"
        ? {
            bot_type: "DCA" as const,
            symbol,
            investment_usdt: investment,
            leverage,
            days,
            safety_orders: safetyOrders,
            step_pct: stepPct,
            tp_pct: tpPct,
            volume_scale: volScale,
          }
        : {
            bot_type: "NEUTRAL" as const,
            symbol,
            investment_usdt: investment,
            leverage: Math.min(leverage, 3),
            days: Math.max(days, 30),
          };

    postProBotSimulate(body)
      .then((res) => setResult(res))
      .catch((err: Error) => setError(err.message || "模擬回測失敗"))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (symbols.length > 0) {
      runSimulation();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [botType, symbol, symbols.length]);

  const applyGridPreset = (id: string) => {
    const p = GRID_PRESETS.find((x) => x.id === id);
    if (!p) return;
    setGridPreset(id);
    setRangePct(p.rangePct);
    setGrids(p.grids);
    setLeverage(p.lev);
  };

  const applyDcaPreset = (id: string) => {
    const p = DCA_PRESETS.find((x) => x.id === id);
    if (!p) return;
    setDcaPreset(id);
    setSafetyOrders(p.safety);
    setStepPct(p.step);
    setTpPct(p.tp);
    setLeverage(p.lev);
  };

  const ladder = (result?.preview?.ladder as GridLadderRow[] | undefined) ?? [];
  const dcaLayers = (result?.preview?.layers as DcaLayerRow[] | undefined) ?? [];
  const neutralBoard = (result?.preview?.leaderboard as NeutralLeaderRow[] | undefined) ?? [];

  return (
    <AppShell>
      <ResearchToolsSubNav active="bot-studio" />
      <div className="space-y-4">
        {/* 頂部機型選擇 */}
        <section className="panel p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold text-foreground flex items-center gap-2">
                <Bot className="size-4.5 text-primary" />
                <span>Bot 工作室</span>
              </h1>
              <p className="mt-0.5 text-t2 text-muted-foreground">
                對標 Sentrix 3 步驟建機與即時回測引擎：以本機授權 OKX 歷史 K 線與真實資金費率逐根撮合回測（純研究模擬，不發送真實委託）。
              </p>
            </div>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.10] bg-white/[0.04] px-3 py-1 text-t1 text-muted-foreground">
              <ShieldAlert className="size-3.5 text-primary" />
              <span>離線研究沙盒 · 零實盤下單</span>
            </span>
          </div>

          <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
            {(
              [
                { id: "GRID", title: "網格機器人", desc: "區間內自動低買高賣，含價格梯預覽與真實 K 線回測", icon: Layers },
                { id: "DCA", title: "定投／馬丁機器人", desc: "下跌分批加倉攤平成本、反彈一次止盈，含逐層加倉表", icon: TrendingUp },
                { id: "NEUTRAL", title: "市場中性（費率套利）", desc: "現貨多＋永續空對沖方向風險，以真實 OKX 歷史費率實算", icon: Scale },
              ] as const
            ).map((item) => {
              const Icon = item.icon;
              const active = botType === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setBotType(item.id)}
                  className={cn(
                    "flex items-start gap-2.5 rounded-xl border p-3 text-left transition-colors cursor-pointer",
                    active
                      ? "border-primary/75 bg-primary/[0.10]"
                      : "border-white/[0.08] bg-white/[0.02] hover:bg-white/[0.05]"
                  )}
                >
                  <Icon className={cn("mt-0.5 size-4 shrink-0", active ? "text-primary" : "text-muted-foreground")} />
                  <div>
                    <div className="text-t3 font-semibold text-foreground">{item.title}</div>
                    <div className="mt-0.5 text-t1 text-muted-foreground leading-snug">{item.desc}</div>
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        {/* 左側參數設定 ＋ 右側預覽與回測結果 */}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* 左側參數表單 */}
          <section className="panel p-4 space-y-4 xl:col-span-5">
            {/* Step 1: 選擇幣種 */}
            <div className="space-y-2">
              <div className="text-t3 font-semibold text-foreground">選擇幣種（本機真實 OKX 資料）</div>
              <div className="flex flex-wrap gap-1.5">
                {(symbols.length > 0
                  ? symbols
                  : [{ symbol: "BTC-USDT-SWAP", base: "BTC" }, { symbol: "ETH-USDT-SWAP", base: "ETH" }, { symbol: "SOL-USDT-SWAP", base: "SOL" }]
                ).map((s) => (
                  <button
                    key={s.symbol}
                    type="button"
                    onClick={() => setSymbol(s.symbol)}
                    className={cn(
                      "h-7 rounded-lg border px-2.5 text-t2 font-medium transition-colors cursor-pointer num",
                      symbol === s.symbol
                        ? "border-primary bg-primary/18 text-primary font-semibold"
                        : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {s.base}
                  </button>
                ))}
              </div>
            </div>

            {/* Step 2: 推薦方案與參數 */}
            {botType === "GRID" && (
              <div className="space-y-3 border-t border-white/[0.07] pt-3">
                <div className="text-t3 font-semibold text-foreground">網格方案與參數</div>
                <div className="grid grid-cols-3 gap-2">
                  {GRID_PRESETS.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => applyGridPreset(p.id)}
                      className={cn(
                        "rounded-xl border p-2.5 text-left transition-colors cursor-pointer",
                        gridPreset === p.id
                          ? "border-primary/75 bg-primary/[0.10]"
                          : "border-white/[0.08] bg-white/[0.02] hover:bg-white/[0.05]"
                      )}
                    >
                      <div className="text-t2 font-semibold text-foreground">{p.name}</div>
                      <div className="mt-0.5 text-t1 text-muted-foreground">±{(p.rangePct * 100).toFixed(0)}% · {p.grids} 格 · {p.lev}x</div>
                    </button>
                  ))}
                </div>
                <div className="grid grid-cols-3 gap-2.5">
                  <label className="space-y-1 text-t2">
                    <span className="text-muted-foreground">區間寬度 ±%</span>
                    <input
                      type="number"
                      min={2}
                      max={40}
                      step={1}
                      value={Math.round(rangePct * 100)}
                      onChange={(e) => setRangePct(Math.max(0.02, Number(e.target.value) / 100))}
                      className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-2.5 py-1.5 text-t3 text-foreground num outline-none focus:border-primary"
                    />
                  </label>
                  <label className="space-y-1 text-t2">
                    <span className="text-muted-foreground">網格數量</span>
                    <input
                      type="number"
                      min={4}
                      max={60}
                      value={grids}
                      onChange={(e) => setGrids(Math.max(4, Math.min(60, Number(e.target.value) || 12)))}
                      className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-2.5 py-1.5 text-t3 text-foreground num outline-none focus:border-primary"
                    />
                  </label>
                  <label className="space-y-1 text-t2">
                    <span className="text-muted-foreground">間距模式</span>
                    <select
                      value={spacing}
                      onChange={(e) => setSpacing(e.target.value as "GEO" | "ARITH")}
                      className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-2 py-1.5 text-t3 text-foreground outline-none focus:border-primary"
                    >
                      <option value="GEO" className="bg-[#121216]">等比 (GEO)</option>
                      <option value="ARITH" className="bg-[#121216]">等差 (ARITH)</option>
                    </select>
                  </label>
                </div>
              </div>
            )}

            {botType === "DCA" && (
              <div className="space-y-3 border-t border-white/[0.07] pt-3">
                <div className="text-t3 font-semibold text-foreground">馬丁定投參數</div>
                <div className="grid grid-cols-3 gap-2">
                  {DCA_PRESETS.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => applyDcaPreset(p.id)}
                      className={cn(
                        "rounded-xl border p-2.5 text-left transition-colors cursor-pointer",
                        dcaPreset === p.id
                          ? "border-primary/75 bg-primary/[0.10]"
                          : "border-white/[0.08] bg-white/[0.02] hover:bg-white/[0.05]"
                      )}
                    >
                      <div className="text-t2 font-semibold text-foreground">{p.name}</div>
                      <div className="mt-0.5 text-t1 text-muted-foreground">{p.safety} 單 · {p.tp}% 止盈</div>
                    </button>
                  ))}
                </div>
                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                  <label className="space-y-1 text-t2">
                    <span className="text-muted-foreground">安全單數</span>
                    <input type="number" min={1} max={10} value={safetyOrders} onChange={(e) => setSafetyOrders(Number(e.target.value) || 5)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-2.5 py-1.5 text-t3 num" />
                  </label>
                  <label className="space-y-1 text-t2">
                    <span className="text-muted-foreground">首次加碼價差（%）</span>
                    <input type="number" min={0.5} max={10} step={0.1} value={stepPct} onChange={(e) => setStepPct(Number(e.target.value) || 1.5)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-2.5 py-1.5 text-t3 num" />
                  </label>
                  <label className="space-y-1 text-t2">
                    <span className="text-muted-foreground">止盈目標 %</span>
                    <input type="number" min={0.4} max={15} step={0.1} value={tpPct} onChange={(e) => setTpPct(Number(e.target.value) || 1.2)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-2.5 py-1.5 text-t3 num" />
                  </label>
                  <label className="space-y-1 text-t2">
                    <span className="text-muted-foreground">加倉倍數</span>
                    <input type="number" min={1} max={2.5} step={0.1} value={volScale} onChange={(e) => setVolScale(Number(e.target.value) || 1.5)} className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-2.5 py-1.5 text-t3 num" />
                  </label>
                </div>
              </div>
            )}

            {/* 投入資金、槓桿與回測視窗 */}
            <div className="space-y-3 border-t border-white/[0.07] pt-3">
              <div className="grid grid-cols-2 gap-3">
                <label className="space-y-1 text-t2">
                  <span className="text-muted-foreground">投入資金 (USDT)</span>
                  <input
                    type="number"
                    min={50}
                    step={50}
                    value={investment}
                    onChange={(e) => setInvestment(Math.max(50, Number(e.target.value) || 500))}
                    className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 font-semibold num outline-none focus:border-primary"
                  />
                  <div className="flex gap-1 pt-1">
                    {[100, 500, 1000, 5000].map((v) => (
                      <button
                        key={v}
                        type="button"
                        onClick={() => setInvestment(v)}
                        className="rounded bg-white/[0.06] px-2 py-0.5 text-t1 text-muted-foreground hover:text-foreground cursor-pointer num"
                      >
                        {v}
                      </button>
                    ))}
                  </div>
                </label>

                <div className="space-y-1 text-t2">
                  <div className="flex justify-between">
                    <span className="text-muted-foreground">槓桿倍數</span>
                    <span className="font-semibold text-primary num">{botType === "NEUTRAL" ? Math.min(leverage, 3) : leverage}x</span>
                  </div>
                  <input
                    type="range"
                    min={1}
                    max={botType === "NEUTRAL" ? 3 : 10}
                    value={botType === "NEUTRAL" ? Math.min(leverage, 3) : leverage}
                    onChange={(e) => setLeverage(Number(e.target.value))}
                    className="w-full accent-primary cursor-pointer"
                  />
                  <div className="flex justify-between text-t1 text-muted-foreground num">
                    <span>1x</span>
                    <span>{botType === "NEUTRAL" ? "2x" : "5x"}</span>
                    <span>{botType === "NEUTRAL" ? "3x" : "10x"}</span>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-t2 text-muted-foreground whitespace-nowrap">歷史回測天數</span>
                <div className="flex flex-wrap gap-1">
                  {[15, 30, 90, 180].map((d) => (
                    <button
                      key={d}
                      type="button"
                      onClick={() => setDays(d)}
                      className={cn(
                        "h-7 rounded-md px-2.5 text-t2 font-medium cursor-pointer num whitespace-nowrap",
                        days === d ? "bg-primary/20 text-primary font-semibold" : "bg-white/[0.05] text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {d} 天
                    </button>
                  ))}
                </div>
              </div>

              <button
                type="button"
                onClick={runSimulation}
                disabled={loading}
                className="catos-cta-pill flex h-10 w-full items-center justify-center gap-2 rounded-xl text-t3 font-semibold transition-all cursor-pointer disabled:opacity-60"
              >
                <Play className="size-4" />
                <span>{loading ? "執行真實歷史回測中…" : `立即預覽並回測近 ${days} 天`}</span>
              </button>
            </div>
          </section>

          {/* 右側：真實歷史回測曲線 ＋ 價格梯／加倉預覽／費率排行 */}
          <section className="flex min-w-0 flex-col gap-4 xl:col-span-7">
            {error && (
              <div className="panel border-rose-500/35 bg-rose-500/10 p-3 text-t3 text-rose-300">
                {error}
              </div>
            )}

            {/* 還沒跑回測：結果欄用一張空狀態面板撐滿，與左欄等高，不留一片空白 */}
            {!result && (
              <div className="panel flex min-h-[16rem] flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
                <div className="text-t4 font-semibold text-foreground">回測結果會顯示在這裡</div>
                <p className="max-w-md text-t3 text-muted-foreground">
                  左邊選好幣種、方案與資金後按「立即預覽並回測」，這裡會列出收益、年化、最大回撤，以及
                  {botType === "GRID" ? "網格價格梯" : botType === "DCA" ? "馬丁加倉表" : "費率排行"}
                  預覽。全程只用本機 OKX 歷史資料試算，不會送出委託。
                </p>
              </div>
            )}

            {result && (
              <>
                {/* 回測 KPI 帶 */}
                <div className="panel p-4 space-y-4">
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 border-b border-white/[0.07] pb-3.5 num">
                    <div>
                      <div className="text-t1 text-muted-foreground">近 {result.days} 天收益</div>
                      <div className={cn("mt-0.5 text-base font-bold", result.backtest.pnl_usdt >= 0 ? "text-up" : "text-down")}>
                        {result.backtest.pnl_usdt >= 0 ? "+" : ""}
                        {result.backtest.pnl_usdt.toFixed(2)} USDT
                      </div>
                      <div className="text-t1 text-muted-foreground">
                        {result.backtest.pnl_pct >= 0 ? "+" : ""}
                        {result.backtest.pnl_pct.toFixed(2)}%
                      </div>
                    </div>
                    <div>
                      <div className="text-t1 text-muted-foreground">換算年化 APR</div>
                      <div className={cn("mt-0.5 text-base font-bold", result.backtest.apr_pct >= 0 ? "text-up" : "text-down")}>
                        {result.backtest.apr_pct >= 0 ? "+" : ""}
                        {result.backtest.apr_pct.toFixed(1)}%
                      </div>
                      <div className="text-t1 text-muted-foreground">含保守手續費</div>
                    </div>
                    <div>
                      <div className="text-t1 text-muted-foreground">最大回撤 MDD</div>
                      <div className="mt-0.5 text-base font-bold text-down">
                        {result.backtest.max_drawdown_pct.toFixed(2)}%
                      </div>
                      <div className="text-t1 text-muted-foreground">
                        估強平價 {String(result.preview.est_liq_price ?? "對沖")}
                      </div>
                    </div>
                    <div>
                      <div className="text-t1 text-muted-foreground">
                        {botType === "NEUTRAL" ? "結算期數 / 正費率比" : "成交筆數 / 完成循環"}
                      </div>
                      <div className="mt-0.5 text-base font-bold text-foreground">
                        {botType === "NEUTRAL"
                          ? `${result.backtest.cycles} 期`
                          : `${result.backtest.trades} / ${result.backtest.cycles}`}
                      </div>
                      <div className="text-t1 text-muted-foreground">
                        {botType === "NEUTRAL"
                          ? `正費率 ${String(result.preview.positive_periods_pct ?? "—")}%`
                          : `現價 ${result.current_price}`}
                      </div>
                    </div>
                  </div>

                  {/* 權益曲線圖 */}
                  <div className="h-[220px] w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={result.backtest.equity}>
                        <defs>
                          <linearGradient id="botEqGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor={accentHex} stopOpacity={0.35} />
                            <stop offset="95%" stopColor={accentHex} stopOpacity={0.02} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid stroke="rgba(255,255,255,0.06)" strokeDasharray="3 3" />
                        <XAxis
                          dataKey="t"
                          tickFormatter={fmtDate}
                          tick={{ fill: "#8a8d96", fontSize: 11 }}
                          axisLine={{ stroke: "rgba(255,255,255,0.08)" }}
                        />
                        <YAxis
                          domain={["auto", "auto"]}
                          tick={{ fill: "#8a8d96", fontSize: 11 }}
                          axisLine={{ stroke: "rgba(255,255,255,0.08)" }}
                          width={64}
                        />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: "#141418",
                            border: "1px solid rgba(255,255,255,0.12)",
                            borderRadius: 10,
                            fontSize: 12,
                          }}
                          labelFormatter={(v) => new Date(Number(v)).toLocaleString("zh-TW")}
                        />
                        <Area
                          type="monotone"
                          dataKey="equity"
                          stroke={accentHex}
                          strokeWidth={2}
                          fill="url(#botEqGrad)"
                          isAnimationActive={false}
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                {/* 機型專屬預覽明細 */}
                <div className="panel p-4">
                  {botType === "GRID" && (
                    <div className="space-y-2.5">
                      <div className="flex items-center justify-between text-t3 font-semibold text-foreground">
                        <span>價格梯預覽（共 {ladder.length} 檔 · 每格 {String(result.preview.per_grid_usdt)} USDT）</span>
                        <span className="text-t1 text-muted-foreground num">
                          區間 {String(result.preview.lower)} – {String(result.preview.upper)}
                        </span>
                      </div>
                      <div className="max-h-60 overflow-y-auto custom-scrollbar divide-y divide-white/[0.05] text-t2 num">
                        {ladder.map((row) => (
                          <div key={row.level} className="flex items-center justify-between py-1.5 px-2">
                            <span className="text-muted-foreground">#{row.level}</span>
                            <span className="font-medium text-foreground">{row.price}</span>
                            <span
                              className={cn(
                                "rounded px-2 py-0.5 text-t1 font-semibold",
                                row.side === "SELL"
                                  ? "bg-rose-500/15 text-rose-400"
                                  : row.side === "BUY"
                                  ? "bg-emerald-500/15 text-emerald-400"
                                  : "bg-primary/20 text-primary"
                              )}
                            >
                              {row.side === "SELL" ? "賣單" : row.side === "BUY" ? "買單" : "現價帶"}
                            </span>
                            <span className="text-muted-foreground">{row.order_usdt} U</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {botType === "DCA" && (
                    <div className="space-y-2.5">
                      <div className="text-t3 font-semibold text-foreground">
                        馬丁加倉預覽表（首單＋{safetyOrders} 層安全單）
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-t2 num">
                          <thead>
                            <tr className="border-b border-white/[0.08] text-t1 text-muted-foreground">
                              <th className="py-1.5">層級</th>
                              <th className="py-1.5 text-right">觸發價</th>
                              <th className="py-1.5 text-right">投入金額 (USDT)</th>
                              <th className="py-1.5 text-right">累計均價</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-white/[0.05]">
                            {dcaLayers.map((lv) => (
                              <tr key={lv.layer}>
                                <td className="py-1.5 font-semibold text-foreground">{lv.layer}</td>
                                <td className="py-1.5 text-right">{lv.trigger_price}</td>
                                <td className="py-1.5 text-right text-primary">{lv.order_usdt}</td>
                                <td className="py-1.5 text-right text-muted-foreground">{lv.avg_entry}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  {botType === "NEUTRAL" && (
                    <div className="space-y-2.5">
                      <div className="text-t3 font-semibold text-foreground">
                        本機 10 檔真實 OKX 30 日年化資金費率排行（點擊直接切換回測）
                      </div>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {neutralBoard.map((item) => (
                          <button
                            key={item.symbol}
                            type="button"
                            onClick={() => setSymbol(item.symbol)}
                            className={cn(
                              "flex items-center justify-between rounded-xl border p-2.5 text-left transition-colors cursor-pointer num",
                              item.symbol === symbol
                                ? "border-primary/70 bg-primary/[0.10]"
                                : "border-white/[0.08] bg-white/[0.02] hover:bg-white/[0.05]"
                            )}
                          >
                            <div>
                              <div className="text-t3 font-semibold text-foreground">{item.base} 現貨多＋永續空</div>
                              <div className="text-t1 text-muted-foreground">正費率期占比 {item.positive_ratio_pct}%</div>
                            </div>
                            <div className="text-right">
                              <div className={cn("text-t3 font-bold", item.apr_30d_pct >= 0 ? "text-up" : "text-down")}>
                                {item.apr_30d_pct >= 0 ? "+" : ""}
                                {item.apr_30d_pct}%
                              </div>
                              <div className="text-t1 text-muted-foreground">30D 年化</div>
                            </div>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </>
            )}
          </section>
        </div>
      </div>
    </AppShell>
  );
}
