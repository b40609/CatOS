import { createFileRoute, Link } from "@tanstack/react-router";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Lock,
  Radio,
  ShieldAlert,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { RiskLiveSubNav } from "@/components/catos/section-subnav";
import { useI18n } from "@/lib/i18n";
import { useCatStore } from "@/state/catStore";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/live")({
  component: LiveGatePage,
});

interface GateCheckItem {
  id: string;
  titleZh: string;
  titleEn: string;
  descZh: string;
  descEn: string;
  status: "ready" | "pending" | "locked";
  tagZh: string;
  tagEn: string;
}

const LIVE_GATE_CHECKS: GateCheckItem[] = [
  {
    id: "invariant-tag",
    titleZh: "OKX 專用子帳戶與委託標記不變量",
    titleEn: "Dedicated OKX Sub-Account & Order Tag Invariant",
    descZh: "僅限 USDT-M SWAP（cross + net_mode），所有委託強制注入 tag 41cb53c54d6dABDE，禁止與手動交易混用。",
    descEn: "USDT-M SWAP (cross + net_mode) only; forced tag 41cb53c54d6dABDE on every order; zero manual mixing.",
    status: "ready",
    tagZh: "核心已鎖死",
    tagEn: "Enforced",
  },
  {
    id: "risk-defaults",
    titleZh: "三道風控底線與只減倉保護",
    titleEn: "Three-Layer Risk Floor & Reduce-Only Protection",
    descZh: "單幣曝險上限 0.5 倍權益、日損 Soft 5%（只減倉鎖存）與 Hard 10%（清倉＋總開關），AI 代理禁止解除。",
    descEn: "0.5x single-symbol exposure cap, 5% Soft / 10% Hard daily loss latches; human-only clear/re-arm.",
    status: "ready",
    tagZh: "已獨立驗收",
    tagEn: "Verified",
  },
  {
    id: "disaster-stop",
    titleZh: "交易所端保底停損（P6）",
    titleEn: "Exchange-Side Disaster Stop (P6)",
    descZh: "進場成交後於 OKX 掛載標記價格觸發之 10% 市價整倉保底條件單；新 run 未明寫比例拒絕啟動。",
    descEn: "Mark-price 10% market close-all algo order attached on entry; new runs require explicit stop ratio.",
    status: "ready",
    tagZh: "已獨立驗收",
    tagEn: "Verified",
  },
  {
    id: "demo-soak",
    titleZh: "14 天 OKX 模擬盤連續穩定運行與逐筆對帳",
    titleEn: "14-Day OKX Demo Continuous Soak & Fill Reconciliation",
    descZh: "完成連續 14 天模擬盤運行、Guardian 心跳監看、告警實機演練，以及手續費與資金費逐筆對帳。",
    descEn: "Complete 14-day continuous demo soak, Guardian alert drill, and full fee/funding reconciliation.",
    status: "pending",
    tagZh: "模擬盤觀察中",
    tagEn: "Soak In Progress",
  },
  {
    id: "strategy-approval",
    titleZh: "策略 CLI 完整 SHA-256 人工核准",
    titleEn: "Human CLI SHA-256 Strategy Approval",
    descZh: "每個實盤部署設定必須由使用者於終端機核對完整 sha256 與重啟一致性後簽署，代理不得代為核准。",
    descEn: "Every deployment requires human terminal confirmation of full sha256 & restart parity.",
    status: "pending",
    tagZh: "需終端簽署",
    tagEn: "CLI Required",
  },
  {
    id: "live-authorization",
    titleZh: "實盤憑證隔離與明確授權開通",
    titleEn: "Live Credential Isolation & Explicit Authorization",
    descZh: "實盤目前處於紅線鎖定狀態：前端與後端均不載入實盤金鑰、不發送任何真實實盤下單、撤單或帳戶修改請求。",
    descEn: "Live execution is hard-locked: zero live credentials loaded and zero real-money orders sent.",
    status: "locked",
    tagZh: "尚未授權",
    tagEn: "Locked",
  },
];

function LiveGatePage() {
  const { language } = useI18n();
  const isZh = language === "zh-TW";
  const killSwitch = useCatStore((s) => s.killSwitch);

  const readyCount = LIVE_GATE_CHECKS.filter((c) => c.status === "ready").length;

  return (
    <AppShell>
      <RiskLiveSubNav active="live" />
      <div className="mx-auto max-w-5xl space-y-4">
        {/* 頂部狀態橫幅 */}
        <section className="panel p-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-lg font-semibold text-foreground">
                  {isZh ? "OKX 實盤交易模式（安全門鎖保護）" : "OKX Live Mode (Safety Gate Locked)"}
                </h1>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/35 bg-rose-500/12 px-2.5 py-0.5 text-t1 font-semibold text-rose-400">
                  <Lock className="size-3" />
                  {isZh ? "未授權 · 嚴格唯讀" : "LOCKED · READ-ONLY"}
                </span>
              </div>
              <p className="max-w-2xl text-t3 leading-relaxed text-muted-foreground">
                {isZh
                  ? "CatOS 架構完整支援三種交易環境：本機模擬（FakeExchange）、OKX 模擬盤（Demo API）與 OKX 實盤（Live API）。目前 OKX 實盤依據系統安全底線處於強制鎖定狀態，本頁不會讀取真實金鑰，也不會送出任何實盤委託。"
                  : "CatOS natively structures three execution environments: Local Simulation, OKX Demo, and OKX Live. Live mode is currently hard-locked by INVARIANTS—no real keys are read and no live orders can be sent."}
              </p>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <Link
                to="/demo-bot"
                className="catos-cta-pill inline-flex h-9 items-center gap-1.5 rounded-full px-4 text-t3 font-semibold transition-all"
              >
                <Radio className="size-3.5" />
                <span>{isZh ? "前往 OKX 模擬盤" : "Go to OKX Demo"}</span>
                <ArrowRight className="size-3.5" />
              </Link>
              <Link
                to="/risk"
                className="inline-flex h-9 items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.04] px-3.5 text-t3 font-medium text-foreground/90 transition-colors hover:bg-white/[0.08]"
              >
                <ShieldCheck className="size-3.5 text-primary" />
                <span>{isZh ? "風控與總開關" : "Risk Control"}</span>
              </Link>
            </div>
          </div>

          {/* 三種交易模式對照帶 */}
          <div className="mt-5 grid grid-cols-1 gap-3 border-t border-white/[0.07] pt-4 md:grid-cols-3">
            <div className="rounded-xl border border-white/[0.07] bg-white/[0.02] p-3.5">
              <div className="flex items-center justify-between">
                <span className="text-t3 font-semibold text-foreground">
                  {isZh ? "1. 本機模擬" : "1. Local Sim"}
                </span>
                <span className="inline-flex items-center gap-1 text-t1 font-medium text-emerald-400">
                  <span className="size-1.5 rounded-full bg-emerald-400" />
                  {isZh ? "已啟用" : "Active"}
                </span>
              </div>
              <p className="mt-1.5 text-t2 text-muted-foreground">
                {isZh
                  ? "FakeExchange 離線撮合、歷史回測、參數優化、滾動驗證與機器人模擬沙盒。"
                  : "Offline FakeExchange matching, backtesting, optimization, walk-forward, and bot sandbox."}
              </p>
            </div>

            <div className="rounded-xl border border-white/[0.07] bg-white/[0.02] p-3.5">
              <div className="flex items-center justify-between">
                <span className="text-t3 font-semibold text-foreground">
                  {isZh ? "2. OKX 模擬盤" : "2. OKX Demo"}
                </span>
                <span className="inline-flex items-center gap-1 text-t1 font-medium text-emerald-400">
                  <span className="size-1.5 rounded-full bg-emerald-400" />
                  {isZh ? "已授權運行" : "Authorized"}
                </span>
              </div>
              <p className="mt-1.5 text-t2 text-muted-foreground">
                {isZh
                  ? "對接 OKX 模擬盤主機、CLI 核准部署、Guardian 心跳監看與 10% 保底停損。"
                  : "Connected to OKX Demo trading API with CLI approvals, Guardian liveness, and 10% disaster stop."}
              </p>
            </div>

            <div className="rounded-xl border border-rose-500/30 bg-rose-500/[0.05] p-3.5">
              <div className="flex items-center justify-between">
                <span className="text-t3 font-semibold text-foreground">
                  {isZh ? "3. OKX 實盤" : "3. OKX Live"}
                </span>
                <span className="inline-flex items-center gap-1 text-t1 font-semibold text-rose-400">
                  <Lock className="size-3" />
                  {isZh ? "安全鎖定" : "Locked"}
                </span>
              </div>
              <p className="mt-1.5 text-t2 text-muted-foreground">
                {isZh
                  ? "需完成 14 天模擬盤觀察、手續費/資金費逐筆對帳與人工明確授權後方可解鎖。"
                  : "Requires 14-day soak, full fee/funding reconciliation, and explicit user authorization."}
              </p>
            </div>
          </div>
        </section>

        {/* 實盤放行前 6 項安全檢核清單 */}
        <section className="panel p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-white/[0.07]">
            <div>
              <h2 className="text-base font-semibold text-foreground">
                {isZh ? "實盤解鎖前置安全檢核" : "Pre-Live Security Checklist"}
              </h2>
              <p className="mt-0.5 text-t2 text-muted-foreground">
                {isZh
                  ? `核心底座已就緒 ${readyCount} / ${LIVE_GATE_CHECKS.length} 項；其餘項目須由使用者在終端機與授權流程親自拍板。`
                  : `${readyCount} / ${LIVE_GATE_CHECKS.length} core safeguards ready; remaining items require explicit human sign-off.`}
              </p>
            </div>
            <div className="inline-flex items-center gap-2 rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-1.5 text-t2 num">
              <ShieldAlert className="size-3.5 text-primary" />
              <span className="text-muted-foreground">Kill-Switch:</span>
              <span className={cn("font-semibold", killSwitch?.engaged ? "text-rose-400" : "text-emerald-400")}>
                {killSwitch?.engaged ? (isZh ? "已觸發鎖定" : "ENGAGED") : (isZh ? "待命正常" : "READY")}
              </span>
            </div>
          </div>

          <div className="divide-y divide-white/[0.06]">
            {LIVE_GATE_CHECKS.map((item) => {
              const Icon =
                item.status === "ready"
                  ? CheckCircle2
                  : item.status === "pending"
                  ? AlertTriangle
                  : Lock;
              const tone =
                item.status === "ready"
                  ? "text-emerald-400"
                  : item.status === "pending"
                  ? "text-amber-400"
                  : "text-rose-400";
              return (
                <div key={item.id} className="flex items-start justify-between gap-4 py-3.5">
                  <div className="flex items-start gap-3 min-w-0">
                    <Icon className={cn("mt-0.5 size-4 shrink-0", tone)} />
                    <div className="min-w-0">
                      <div className="text-t4 font-medium text-foreground">
                        {isZh ? item.titleZh : item.titleEn}
                      </div>
                      <p className="mt-0.5 text-t2 text-muted-foreground leading-relaxed">
                        {isZh ? item.descZh : item.descEn}
                      </p>
                    </div>
                  </div>
                  <span
                    className={cn(
                      "shrink-0 rounded-full border px-2.5 py-0.5 text-t1 font-medium",
                      item.status === "ready"
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-400"
                        : item.status === "pending"
                        ? "border-amber-500/30 bg-amber-500/10 text-amber-400"
                        : "border-rose-500/30 bg-rose-500/10 text-rose-400"
                    )}
                  >
                    {isZh ? item.tagZh : item.tagEn}
                  </span>
                </div>
              );
            })}
          </div>

          <div className="mt-4 flex items-start gap-2.5 rounded-xl border border-white/[0.08] bg-black/30 p-3.5 text-t2 text-muted-foreground">
            <Terminal className="mt-0.5 size-4 shrink-0 text-primary" />
            <div>
              {isZh
                ? "所有金鑰設定、策略核准（catos.cli strategy approve）、解除總開關（kill clear）與解除 Soft 鎖（demo rearm）均嚴格限定於使用者本機終端機執行，網頁介面不提供繞過入口。"
                : "API credentials, strategy approvals, kill-switch clearing, and Soft-latch re-arm are strictly terminal-only human operations."}
            </div>
          </div>
        </section>
      </div>
    </AppShell>
  );
}
