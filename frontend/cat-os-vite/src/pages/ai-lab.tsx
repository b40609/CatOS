import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  ChevronDown,
  FileText,
  Plus,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { ResearchToolsSubNav } from "@/components/catos/section-subnav";
import {
  fetchProCatalog,
  fetchProRadar,
  fetchProSmcAnalysis,
  postProPlanScore,
  type ProPlanScoreResponse,
  type ProRadarRow,
  type ProSmcResponse,
  type ProSymbolMeta,
} from "@/adapters/pro-analytics-adapter";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/ai-lab")({
  component: AiLabPage,
});

type LabTab = "smc" | "plan" | "brief";

interface BriefClaim {
  id: string;
  createdAt: string;
  symbol: string;
  direction: "偏多" | "偏空" | "震盪";
  basisPrice: number;
  thesis: string;
  status: "待對帳" | "命中" | "未命中";
}

const CLAIMS_KEY = "catos_pro_brief_claims_v1";

function loadClaims(): BriefClaim[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(CLAIMS_KEY);
    return raw ? (JSON.parse(raw) as BriefClaim[]) : [];
  } catch {
    return [];
  }
}

function AiLabPage() {
  const [tab, setTab] = useState<LabTab>("smc");
  const [symbols, setSymbols] = useState<ProSymbolMeta[]>([]);
  const [radarRows, setRadarRows] = useState<ProRadarRow[]>([]);

  // SMC state
  const [smcSym, setSmcSym] = useState("BTC-USDT-SWAP");
  const [smcInterval, setSmcInterval] = useState("4H");
  const [smcData, setSmcData] = useState<ProSmcResponse | null>(null);
  const [smcLoading, setSmcLoading] = useState(false);
  const [smcError, setSmcError] = useState<string | null>(null);
  const [openAccordions, setOpenAccordions] = useState<Record<string, boolean>>({
    plan: true,
    confluence: true,
    technicals: false,
    scenarios: true,
    risks: true,
    narrative: true,
  });

  // Plan 8-factor review state
  const [planSym, setPlanSym] = useState("BTC-USDT-SWAP");
  const [planSide, setPlanSide] = useState<"long" | "short">("long");
  const [entryStr, setEntryStr] = useState("60000");
  const [tpList, setTpList] = useState<string[]>(["63000"]);
  const [slStr, setSlStr] = useState("58500");
  const [leverage, setLeverage] = useState(5);
  const [margin, setMargin] = useState("500");
  const [planRes, setPlanRes] = useState<ProPlanScoreResponse | null>(null);
  const [planLoading, setPlanLoading] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);

  // Brief & reconciliation claims
  const [claims, setClaims] = useState<BriefClaim[]>(loadClaims);
  const [claimSym, setClaimSym] = useState("BTC-USDT-SWAP");
  const [claimDir, setClaimDir] = useState<"偏多" | "偏空" | "震盪">("偏多");
  const [claimThesis, setClaimThesis] = useState("");

  useEffect(() => {
    fetchProCatalog()
      .then((c) => {
        const swaps = c.symbols.filter((s) => s.kind === "swap");
        setSymbols(swaps);
        const btc = swaps.find((s) => s.symbol === "BTC-USDT-SWAP") || swaps[0];
        if (btc?.last_close) {
          setEntryStr(btc.last_close.toFixed(2));
          setTpList([(btc.last_close * 1.045).toFixed(2)]);
          setSlStr((btc.last_close * 0.98).toFixed(2));
        }
      })
      .catch(() => {});
    fetchProRadar("all")
      .then((r) => setRadarRows(r.all_rows))
      .catch(() => {});
  }, []);

  const runSmc = (sym = smcSym, iv = smcInterval) => {
    setSmcLoading(true);
    setSmcError(null);
    fetchProSmcAnalysis(sym, iv)
      .then((d) => setSmcData(d))
      .catch((err: Error) => setSmcError(err.message || "結構分析失敗"))
      .finally(() => setSmcLoading(false));
  };

  useEffect(() => {
    runSmc(smcSym, smcInterval);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fillLatestPrice = (sym = planSym, side = planSide) => {
    const meta = symbols.find((s) => s.symbol === sym);
    const p = meta?.last_close;
    if (!p) return;
    setEntryStr(String(p));
    if (side === "long") {
      setTpList([Number((p * 1.045).toFixed(4)).toString()]);
      setSlStr(Number((p * 0.98).toFixed(4)).toString());
    } else {
      setTpList([Number((p * 0.955).toFixed(4)).toString()]);
      setSlStr(Number((p * 1.02).toFixed(4)).toString());
    }
  };

  const runPlanScore = (e?: React.FormEvent) => {
    e?.preventDefault();
    const entry = Number(entryStr);
    const sl = Number(slStr);
    const tps = tpList.map(Number).filter((x) => Number.isFinite(x) && x > 0);
    const marginVal = Number(margin);
    if (!entry || !sl || tps.length === 0 || !marginVal) {
      setPlanError("請完整填入進場價、止盈價、止損價與保證金。");
      return;
    }
    setPlanLoading(true);
    setPlanError(null);
    postProPlanScore({
      symbol: planSym,
      side: planSide,
      entry,
      stop_loss: sl,
      take_profits: tps,
      leverage,
      margin_usdt: marginVal,
      fee_bps: 5,
    })
      .then((res) => setPlanRes(res))
      .catch((err: Error) => setPlanError(err.message || "評分失敗"))
      .finally(() => setPlanLoading(false));
  };

  const saveClaims = (next: BriefClaim[]) => {
    setClaims(next);
    try {
      localStorage.setItem(CLAIMS_KEY, JSON.stringify(next));
    } catch {}
  };

  const addClaim = (e: React.FormEvent) => {
    e.preventDefault();
    if (!claimThesis.trim()) return;
    const p = symbols.find((s) => s.symbol === claimSym)?.last_close ?? 0;
    const item: BriefClaim = {
      id: `cl-${Date.now()}`,
      createdAt: new Date().toLocaleString("zh-TW"),
      symbol: claimSym,
      direction: claimDir,
      basisPrice: p,
      thesis: claimThesis.trim(),
      status: "待對帳",
    };
    saveClaims([item, ...claims].slice(0, 30));
    setClaimThesis("");
  };

  const toggleAccordion = (k: string) =>
    setOpenAccordions((prev) => ({ ...prev, [k]: !prev[k] }));

  return (
    <AppShell>
      <ResearchToolsSubNav active="ai-lab" />
      <div className="space-y-4">
        {/* 頂部導覽與模式選擇 */}
        <section className="panel p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold text-foreground flex items-center gap-2">
                <Sparkles className="size-4.5 text-primary" />
                <span>AI 結構分析與交易計畫檢查</span>
              </h1>
              <p className="mt-0.5 text-t2 text-muted-foreground">
                完整移植 Sentrix AI 分析引擎：6 匯流 8 指標 SMC 結構判讀、8 維加權計畫評分（含強平與扣費 R:R）及研究早報對帳日誌——100% 本機零點數消耗實算。
              </p>
            </div>
            <div className="inline-flex rounded-full border border-white/[0.08] bg-white/[0.04] p-0.5">
              {(
                [
                  { id: "smc", label: "SMC 圖表分析" },
                  { id: "plan", label: "8 維計畫審查" },
                  { id: "brief", label: "早報與對帳日誌" },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setTab(t.id)}
                  className={cn(
                    "h-8 rounded-full px-3.5 text-t2 font-medium transition-colors cursor-pointer",
                    tab === t.id
                      ? "bg-primary/20 text-primary font-semibold"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </div>
        </section>

        {/* ==================== TAB 1: SMC 即時結構分析 ==================== */}
        {tab === "smc" && (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <section className="panel p-4 space-y-4 xl:col-span-4">
              <div className="space-y-2">
                <div className="text-t3 font-semibold text-foreground">交易對</div>
                <div className="flex flex-wrap gap-1.5">
                  {(symbols.length > 0
                    ? symbols
                    : [{ symbol: "BTC-USDT-SWAP", base: "BTC", intervals: ["4H"] }]
                  ).map((s) => (
                    <button
                      key={s.symbol}
                      type="button"
                      onClick={() => {
                        setSmcSym(s.symbol);
                        const nextIv = s.intervals.includes(smcInterval) ? smcInterval : "4H";
                        setSmcInterval(nextIv);
                        runSmc(s.symbol, nextIv);
                      }}
                      className={cn(
                        "h-8 rounded-lg border px-2.5 text-t2 font-medium cursor-pointer num",
                        smcSym === s.symbol
                          ? "border-primary bg-primary/18 text-primary font-semibold"
                          : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {s.base}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-2">
                <div className="text-t3 font-semibold text-foreground">時間週期</div>
                <div className="flex gap-1.5">
                  {(symbols.find((s) => s.symbol === smcSym)?.intervals ?? ["4H"]).map((iv) => (
                    <button
                      key={iv}
                      type="button"
                      onClick={() => {
                        setSmcInterval(iv);
                        runSmc(smcSym, iv);
                      }}
                      className={cn(
                        "h-8 rounded-lg border px-3 text-t2 font-medium cursor-pointer num",
                        smcInterval === iv
                          ? "border-primary bg-primary/18 text-primary font-semibold"
                          : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {iv}
                    </button>
                  ))}
                </div>
              </div>

              <button
                type="button"
                onClick={() => runSmc(smcSym, smcInterval)}
                disabled={smcLoading}
                className="catos-cta-pill h-10 w-full rounded-xl text-t3 font-semibold cursor-pointer disabled:opacity-60"
              >
                {smcLoading ? "運算結構與匯流評分中…" : "立即執行結構分析"}
              </button>

              {smcData && (
                <div className="border-t border-white/[0.07] pt-3 space-y-2">
                  <div className="text-t2 font-semibold text-foreground">偵測到的型態</div>
                  <div className="space-y-1.5">
                    {smcData.patterns.map((p, idx) => (
                      <div key={idx} className="flex items-center justify-between rounded-lg bg-white/[0.03] px-2.5 py-2 text-t2">
                        <span className="font-medium text-foreground">{p.name}</span>
                        <span className="rounded bg-white/[0.07] px-1.5 py-0.5 text-t1 text-muted-foreground">
                          {p.category}
                        </span>
                      </div>
                    ))}
                  </div>

                  <button
                    type="button"
                    onClick={() => {
                      setPlanSym(smcData.symbol);
                      setPlanSide(smcData.side);
                      setEntryStr(String(smcData.price));
                      setTpList([String(smcData.plan.tp1), String(smcData.plan.tp2)]);
                      setSlStr(String(smcData.plan.stop_loss));
                      setTab("plan");
                    }}
                    className="mt-2 flex h-9 w-full items-center justify-center gap-1.5 rounded-xl border border-primary/40 bg-primary/10 text-t2 font-medium text-primary hover:bg-primary/20 cursor-pointer"
                  >
                    <span>帶入此價位至 8 維計畫審查</span>
                    <ArrowRight className="size-3.5" />
                  </button>
                </div>
              )}
            </section>

            {/* 右側 SMC 完整分析報告 */}
            <section className="space-y-3 xl:col-span-8">
              {smcError && (
                <div className="panel border-rose-500/35 bg-rose-500/10 p-4 text-t3 text-rose-300">{smcError}</div>
              )}
              {smcData && (
                <>
                  {/* 結構評分總覽 */}
                  <div className="panel p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-2.5">
                        <span className="text-lg font-bold text-foreground num">{smcData.symbol}</span>
                        <span className="rounded bg-white/[0.08] px-2 py-0.5 text-t1 font-medium num">{smcData.interval}</span>
                        <span
                          className={cn(
                            "rounded-full px-2.5 py-0.5 text-t2 font-semibold",
                            smcData.side === "long" ? "bg-emerald-500/15 text-emerald-400" : "bg-rose-500/15 text-rose-400"
                          )}
                        >
                          {smcData.side_zh} · {smcData.conviction}
                        </span>
                      </div>
                      <div className="text-right num">
                        <span className="text-2xl font-bold text-primary">{smcData.score}</span>
                        <span className="ml-1 text-t2 text-muted-foreground">/ 100 匯流分</span>
                      </div>
                    </div>

                    <div className="grid grid-cols-2 gap-3 border-y border-white/[0.07] py-3 sm:grid-cols-5 num">
                      <div>
                        <div className="text-t1 text-muted-foreground">參考進場區</div>
                        <div className="font-semibold text-foreground">{smcData.plan.entry_low}–{smcData.plan.entry_high}</div>
                      </div>
                      <div>
                        <div className="text-t1 text-muted-foreground">目標一 (TP1)</div>
                        <div className="font-semibold text-up">{smcData.plan.tp1}</div>
                      </div>
                      <div>
                        <div className="text-t1 text-muted-foreground">目標二 (TP2)</div>
                        <div className="font-semibold text-up">{smcData.plan.tp2}</div>
                      </div>
                      <div>
                        <div className="text-t1 text-muted-foreground">止損位 (SL)</div>
                        <div className="font-semibold text-down">{smcData.plan.stop_loss}</div>
                      </div>
                      <div>
                        <div className="text-t1 text-muted-foreground">風報比 · 週期</div>
                        <div className="font-semibold text-foreground">1:{smcData.plan.rr1} · {smcData.plan.horizon}</div>
                      </div>
                    </div>

                    <p className="text-t3 text-foreground/90">{smcData.plan.summary}</p>
                  </div>

                  {/* 可展開 5 組分析手風琴 */}
                  {[
                    {
                      key: "confluence",
                      title: `匯流評分（${smcData.confluence.aligned_count}/${smcData.confluence.total} 項支持方向）`,
                      body: (
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          {smcData.confluence.items.map((it) => (
                            <div key={it.name} className="space-y-1">
                              <div className="flex items-center justify-between text-t2">
                                <span className="font-medium text-foreground">{it.name}</span>
                                <span className="num font-semibold text-primary">{it.score}/{it.max}</span>
                              </div>
                              <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.08]">
                                <div className="h-full rounded-full bg-primary" style={{ width: `${(it.score / it.max) * 100}%` }} />
                              </div>
                              <p className="text-t1 text-muted-foreground">{it.detail}</p>
                            </div>
                          ))}
                        </div>
                      ),
                    },
                    {
                      key: "technicals",
                      title: `技術與衍生品指標（${smcData.technicals.length} 項實算明細）`,
                      body: (
                        <div className="divide-y divide-white/[0.06]">
                          {smcData.technicals.map((t) => (
                            <div key={t.name} className="flex items-start justify-between gap-4 py-2 text-t2">
                              <div>
                                <div className="font-medium text-foreground">{t.name}</div>
                                <div className="text-t1 text-muted-foreground">{t.note}</div>
                              </div>
                              <div className="shrink-0 text-right num">
                                <div className="font-medium text-foreground">{t.value}</div>
                                <span
                                  className={cn(
                                    "text-t1 font-semibold",
                                    t.bias === "偏多" ? "text-up" : t.bias === "偏空" ? "text-down" : "text-muted-foreground"
                                  )}
                                >
                                  {t.bias}
                                </span>
                              </div>
                            </div>
                          ))}
                        </div>
                      ),
                    },
                    {
                      key: "scenarios",
                      title: "情境推演與失效條件",
                      body: (
                        <div className="space-y-2 text-t2 leading-relaxed">
                          <div>
                            <span className="font-semibold text-foreground">主要情境：</span>
                            <span className="text-foreground/85">{smcData.scenarios.primary}</span>
                          </div>
                          <div>
                            <span className="font-semibold text-rose-400">失效條件：</span>
                            <span className="text-foreground/85">{smcData.scenarios.invalidation}</span>
                          </div>
                          <div>
                            <span className="font-semibold text-muted-foreground">替代情境：</span>
                            <span className="text-muted-foreground">{smcData.scenarios.alternative}</span>
                          </div>
                        </div>
                      ),
                    },
                    {
                      key: "risks",
                      title: "風險提醒與結構判讀",
                      body: (
                        <div className="space-y-2.5 text-t2">
                          <ul className="space-y-1 text-amber-300">
                            {smcData.risk_warnings.map((w, i) => (
                              <li key={i} className="flex items-start gap-1.5">
                                <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                                <span>{w}</span>
                              </li>
                            ))}
                          </ul>
                          <p className="border-t border-white/[0.07] pt-2.5 text-foreground/90 leading-relaxed">
                            {smcData.narrative}
                          </p>
                        </div>
                      ),
                    },
                  ].map((sec) => {
                    const isOpen = Boolean(openAccordions[sec.key]);
                    return (
                      <div key={sec.key} className="panel overflow-hidden">
                        <button
                          type="button"
                          onClick={() => toggleAccordion(sec.key)}
                          className="flex w-full items-center justify-between px-4 py-3 text-left text-t3 font-semibold text-foreground hover:bg-white/[0.03] cursor-pointer"
                        >
                          <span>{sec.title}</span>
                          <ChevronDown className={cn("size-4 text-muted-foreground transition-transform", isOpen && "rotate-180")} />
                        </button>
                        {isOpen && <div className="border-t border-white/[0.07] px-4 py-3.5">{sec.body}</div>}
                      </div>
                    );
                  })}
                </>
              )}
            </section>
          </div>
        )}

        {/* ==================== TAB 2: 8 維交易計畫評分與審查 ==================== */}
        {tab === "plan" && (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <form onSubmit={runPlanScore} className="panel p-4 space-y-4 xl:col-span-5">
              <div className="space-y-2">
                <div className="text-t3 font-semibold text-foreground">交易對與方向</div>
                <div className="flex flex-wrap gap-1.5">
                  {(symbols.length > 0 ? symbols : [{ symbol: "BTC-USDT-SWAP", base: "BTC" }]).map((s) => (
                    <button
                      key={s.symbol}
                      type="button"
                      onClick={() => {
                        setPlanSym(s.symbol);
                        fillLatestPrice(s.symbol, planSide);
                      }}
                      className={cn(
                        "h-7 rounded-lg border px-2.5 text-t2 font-medium cursor-pointer num",
                        planSym === s.symbol
                          ? "border-primary bg-primary/18 text-primary font-semibold"
                          : "border-white/[0.08] bg-white/[0.03] text-muted-foreground hover:text-foreground"
                      )}
                    >
                      {s.base}
                    </button>
                  ))}
                </div>
                <div className="grid grid-cols-2 gap-2 pt-1">
                  {(["long", "short"] as const).map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => {
                        setPlanSide(s);
                        fillLatestPrice(planSym, s);
                      }}
                      className={cn(
                        "h-9 rounded-xl border text-t3 font-semibold cursor-pointer",
                        planSide === s
                          ? s === "long"
                            ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-400"
                            : "border-rose-500/60 bg-rose-500/15 text-rose-400"
                          : "border-white/[0.08] bg-white/[0.03] text-muted-foreground"
                      )}
                    >
                      {s === "long" ? "做多 (Long)" : "做空 (Short)"}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-3 border-t border-white/[0.07] pt-3">
                <div className="space-y-1">
                  <div className="flex items-center justify-between text-t2">
                    <span className="text-muted-foreground">進場價</span>
                    <button
                      type="button"
                      onClick={() => fillLatestPrice()}
                      className="text-t1 font-medium text-primary hover:underline cursor-pointer"
                    >
                      帶入最新收盤價
                    </button>
                  </div>
                  <input
                    type="number"
                    step="any"
                    value={entryStr}
                    onChange={(e) => setEntryStr(e.target.value)}
                    className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num outline-none focus:border-primary"
                  />
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-t2">
                    <span className="text-muted-foreground">止盈目標價（支援多段）</span>
                    {tpList.length < 3 && (
                      <button
                        type="button"
                        onClick={() => setTpList([...tpList, ""])}
                        className="inline-flex items-center gap-0.5 text-t1 text-primary hover:underline cursor-pointer"
                      >
                        <Plus className="size-3" />
                        <span>新增止盈</span>
                      </button>
                    )}
                  </div>
                  {tpList.map((tp, idx) => (
                    <div key={idx} className="flex items-center gap-1.5">
                      <input
                        type="number"
                        step="any"
                        value={tp}
                        placeholder={`TP${idx + 1}`}
                        onChange={(e) => {
                          const next = [...tpList];
                          next[idx] = e.target.value;
                          setTpList(next);
                        }}
                        className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-1.5 text-t3 num outline-none focus:border-primary"
                      />
                      {tpList.length > 1 && (
                        <button
                          type="button"
                          onClick={() => setTpList(tpList.filter((_, i) => i !== idx))}
                          className="grid size-8 place-items-center rounded-lg text-muted-foreground hover:text-rose-400 cursor-pointer"
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      )}
                    </div>
                  ))}
                </div>

                <div className="space-y-1">
                  <span className="text-t2 text-muted-foreground">止損價</span>
                  <input
                    type="number"
                    step="any"
                    value={slStr}
                    onChange={(e) => setSlStr(e.target.value)}
                    className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num outline-none focus:border-primary"
                  />
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <div className="flex justify-between text-t2">
                      <span className="text-muted-foreground">槓桿</span>
                      <span className="font-semibold text-primary num">{leverage}x</span>
                    </div>
                    <input
                      type="range"
                      min={1}
                      max={50}
                      value={leverage}
                      onChange={(e) => setLeverage(Number(e.target.value))}
                      className="w-full accent-primary cursor-pointer"
                    />
                    <div className="flex gap-1">
                      {[3, 5, 10, 20].map((lv) => (
                        <button
                          key={lv}
                          type="button"
                          onClick={() => setLeverage(lv)}
                          className="rounded bg-white/[0.06] px-1.5 py-0.5 text-t1 text-muted-foreground hover:text-foreground cursor-pointer num"
                        >
                          {lv}x
                        </button>
                      ))}
                    </div>
                  </div>
                  <label className="space-y-1 text-t2">
                    <span className="text-muted-foreground">保證金 (USDT)</span>
                    <input
                      type="number"
                      min={10}
                      value={margin}
                      onChange={(e) => setMargin(e.target.value)}
                      className="w-full rounded-lg border border-white/[0.12] bg-background/70 px-3 py-2 text-t3 num outline-none focus:border-primary"
                    />
                  </label>
                </div>
              </div>

              {planError && <p className="text-t2 text-rose-400">{planError}</p>}

              <button
                type="submit"
                disabled={planLoading}
                className="catos-cta-pill h-10 w-full rounded-xl text-t3 font-semibold cursor-pointer disabled:opacity-60"
              >
                {planLoading ? "計算 8 維加權評分中…" : "執行 8 維計畫評分與審查"}
              </button>
            </form>

            {/* 右側 8 維評分結果與五段式審查 */}
            <section className="space-y-4 xl:col-span-7">
              {!planRes ? (
                <div className="panel flex h-full min-h-[320px] flex-col items-center justify-center p-8 text-center">
                  <ShieldCheck className="size-8 text-primary/75" />
                  <h2 className="mt-3 text-base font-semibold text-foreground">
                    填入交易計畫，檢驗 8 項風控與結構權重
                  </h2>
                  <p className="mt-1 max-w-md text-t2 text-muted-foreground">
                    系統將以本機真實 OKX K 線與資金費率重算：強平距離倍數、扣手續費淨風報比、損益平衡最低勝率，並給出降槓桿重算對照。
                  </p>
                </div>
              ) : (
                <>
                  <div className="panel p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] pb-3.5">
                      <div>
                        <div className="text-t2 text-muted-foreground">計畫綜合評分（八項條件加權 100%）</div>
                        <div className="mt-0.5 flex items-baseline gap-2.5 num">
                          <span className="text-3xl font-bold text-primary">{planRes.score}</span>
                          <span className="text-t3 text-muted-foreground">/ 100</span>
                          <span className="rounded-full bg-primary/15 px-2.5 py-0.5 text-t2 font-semibold text-primary">
                            {planRes.grade}
                          </span>
                        </div>
                      </div>
                      <Link
                        to="/research-lab"
                        className="inline-flex h-8 items-center gap-1 rounded-lg border border-white/[0.12] px-3 text-t2 text-foreground/90 hover:bg-white/[0.06]"
                      >
                        <span>前往凱利倉位計算機</span>
                        <ArrowRight className="size-3.5" />
                      </Link>
                    </div>

                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 text-t2 num">
                      <div>
                        <div className="text-t1 text-muted-foreground">扣費淨風報比</div>
                        <div className="font-semibold text-foreground">{planRes.metrics.net_rr} : 1</div>
                        <div className="text-t1 text-muted-foreground">毛 {planRes.metrics.gross_rr} : 1</div>
                      </div>
                      <div>
                        <div className="text-t1 text-muted-foreground">估強平價</div>
                        <div className="font-semibold text-amber-300">{planRes.metrics.liq_price}</div>
                        <div className="text-t1 text-muted-foreground">強平距離是停損距離的 {planRes.metrics.liq_to_sl_ratio} 倍</div>
                      </div>
                      <div>
                        <div className="text-t1 text-muted-foreground">止盈 / 止損淨額</div>
                        <div className="font-semibold text-up">+{planRes.metrics.net_tp_usdt} U</div>
                        <div className="text-t1 text-down">{planRes.metrics.net_sl_usdt} U</div>
                      </div>
                      <div>
                        <div className="text-t1 text-muted-foreground">損益平衡最低勝率</div>
                        <div className="font-semibold text-foreground">{planRes.metrics.breakeven_win_rate_pct}%</div>
                        <div className="text-t1 text-muted-foreground">費 −{planRes.metrics.roundtrip_fee_usdt} U</div>
                      </div>
                    </div>

                    {/* 8 維加權明細條 */}
                    <div className="grid grid-cols-1 gap-2.5 border-t border-white/[0.07] pt-3.5 sm:grid-cols-2">
                      {planRes.factors.map((f) => (
                        <div key={f.id} className="space-y-1">
                          <div className="flex items-center justify-between text-t2">
                            <span className="font-medium text-foreground">
                              {f.name} <span className="text-t1 text-muted-foreground">({f.weight}%)</span>
                            </span>
                            <span className="num font-semibold text-foreground">{f.score}</span>
                          </div>
                          <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.08]">
                            <div
                              className={cn(
                                "h-full rounded-full",
                                f.score >= 70 ? "bg-emerald-400" : f.score >= 50 ? "bg-primary" : "bg-rose-400"
                              )}
                              style={{ width: `${f.score}%` }}
                            />
                          </div>
                          <p className="text-t1 text-muted-foreground">{f.note}</p>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* 五段式結構審查 */}
                  <div className="panel p-5 space-y-3">
                    <h2 className="text-t4 font-semibold text-foreground">五段式結構審查報告</h2>
                    <div className="space-y-2.5 text-t2 leading-relaxed">
                      {planRes.review_sections.map((sec) => (
                        <p key={sec.title} className="text-foreground/90">
                          <span className="font-semibold text-primary">【{sec.title}】</span>
                          <span>{sec.body}</span>
                        </p>
                      ))}
                    </div>
                    <p className="border-t border-white/[0.07] pt-2.5 text-t1 text-muted-foreground">
                      {planRes.disclaimer}
                    </p>
                  </div>
                </>
              )}
            </section>
          </div>
        )}

        {/* ==================== TAB 3: 早報與 24H 對帳日誌 ==================== */}
        {tab === "brief" && (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <section className="panel p-5 space-y-3 xl:col-span-6">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <FileText className="size-4 text-primary" />
                <span>本機 10 檔市場結構快報（即時彙整）</span>
              </div>
              <div className="divide-y divide-white/[0.06] text-t2">
                {radarRows.slice(0, 6).map((r) => (
                  <div key={r.symbol} className="flex items-center justify-between py-2 num">
                    <div>
                      <span className="font-semibold text-foreground">{r.base}</span>
                      <span className="ml-2 text-t1 text-muted-foreground">{r.regime} · RSI {r.rsi_4h}</span>
                    </div>
                    <div className="text-right">
                      <span className={r.change_24h_pct >= 0 ? "text-up font-semibold" : "text-down font-semibold"}>
                        {r.change_24h_pct >= 0 ? "+" : ""}{r.change_24h_pct.toFixed(2)}%
                      </span>
                      <span className="ml-2 text-t1 text-muted-foreground">費率年化 {r.funding_apr_pct.toFixed(1)}%</span>
                    </div>
                  </div>
                ))}
              </div>
            </section>

            <section className="panel p-5 space-y-4 xl:col-span-6">
              <div>
                <h2 className="text-t4 font-semibold text-foreground">研究假設 24H 對帳日誌（對標 Sentrix 早報對帳）</h2>
                <p className="mt-0.5 text-t1 text-muted-foreground">
                  記錄具體方向性假設與基準價，後續驗證命中／未命中，避免事後諸葛。資料僅存本機瀏覽器。
                </p>
              </div>
              <form onSubmit={addClaim} className="space-y-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    value={claimSym}
                    onChange={(e) => setClaimSym(e.target.value)}
                    className="h-9 rounded-lg border border-white/[0.12] bg-background/70 px-2.5 text-t2 text-foreground"
                  >
                    {(symbols.length > 0 ? symbols : [{ symbol: "BTC-USDT-SWAP", base: "BTC" }]).map((s) => (
                      <option key={s.symbol} value={s.symbol} className="bg-[#121216]">{s.base}</option>
                    ))}
                  </select>
                  <select
                    value={claimDir}
                    onChange={(e) => setClaimDir(e.target.value as "偏多" | "偏空" | "震盪")}
                    className="h-9 rounded-lg border border-white/[0.12] bg-background/70 px-2.5 text-t2 text-foreground"
                  >
                    <option value="偏多" className="bg-[#121216]">偏多</option>
                    <option value="偏空" className="bg-[#121216]">偏空</option>
                    <option value="震盪" className="bg-[#121216]">震盪</option>
                  </select>
                  <input
                    type="text"
                    value={claimThesis}
                    onChange={(e) => setClaimThesis(e.target.value)}
                    placeholder="寫下可驗證的方向假設與失效價位…"
                    className="h-9 min-w-[180px] flex-1 rounded-lg border border-white/[0.12] bg-background/70 px-3 text-t2 text-foreground outline-none focus:border-primary"
                  />
                  <button
                    type="submit"
                    className="h-9 shrink-0 whitespace-nowrap rounded-lg bg-primary px-3.5 text-t2 font-semibold text-primary-foreground cursor-pointer"
                  >
                    記錄
                  </button>
                </div>
              </form>

              <div className="divide-y divide-white/[0.06] text-t2">
                {claims.length === 0 ? (
                  <p className="py-6 text-center text-muted-foreground">尚未建立對帳紀錄。</p>
                ) : (
                  claims.map((c) => (
                    <div key={c.id} className="flex items-start justify-between gap-3 py-2.5">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-foreground">{c.symbol.replace("-USDT-SWAP", "")}</span>
                          <span className="rounded bg-white/[0.07] px-1.5 py-0.5 text-t1">{c.direction}</span>
                          <span className="text-t1 text-muted-foreground num">基準 {c.basisPrice}</span>
                        </div>
                        <p className="mt-0.5 text-foreground/90">{c.thesis}</p>
                        <span className="text-t1 text-muted-foreground">{c.createdAt}</span>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        {(["待對帳", "命中", "未命中"] as const).map((st) => (
                          <button
                            key={st}
                            type="button"
                            onClick={() =>
                              saveClaims(claims.map((x) => (x.id === c.id ? { ...x, status: st } : x)))
                            }
                            className={cn(
                              "rounded px-2 py-0.5 text-t1 cursor-pointer",
                              c.status === st
                                ? st === "命中"
                                  ? "bg-emerald-500/20 text-emerald-400 font-semibold"
                                  : st === "未命中"
                                  ? "bg-rose-500/20 text-rose-400 font-semibold"
                                  : "bg-primary/20 text-primary font-semibold"
                                : "bg-white/[0.04] text-muted-foreground hover:text-foreground"
                            )}
                          >
                            {st}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </section>
          </div>
        )}
      </div>
    </AppShell>
  );
}
