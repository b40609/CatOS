import { createFileRoute, Link } from "@tanstack/react-router";
import { useState } from "react";
import {
  Check,
  Copy,
  Globe,
  Layers,
  Lock,
  RotateCcw,
  Sliders,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { usePersonalOs } from "@/state/personalOsStore";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/intel-hub")({
  component: IntelHubPage,
});

interface ModuleSpec {
  route: string;
  name: string;
  category: "專業看盤與研究" | "策略核心與回測" | "交易執行與風控";
  source: "本機實算" | "交易控制面" | "規格藍圖";
  desc: string;
}

const ALL_PRO_MODULES: ModuleSpec[] = [
  { route: "/pro-chart", name: "專業圖表（多幣分頁＋KLineChart）", category: "專業看盤與研究", source: "本機實算", desc: "多標籤 K 線工作區、指標組合抽屜、關鍵價位線與 SMC 快覽" },
  { route: "/radar", name: "行情雷達與 11 套自訂選幣", category: "專業看盤與研究", source: "本機實算", desc: "10 檔永續行情總覽、費率極值、多空擁擠雙向條圖、11 套專家雷達範本" },
  { route: "/bot-studio", name: "交易機器人工作室（網格/DCA/中性）", category: "專業看盤與研究", source: "本機實算", desc: "網格價格梯、馬丁加倉表、中性費率套利排行與真實歷史回測曲線" },
  { route: "/ai-lab", name: "AI 結構分析與 8 維計畫審查", category: "專業看盤與研究", source: "本機實算", desc: "6 匯流 8 指標 SMC 結構判讀、8 維加權計畫評分、五段式審查與對帳日誌" },
  { route: "/research-lab", name: "研究實驗室與 5 合 1 計算機", category: "專業看盤與研究", source: "本機實算", desc: "槓桿存活實驗室（Student-t 肥尾＋7D 強平回放）、月報熱力圖、多幣相關矩陣、5 合 1 計算機" },
  { route: "/intel-hub", name: "擴充情報藍圖與精簡版篩選器", category: "專業看盤與研究", source: "規格藍圖", desc: "宏觀／美股／鏈上／期權擴充框架，與本頁精簡版模組勾選工作台" },
  { route: "/strategies", name: "策略中心（研究與範例策略庫）", category: "策略核心與回測", source: "本機實算", desc: "檢視 CatOS 內建與 strategies/ 策略規格與實證定位" },
  { route: "/backtest", name: "歷史回測（Decimal 核心）", category: "策略核心與回測", source: "本機實算", desc: "精確十進位閉盤 K 線回測、成本拆解、資金費與保證金模型" },
  { route: "/optimization", name: "參數優化", category: "策略核心與回測", source: "本機實算", desc: "多組參數網格與穩健高原探索" },
  { route: "/validation", name: "滾動驗證（Walk-Forward）", category: "策略核心與回測", source: "本機實算", desc: "樣本內外切分防過擬合檢核" },
  { route: "/review", name: "策略覆盤", category: "策略核心與回測", source: "本機實算", desc: "逐筆交易紀錄與績效檢討" },
  { route: "/bots", name: "本機模擬實例監控", category: "交易執行與風控", source: "交易控制面", desc: "FakeExchange 單合約本地模擬 Bot 啟停與即時狀態" },
  { route: "/demo-bot", name: "OKX 模擬盤監控", category: "交易執行與風控", source: "交易控制面", desc: "真實運行中的 OKX Demo Bot 唯讀監看、價位梯與活動日曆" },
  { route: "/live", name: "OKX 實盤安全門鎖", category: "交易執行與風控", source: "交易控制面", desc: "三段交易模式實盤前置檢核與未授權安全保護" },
  { route: "/risk", name: "風控中心與 Kill-Switch", category: "交易執行與風控", source: "交易控制面", desc: "日損 Soft 5% / Hard 10%、0.5x 曝險上限與全域緊急煞車" },
];

const EXTERNAL_BLUEPRINTS = [
  {
    title: "全球宏觀體制與市場流動性",
    sentrixRef: "/tool/macro · /macro/liquidity",
    sources: "FRED / NY Fed（資產負債表、TGA、RRP、SOFR/IORB、SRF、10Y/30Y 美債）＋ CFTC 每週 CME COT",
    formula: "淨流動性 ＝ 聯準會資產 − 財政部一般帳戶 (TGA) − 隔夜逆回購 (RRP)；每個體制取 3–6 因子標準化 z-score → 100 × Φ(z) 加權為 0–100 評分。",
  },
  {
    title: "美股大盤、板塊輪動與機構籌碼",
    sentrixRef: "/us · /us/rotation · /us/holders · /us/flow",
    sources: "Yahoo Finance ＋ SEC EDGAR（13F 知名基金季報、Form 4 內部人）＋ House Clerk（STOCK Act）＋ FINRA ATS 暗池 / Reg SHO",
    formula: "RS-Ratio ＝ 板塊 ETF ÷ SPY 近 10 日均值 ÷ 近 60 日均值 × 100；軋空評分由空單占比 30%、回補天數 20%、賣空上升 15%、漲幅 15% 等加權。",
  },
  {
    title: "Hyperliquid 鏈上鯨魚 vs 散戶象限",
    sentrixRef: "/tool/whales · /tool/perpdex · /copy/onchain",
    sources: "Hyperliquid / Lighter / Pacifica 鏈上公開倉位（注意：Hyperliquid OI 為雙邊口徑，跨所比較須除以 2）",
    formula: "追蹤 1,700+ 獲利大戶多空淨方向（X 軸）對比交易所散戶多空比（Y 軸），切出「鯨空・散多 / 同偏多 / 同偏空 / 鯨多・散空」四象限。",
  },
  {
    title: "加密與美股期權 GEX 與 Max Pain",
    sentrixRef: "/tool/options",
    sources: "Deribit（08:00 UTC 到期、最近 4 到期日現價上下 30% 履約價）＋ OKX / Binance 期權公開端點",
    formula: "各履約價 GEX ≈ Gamma × 未平倉量 × 價格² × 1%；假設造市商持有 Call 多頭（+）與 Put 空頭（−），合計淨 GEX 判別正 Gamma 釘價或負 Gamma 放大波動。",
  },
];

function IntelHubPage() {
  const {
    interfaceMode,
    setInterfaceMode,
    liteModules,
    toggleLiteModule,
    resetLiteModules,
  } = usePersonalOs();

  const [tab, setTab] = useState<"customizer" | "blueprints">("customizer");
  const [copied, setCopied] = useState(false);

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
      <div className="space-y-4">
        <section className="panel p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold text-foreground flex items-center gap-2">
                <Layers className="size-4.5 text-primary" />
                <span>精簡版模組篩選器與 Sentrix 擴充情報藍圖</span>
              </h1>
              <p className="mt-0.5 text-t2 text-muted-foreground">
                先在「專業版 CatOS」完整體驗所有移植功能，隨時在下方勾選最常用的核心模組一鍵切換成「簡易精簡版」，也可匯出清單作為後續精簡版定案依據。
              </p>
            </div>
            <div className="inline-flex rounded-full border border-white/[0.08] bg-white/[0.04] p-0.5">
              <button
                type="button"
                onClick={() => setTab("customizer")}
                className={cn(
                  "h-8 rounded-full px-3.5 text-t2 font-medium cursor-pointer",
                  tab === "customizer" ? "bg-primary/20 text-primary font-semibold" : "text-muted-foreground hover:text-foreground"
                )}
              >
                精簡版模組篩選器
              </button>
              <button
                type="button"
                onClick={() => setTab("blueprints")}
                className={cn(
                  "h-8 rounded-full px-3.5 text-t2 font-medium cursor-pointer",
                  tab === "blueprints" ? "bg-primary/20 text-primary font-semibold" : "text-muted-foreground hover:text-foreground"
                )}
              >
                外網情報規格藍圖
              </button>
            </div>
          </div>
        </section>

        {tab === "customizer" && (
          <section className="panel p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.07] pb-3.5">
              <div className="flex flex-wrap items-center gap-2">
                <Sliders className="size-4 text-primary" />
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
                  <span>重設預設</span>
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
                                m.source === "本機實算"
                                  ? "bg-emerald-500/12 text-emerald-300"
                                  : m.source === "交易控制面"
                                  ? "bg-primary/14 text-primary"
                                  : "bg-white/[0.06] text-muted-foreground"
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

        {tab === "blueprints" && (
          <section className="space-y-3">
            <div className="panel flex items-start gap-3 border-amber-500/30 bg-amber-500/[0.05] p-4 text-t2 text-amber-200">
              <Lock className="mt-0.5 size-4 shrink-0 text-amber-400" />
              <div>
                以下 4 大 Sentrix 延伸情報模組需存取外部公開資料源（FRED、SEC EDGAR、Hyperliquid、Deribit 等）。依據 CatOS 授權底線，未經使用者逐項核准前本機不主動對外連線抓取；此處完整保留已逆向驗證之資料來源與數學公式規格，待確認要納入精簡版後再逐項授權接線。
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {EXTERNAL_BLUEPRINTS.map((bp) => (
                <div key={bp.title} className="panel p-4 space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Globe className="size-4 text-primary shrink-0" />
                      <h2 className="text-t4 font-semibold text-foreground">{bp.title}</h2>
                    </div>
                    <span className="shrink-0 rounded-full border border-white/[0.12] px-2 py-0.5 text-t1 text-muted-foreground">
                      待授權外部源
                    </span>
                  </div>
                  <div className="text-t1 text-primary/90 num">對標路徑：{bp.sentrixRef}</div>
                  <div className="text-t2 text-muted-foreground">
                    <span className="font-medium text-foreground/85">實證來源：</span>
                    {bp.sources}
                  </div>
                  <div className="rounded-lg bg-white/[0.03] p-2.5 text-t2 text-foreground/85 leading-relaxed">
                    <span className="font-medium text-primary">核心公式：</span>
                    {bp.formula}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}
      </div>
    </AppShell>
  );
}
