import { useEffect, useMemo, useState } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowUpRight, CandlestickChart, LayoutGrid, Radio, ShieldAlert, ShieldCheck, Sparkles } from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { AccountEquityBand } from "@/components/catos/account-equity-band";
import { BotsPositionsCard } from "@/components/catos/bots-positions-card";
import { StrategyPipelineCard } from "@/components/catos/strategy-pipeline-card";
import { AllocationDonutCard } from "@/components/catos/allocation-donut-card";
import { LayoutModeToolbar } from "@/components/catos/layout-mode-toolbar";
import { UnifiedIncidentActivityCard } from "@/components/catos/unified-incident-activity-card";
import { CorePortfolioOverviewBand } from "@/components/catos/core-portfolio-panels";
import { WorkspaceGrid } from "@/components/catos/workspace-grid";
import type { CardId } from "@/state/layoutStore";
import { useCatStore } from "@/state/catStore";
import { ACTIVE_STATES } from "@/contracts";
import { formatDecimal, signOf } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useIsMobile } from "@/hooks/use-mobile";

type OverviewViewMode = "focus" | "pro";
const OVERVIEW_VIEW_STORAGE_KEY = "catos_overview_view_v1";

function loadOverviewView(): OverviewViewMode {
  if (typeof window === "undefined") return "focus";
  try {
    const saved = window.localStorage.getItem(OVERVIEW_VIEW_STORAGE_KEY);
    return saved === "pro" ? "pro" : "focus";
  } catch {
    return "focus";
  }
}

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "Dashboard · catOS Quant Terminal" },
      { name: "description", content: "catOS 系統總覽：帳戶權益、多視角曝險額度、策略實例與持倉、策略管線與待處理事件審計。" },
      { property: "og:title", content: "Dashboard · catOS Quant Terminal" },
      { property: "og:description", content: "Crypto portfolio equity, multi-view exposure, bots & positions, strategy pipeline and action audit log in catOS." },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary_large_image" },
    ],
  }),
  component: Dashboard,
});

/**
 * 3 秒決策摘要條（僅在「精簡聚焦」檢視顯示）
 * 把底層風控、槓桿、帶倉與模擬盤狀態翻譯為一句白話判讀，讓交易員進站 3 秒內確認全局安全。
 */
function DecisionSummaryStrip() {
  const summary = useCatStore((s) => s.summary);
  const risk = useCatStore((s) => s.risk);
  const killSwitch = useCatStore((s) => s.killSwitch);
  const bots = useCatStore((s) => s.bots);
  const positions = useCatStore((s) => s.positions);
  const connection = useCatStore((s) => s.connection);

  const runningCount = useMemo(
    () => bots.filter((b) => ACTIVE_STATES.has(b.state)).length,
    [bots]
  );

  const openCount = useMemo(() => {
    const byBot = new Map(positions.map((p) => [p.bot_id, p]));
    return bots.filter((b) => {
      const s = signOf(byBot.get(b.bot_id)?.position ?? b.position);
      return s === "positive" || s === "negative";
    }).length;
  }, [bots, positions]);

  const verdict = useMemo(() => {
    if (killSwitch?.engaged) {
      return {
        tone: "down" as const,
        badge: "Kill-Switch 已觸發",
        sentence: killSwitch.engaged_record?.reason
          ? `總開關鎖定中（${killSwitch.engaged_record.reason}），所有新開倉已禁止`
          : "總開關鎖定中，僅允許人工檢查與減倉",
      };
    }
    if (risk?.derived.status === "hard_latch") {
      return {
        tone: "down" as const,
        badge: "Hard 日損鎖住",
        sentence: "觸及日內硬停損門檻，已鎖定加倉並待人工檢核",
      };
    }
    if (risk?.derived.status === "soft_latch" || risk?.mode === "NO_INCREASE") {
      return {
        tone: "warn" as const,
        badge: "Soft 鎖住 · 禁增倉",
        sentence: "觸及日損警戒線，僅允許減倉與平倉保護",
      };
    }
    if (connection.status !== "ok" && connection.status !== "loading") {
      return {
        tone: "warn" as const,
        badge: "後端連線異常",
        sentence: `目前狀態 ${connection.detail ?? connection.status}，待服務恢復`,
      };
    }
    if (!summary) {
      return {
        tone: "muted" as const,
        badge: "待命就緒",
        sentence: "尚無運行中的本機模擬 run，可由下方策略實例啟動或檢視 OKX 模擬盤",
      };
    }
    const lev = formatDecimal(summary.effective_leverage, { digits: 2 });
    const lim = formatDecimal(summary.leverage_limit, { digits: 1 });
    return {
      tone: "up" as const,
      badge: "風控正常",
      sentence:
        openCount > 0
          ? `目前 ${runningCount} 策略運行、${openCount} 筆帶倉，有效槓桿 ${lev}x / ${lim}x 上限，整體在安全範圍`
          : `目前 ${runningCount} 策略待命中、空手無曝險，有效槓桿上限 ${lim}x`,
    };
  }, [killSwitch, risk, connection, summary, runningCount, openCount]);

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/[0.07] bg-surface px-4 py-2.5">
      <div className="flex items-center gap-2.5 min-w-0 flex-1">
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-t2 font-medium shrink-0",
            verdict.tone === "up"
              ? "bg-up/12 text-up"
              : verdict.tone === "down"
              ? "bg-down/14 text-down"
              : verdict.tone === "warn"
              ? "bg-warn/14 text-warn"
              : "bg-white/[0.06] text-muted-foreground"
          )}
        >
          {verdict.tone === "up" ? (
            <ShieldCheck className="size-3.5 shrink-0" />
          ) : (
            <ShieldAlert className="size-3.5 shrink-0" />
          )}
          <span>{verdict.badge}</span>
        </span>
        <p className="text-t3 text-foreground/85 leading-snug sm:truncate font-sans">
          {verdict.sentence}
        </p>
      </div>

      <div className="hidden md:flex items-center gap-1.5 shrink-0">
        <Link
          to="/demo-bot"
          className="inline-flex h-7 items-center gap-1.5 rounded-full bg-white/[0.05] px-3 text-t2 font-medium text-foreground/85 hover:bg-white/[0.1] hover:text-foreground transition-colors"
        >
          <Radio className="size-3.5 text-primary" />
          <span>OKX 模擬盤</span>
          <ArrowUpRight className="size-3 opacity-70" />
        </Link>
        <Link
          to="/backtest"
          className="inline-flex h-7 items-center gap-1.5 rounded-full bg-white/[0.05] px-3 text-t2 font-medium text-foreground/85 hover:bg-white/[0.1] hover:text-foreground transition-colors"
        >
          <CandlestickChart className="size-3.5 text-primary" />
          <span>歷史回測</span>
          <ArrowUpRight className="size-3 opacity-70" />
        </Link>
      </div>
    </div>
  );
}

function Dashboard() {
  const [viewMode, setViewMode] = useState<OverviewViewMode>(() => loadOverviewView());
  const isMobile = useIsMobile();

  useEffect(() => {
    try {
      window.localStorage.setItem(OVERVIEW_VIEW_STORAGE_KEY, viewMode);
    } catch {
      // 忽略私密模式儲存例外
    }
  }, [viewMode]);

  const renderCard = (cardId: CardId) => {
    switch (cardId) {
      case "equity":
        return <AccountEquityBand className="h-full" />;

      case "allocation":
        return <AllocationDonutCard className="h-full" />;

      case "bots":
      case "positions":
        return <BotsPositionsCard className="h-full" />;

      case "pipeline":
        return <StrategyPipelineCard className="h-full" />;

      case "activity_deck":
      case "incidents":
      case "fills":
        return <UnifiedIncidentActivityCard className="h-full" />;

      default:
        return null;
    }
  };

  return (
    <AppShell
      dashboardTools={
        !isMobile ? (
          <div className="flex items-center gap-1.5 shrink-0">
            {/* 漸進式揭露：Sentrix 精簡聚焦 vs 專業多窗分割工作台 */}
            <div
              role="group"
              aria-label="總覽檢視模式"
              className="inline-flex h-9 items-center rounded-full border border-white/[0.08] bg-white/[0.04] p-1 select-none"
            >
              <button
                type="button"
                onClick={() => setViewMode("focus")}
                aria-pressed={viewMode === "focus"}
                title="Sentrix 黃金留白流式總覽"
                className={cn(
                  "inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-t2 font-medium transition-all cursor-pointer whitespace-nowrap",
                  viewMode === "focus"
                    ? "bg-white/[0.13] text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                <Sparkles className="size-3" />
                <span>精簡</span>
              </button>
              <button
                type="button"
                onClick={() => setViewMode("pro")}
                aria-pressed={viewMode === "pro"}
                title="可自由分割、拖曳與調整比例的專業多窗工作台"
                className={cn(
                  "inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-t2 font-medium transition-all cursor-pointer whitespace-nowrap",
                  viewMode === "pro"
                    ? "bg-white/[0.13] text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                <LayoutGrid className="size-3" />
                <span>多窗</span>
              </button>
            </div>

            {viewMode === "pro" && <LayoutModeToolbar />}
          </div>
        ) : undefined
      }
    >
      {viewMode === "focus" || isMobile ? (
        <div className="mx-auto w-full max-w-[1640px] space-y-3">
          {/* 一句話風控與總體判讀條 */}
          <DecisionSummaryStrip />

          {/* 開箱預設四大實證策略組合 · 全倉疊加與免金鑰 Paper 總覽 */}
          <CorePortfolioOverviewBand />

          {/* 第一層：12 欄黃金分割 — 大權益曲線 (7) + 曝險圓環 (5) */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <section className="xl:col-span-7 min-w-0 rounded-2xl border border-white/[0.07] bg-surface overflow-hidden h-[492px] sm:h-[364px]">
              <AccountEquityBand className="h-full" />
            </section>
            <section className="xl:col-span-5 min-w-0 rounded-2xl border border-white/[0.07] bg-surface overflow-hidden min-h-[348px] xl:h-[364px]">
              <AllocationDonutCard className="h-full" />
            </section>
          </div>

          {/* 第二層：12 欄黃金分割 — 策略實例與持倉 (7) + 待處理與事件審計 (5) */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <section className="xl:col-span-7 min-w-0 rounded-2xl border border-white/[0.07] bg-surface overflow-hidden min-h-[320px] xl:h-[372px]">
              <BotsPositionsCard className="h-full" />
            </section>
            <section className="xl:col-span-5 min-w-0 rounded-2xl border border-white/[0.07] bg-surface overflow-hidden min-h-[340px] xl:h-[372px]">
              <UnifiedIncidentActivityCard className="h-full" />
            </section>
          </div>

          {/* 第三層：全景策略管線（提案 → 研究 → 待核准 → 模擬盤 → 實盤） */}
          <section className="min-w-0 rounded-2xl border border-white/[0.07] bg-surface overflow-hidden min-h-[300px] xl:h-[340px]">
            <StrategyPipelineCard className="h-full" />
          </section>
        </div>
      ) : (
        <WorkspaceGrid renderCard={renderCard} />
      )}
    </AppShell>
  );
}
