import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import {
  Activity,
  ArrowRightLeft,
  BarChart3,
  Check,
  Copy,
  Globe,
  Layers,
  RotateCcw,
  Sliders,
  TrendingUp,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { ResearchToolsSubNav } from "@/components/catos/section-subnav";
import {
  HyperliquidArbPanel,
  MacroLiquidityPanel,
  OptionsGexPanel,
  UsStocksRotationPanel,
} from "@/components/catos/live-intel-panels";
import {
  fetchLiveHyperliquid,
  fetchLiveMacro,
  fetchLiveOptions,
  fetchLiveUsStocks,
  type LiveHyperliquidResponse,
  type LiveMacroResponse,
  type LiveOptionsResponse,
  type LiveUsStocksResponse,
} from "@/adapters/pro-analytics-adapter";
import { usePersonalOs } from "@/state/personalOsStore";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/intel-hub")({
  component: IntelHubPage,
});

type IntelTab = "macro" | "options" | "hyperliquid" | "us-stocks" | "customizer";

interface ModuleSpec {
  route: string;
  name: string;
  category: "專業看盤與研究" | "策略核心與回測" | "交易執行與風控";
  source: "即時公開源" | "本機實算" | "交易控制面";
  desc: string;
}

const ALL_PRO_MODULES: ModuleSpec[] = [
  { route: "/pro-chart", name: "專業圖表（多幣分頁＋KLineChart）", category: "專業看盤與研究", source: "即時公開源", desc: "OKX 公開即時 5m–1D K 線／OI／費率倒數、本機歸檔切換、6 套指標組合與 SMC 結構快覽" },
  { route: "/radar", name: "行情雷達與 11 套自訂選幣", category: "專業看盤與研究", source: "即時公開源", desc: "OKX 全市場 Top 20 即時永續、10 檔主力即時疊加、多空擁擠雙向條圖與 11 套專家雷達" },
  { route: "/intel-hub", name: "全球宏觀／期權／鏈上／美股即時情報", category: "專業看盤與研究", source: "即時公開源", desc: "FRED 淨流動性與 CFTC CME COT、Deribit/OKX 期權 GEX、Hyperliquid 跨所套利、美股 RRG 與精簡版篩選器" },
  { route: "/bot-studio", name: "交易機器人工作室（網格/DCA/中性）", category: "專業看盤與研究", source: "本機實算", desc: "網格價格梯、馬丁加倉表、中性費率套利排行與真實歷史回測曲線" },
  { route: "/ai-lab", name: "AI 結構分析與 8 維計畫審查", category: "專業看盤與研究", source: "本機實算", desc: "6 匯流 8 指標 SMC 結構判讀、8 維加權計畫評分、五段式審查與對帳日誌" },
  { route: "/research-lab", name: "研究實驗室與 5 合 1 計算機", category: "專業看盤與研究", source: "本機實算", desc: "槓桿存活實驗室（Student-t 肥尾＋7D 強平回放）、月報熱力圖、多幣相關矩陣、5 合 1 計算機" },
  { route: "/strategies", name: "策略中心（研究與範例策略庫）", category: "策略核心與回測", source: "本機實算", desc: "檢視 CatOS 內建與 strategies/ 策略規格、實證定位與本機模擬盤啟動預檢" },
  { route: "/backtest", name: "歷史回測（Decimal 核心）", category: "策略核心與回測", source: "本機實算", desc: "精確十進位閉盤 K 線回測、成本拆解、資金費與保證金模型" },
  { route: "/optimization", name: "參數優化", category: "策略核心與回測", source: "本機實算", desc: "多組參數網格與穩健高原探索" },
  { route: "/validation", name: "滾動驗證（Walk-Forward）", category: "策略核心與回測", source: "本機實算", desc: "樣本內外切分防過擬合檢核" },
  { route: "/review", name: "策略覆盤", category: "策略核心與回測", source: "本機實算", desc: "逐筆交易紀錄與績效檢討" },
  { route: "/bots", name: "本機模擬實例監控", category: "交易執行與風控", source: "交易控制面", desc: "FakeExchange 單合約本地模擬 Bot 啟停與即時狀態" },
  { route: "/demo-bot", name: "OKX 模擬盤監控", category: "交易執行與風控", source: "交易控制面", desc: "真實運行中的 OKX Demo Bot 唯讀監看、價位梯、活動日曆與本人確認啟停" },
  { route: "/live", name: "OKX 實盤安全門鎖", category: "交易執行與風控", source: "交易控制面", desc: "三段交易模式實盤前置檢核與未授權安全保護" },
  { route: "/risk", name: "風控中心與 Kill-Switch", category: "交易執行與風控", source: "交易控制面", desc: "日損 Soft 5% / Hard 10%、0.5x 曝險上限與全域緊急煞車" },
];

const INTEL_TABS: { id: IntelTab; label: string; icon: typeof Globe }[] = [
  { id: "macro", label: "宏觀流動性 & COT", icon: Globe },
  { id: "options", label: "期權 GEX & Max Pain", icon: BarChart3 },
  { id: "hyperliquid", label: "Hyperliquid 跨所套利", icon: ArrowRightLeft },
  { id: "us-stocks", label: "美股與板塊 RRG", icon: TrendingUp },
  { id: "customizer", label: "精簡版模組篩選器", icon: Sliders },
];

function IntelHubPage() {
  const {
    interfaceMode,
    setInterfaceMode,
    liteModules,
    toggleLiteModule,
    resetLiteModules,
  } = usePersonalOs();

  const [tab, setTab] = useState<IntelTab>("macro");
  const [copied, setCopied] = useState(false);

  // Macro
  const [macro, setMacro] = useState<LiveMacroResponse | null>(null);
  const [macroLoading, setMacroLoading] = useState(false);
  const [macroErr, setMacroErr] = useState<string | null>(null);

  // Options
  const [optCur, setOptCur] = useState<"BTC" | "ETH">("BTC");
  const [optionsMap, setOptionsMap] = useState<Partial<Record<"BTC" | "ETH", LiveOptionsResponse>>>({});
  const [optLoading, setOptLoading] = useState(false);
  const [optErr, setOptErr] = useState<string | null>(null);

  // Hyperliquid
  const [hl, setHl] = useState<LiveHyperliquidResponse | null>(null);
  const [hlLoading, setHlLoading] = useState(false);
  const [hlErr, setHlErr] = useState<string | null>(null);

  // US Stocks
  const [us, setUs] = useState<LiveUsStocksResponse | null>(null);
  const [usLoading, setUsLoading] = useState(false);
  const [usErr, setUsErr] = useState<string | null>(null);

  const loadMacro = (refresh = false) => {
    setMacroLoading(true);
    setMacroErr(null);
    fetchLiveMacro(refresh)
      .then((res) => setMacro(res))
      .catch((e: Error) => setMacroErr(e.message || "無法連線 FRED / CFTC"))
      .finally(() => setMacroLoading(false));
  };

  const loadOptions = (cur: "BTC" | "ETH", refresh = false) => {
    setOptLoading(true);
    setOptErr(null);
    fetchLiveOptions(cur, refresh)
      .then((res) => setOptionsMap((prev) => ({ ...prev, [cur]: res })))
      .catch((e: Error) => setOptErr(e.message || "無法連線 Deribit / OKX 期權"))
      .finally(() => setOptLoading(false));
  };

  const loadHl = (refresh = false) => {
    setHlLoading(true);
    setHlErr(null);
    fetchLiveHyperliquid(refresh)
      .then((res) => setHl(res))
      .catch((e: Error) => setHlErr(e.message || "無法連線 Hyperliquid"))
      .finally(() => setHlLoading(false));
  };

  const loadUs = (refresh = false) => {
    setUsLoading(true);
    setUsErr(null);
    fetchLiveUsStocks(refresh)
      .then((res) => setUs(res))
      .catch((e: Error) => setUsErr(e.message || "無法連線 Yahoo Finance"))
      .finally(() => setUsLoading(false));
  };

  // Lazy load on tab activation
  useEffect(() => {
    if (tab === "macro" && !macro && !macroLoading) loadMacro(false);
    if (tab === "options" && !optionsMap[optCur] && !optLoading) loadOptions(optCur, false);
    if (tab === "hyperliquid" && !hl && !hlLoading) loadHl(false);
    if (tab === "us-stocks" && !us && !usLoading) loadUs(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, optCur]);

  const selectedCount = ALL_PRO_MODULES.filter((m) => liteModules[m.route] !== false).length;

  const copyLiteManifest = () => {
    const kept = ALL_PRO_MODULES.filter((m) => liteModules[m.route] !== false).map(
      (m) => `- ${m.name} (${m.route})`
    );
    const hidden = ALL_PRO_MODULES.filter((m) => liteModules[m.route] === false).map(
      (m) => `- ${m.name} (${m.route})`
    );
    const text = [
      `# 我的 CatOS 精簡版模組定案清單（保留 ${kept.length} / ${ALL_PRO_MODULES.length} 項）`,
      "",
      "## 保留於精簡版",
      ...kept,
      "",
      "## 暫不放入精簡版（僅專業版顯示）",
      ...(hidden.length ? hidden : ["（無）"]),
    ].join("\n");
    navigator.clipboard?.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <AppShell>
      <ResearchToolsSubNav active="intel-hub" />
      <div className="space-y-4">
        {/* 頂部分頁控制列（無冗餘重複大標題） */}
        <section className="panel p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-base font-semibold text-foreground">
              <Activity className="size-4.5 text-primary shrink-0" />
              <span>全球即時情報工作台與精簡版篩選器</span>
            </div>
            <span className="text-t1 text-muted-foreground">
              已授權零金鑰公開唯讀端點 · 附快取與降級保護 · 不碰憑證與帳本
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 border-t border-white/[0.07] pt-3">
            {INTEL_TABS.map((t) => {
              const Icon = t.icon;
              const active = tab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setTab(t.id)}
                  className={cn(
                    "inline-flex h-8 items-center gap-1.5 rounded-full px-3.5 text-t2 font-medium transition-colors cursor-pointer",
                    active
                      ? "bg-primary/20 text-primary font-semibold"
                      : "bg-white/[0.04] text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Icon className="size-3.5" />
                  <span>{t.label}</span>
                </button>
              );
            })}
          </div>
        </section>

        {tab === "macro" && (
          <MacroLiquidityPanel
            data={macro}
            loading={macroLoading}
            error={macroErr}
            onRefresh={() => loadMacro(true)}
          />
        )}

        {tab === "options" && (
          <OptionsGexPanel
            currency={optCur}
            onCurrencyChange={(c) => setOptCur(c)}
            data={optionsMap[optCur] ?? null}
            loading={optLoading}
            error={optErr}
            onRefresh={() => loadOptions(optCur, true)}
          />
        )}

        {tab === "hyperliquid" && (
          <HyperliquidArbPanel
            data={hl}
            loading={hlLoading}
            error={hlErr}
            onRefresh={() => loadHl(true)}
          />
        )}

        {tab === "us-stocks" && (
          <UsStocksRotationPanel
            data={us}
            loading={usLoading}
            error={usErr}
            onRefresh={() => loadUs(true)}
          />
        )}

        {tab === "customizer" && (
          <section className="panel p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] pb-3.5">
              <div className="flex flex-wrap items-center gap-2">
                <Layers className="size-4 text-primary" />
                <span className="text-t4 font-semibold text-foreground">
                  目前介面：{interfaceMode === "pro" ? "專業版（顯示全部 15 個模組）" : `簡易精簡版（僅顯示已勾選 ${selectedCount} 個模組）`}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => setInterfaceMode(interfaceMode === "pro" ? "lite" : "pro")}
                  className="catos-cta-pill h-8 rounded-full px-3.5 text-t2 font-semibold cursor-pointer"
                >
                  {interfaceMode === "pro" ? "預覽我的精簡版側欄" : "切回專業版全模組"}
                </button>
                <button
                  type="button"
                  onClick={copyLiteManifest}
                  className="inline-flex h-8 items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.04] px-3 text-t2 text-foreground/90 hover:bg-white/[0.08] cursor-pointer"
                >
                  {copied ? <Check className="size-3.5 text-emerald-400" /> : <Copy className="size-3.5" />}
                  <span>{copied ? "已複製精簡清單" : "複製精簡版定案清單"}</span>
                </button>
                <button
                  type="button"
                  onClick={resetLiteModules}
                  className="inline-flex h-8 items-center gap-1 rounded-full border border-white/[0.10] px-2.5 text-t2 text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <RotateCcw className="size-3.5" />
                  <span>還原預設篩選</span>
                </button>
              </div>
            </div>

            {(["專業看盤與研究", "策略核心與回測", "交易執行與風控"] as const).map((cat) => (
              <div key={cat} className="space-y-2">
                <h2 className="text-t3 font-semibold text-foreground">{cat}</h2>
                <div className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07]">
                  {ALL_PRO_MODULES.filter((m) => m.category === cat).map((m) => {
                    const checked = liteModules[m.route] !== false;
                    return (
                      <div key={m.route} className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <Link to={m.route} className="text-t3 font-medium text-foreground hover:text-primary">
                              {m.name}
                            </Link>
                            <span
                              className={cn(
                                "rounded px-1.5 py-0.5 text-t1",
                                m.source === "即時公開源"
                                  ? "bg-sky-500/14 text-sky-300"
                                  : m.source === "本機實算"
                                  ? "bg-emerald-500/12 text-emerald-300"
                                  : "bg-primary/14 text-primary"
                              )}
                            >
                              {m.source}
                            </span>
                          </div>
                          <p className="mt-0.5 text-t1 text-muted-foreground">{m.desc}</p>
                        </div>

                        <button
                          type="button"
                          role="switch"
                          aria-checked={checked}
                          onClick={() => toggleLiteModule(m.route)}
                          className={cn(
                            "relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors cursor-pointer",
                            checked ? "bg-primary" : "bg-white/[0.14]"
                          )}
                        >
                          <span
                            className={cn(
                              "inline-block size-4 rounded-full bg-background transition-transform",
                              checked ? "translate-x-6" : "translate-x-1"
                            )}
                          />
                        </button>
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
          </section>
        )}
      </div>
    </AppShell>
  );
}
