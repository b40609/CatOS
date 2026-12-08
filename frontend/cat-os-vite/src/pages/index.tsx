import { lazy, Suspense, useCallback, useMemo } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowUpRight, CandlestickChart, Radio, ShieldAlert, ShieldCheck } from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { AccountEquityBand } from "@/components/catos/account-equity-band";
import { PortfolioBotsPositionsCard } from "@/components/catos/portfolio-bots-positions";
import { PortfolioActivityCard } from "@/components/catos/portfolio-activity-card";
import { StrategyPipelineCard } from "@/components/catos/strategy-pipeline-card";
import { AllocationDonutCard } from "@/components/catos/allocation-donut-card";

const LazyLayoutModeToolbar = lazy(() =>
  import("@/components/catos/layout-mode-toolbar").then((m) => ({ default: m.LayoutModeToolbar }))
);
const LazyWorkspaceGrid = lazy(() =>
  import("@/components/catos/workspace-grid").then((m) => ({ default: m.WorkspaceGrid }))
);
const LazyFallbackBotsCard = lazy(() =>
  import("@/components/catos/bots-positions-card").then((m) => ({ default: m.BotsPositionsCard }))
);
const LazyFallbackIncidentCard = lazy(() =>
  import("@/components/catos/unified-incident-activity-card").then((m) => ({ default: m.UnifiedIncidentActivityCard }))
);
import type { CardId } from "@/state/layoutStore";
import { useCatStore } from "@/state/catStore";
import { ACTIVE_STATES } from "@/contracts";
import { formatDecimal, signOf } from "@/lib/format";
import { usePersonalOs } from "@/state/personalOsStore";
import { cn } from "@/lib/utils";
import { useIsMobile } from "@/hooks/use-mobile";
import { PortfolioDashboardProvider, usePortfolioDashboard } from "@/state/dashboardData";
import { fmtPct, portfolioFigures } from "@/lib/portfolio-dashboard";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "Dashboard · catOS Quant Terminal" },
      { name: "description", content: "catOS 系統總覽：帳戶權益、資金配置總覽、Bot策略持倉、策略研發進度與系統事件日誌。" },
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
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const summary = useCatStore((s) => s.summary);
  const risk = useCatStore((s) => s.risk);
  const killSwitch = useCatStore((s) => s.killSwitch);
  const bots = useCatStore((s) => s.bots);
  const positions = useCatStore((s) => s.positions);
  const connStatus = useCatStore((s) => s.connection.status);
  const connDetail = useCatStore((s) => s.connection.detail);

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
    if (pf) {
      if (pf.error && !pfData) {
        return { tone: "warn" as const, badge: "帳本讀取失敗", sentence: `讀不到 OKX 模擬盤帳本：${pf.error}` };
      }
      if (!pfData) return { tone: "muted" as const, badge: "讀取中", sentence: "正在讀取四大策略帳本…" };
      const fig = portfolioFigures(pfData);
      const prefix = pf.showcase ? "預覽資料：" : "";
      if (pfData.kill_switch_engaged) {
        return { tone: "down" as const, badge: "Kill-Switch 已觸發", sentence: `${prefix}共用總開關鎖住，四大策略不會再調倉；到風控頁確認原因後解除` };
      }
      if (pfData.disaster_latched) {
        return { tone: "down" as const, badge: "災難日損鎖住", sentence: `${prefix}當日虧損達 ${fmtPct(fig.disasterPct, { digits: 0 }) ?? "門檻"}，已禁止新開倉，只允許減倉` };
      }
      if (!pfData.account) {
        return { tone: "warn" as const, badge: "尚無帳戶快照", sentence: `${prefix}${fig.runningCount} 個策略運行中，但還沒讀到 OKX 模擬盤帳戶，權益與持倉顯示「未取得」` };
      }
      const lev = fig.effectiveLeverage !== null ? `${fig.effectiveLeverage.toFixed(2)}x` : "未取得";
      const day = fig.dayPct !== null ? `今日 ${fmtPct(fig.dayPct, { sign: true })}` : "今日基準未建立";
      return {
        tone: pf.showcase ? ("muted" as const) : ("up" as const),
        badge: pf.showcase ? "預覽資料" : "OKX 模擬盤 · 正常",
        sentence: `${prefix}${fig.runningCount} 個策略運行、${fig.pausedCount} 個暫停、${fig.stoppedCount} 個停止 · 帳戶持倉 ${fig.openPositionCount} 筆 · 有效槓桿 ${lev} · ${day}`,
      };
    }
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
    if (connStatus !== "ok" && connStatus !== "loading") {
      return {
        tone: "warn" as const,
        badge: "後端連線異常",
        sentence: `目前狀態 ${connDetail ?? connStatus}，待服務恢復`,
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
  }, [pf, pfData, killSwitch, risk, connStatus, connDetail, summary, runningCount, openCount]);

  return (
    <div className="flex min-h-[46px] flex-wrap items-center justify-between gap-3 rounded-[6px] border border-white/[0.07] bg-surface px-3.5 py-2 sm:px-4">
      <div className="flex flex-col items-start gap-2 min-w-0 flex-1 sm:flex-row sm:items-center sm:gap-2.5">
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-t2 font-medium shrink-0 whitespace-nowrap",
            verdict.tone === "up"
              ? "bg-ok/12 text-ok"
              : verdict.tone === "down"
              ? "bg-bad/14 text-bad"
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

function OverviewBotsSection({ className }: { className?: string }) {
  const pf = usePortfolioDashboard();
  if (pf) return <PortfolioBotsPositionsCard pf={pf} className={className} />;
  return (
    <Suspense fallback={null}>
      <LazyFallbackBotsCard className={className} />
    </Suspense>
  );
}

function OverviewActivitySection({ className }: { className?: string }) {
  const pf = usePortfolioDashboard();
  if (pf) return <PortfolioActivityCard pf={pf} className={className} />;
  return (
    <Suspense fallback={null}>
      <LazyFallbackIncidentCard className={className} />
    </Suspense>
  );
}

function Dashboard() {
  const viewMode = usePersonalOs((s) => s.overviewLayout);
  const isMobile = useIsMobile();
  const renderCard = useCallback((cardId: CardId) => {
    switch (cardId) {
      case "equity":
        return <AccountEquityBand className="h-full" />;

      case "allocation":
        return <AllocationDonutCard className="h-full" />;

      case "bots":
      case "positions":
        return <OverviewBotsSection className="h-full" />;

      case "pipeline":
        return <StrategyPipelineCard className="h-full" />;

      case "activity_deck":
      case "incidents":
      case "fills":
        return <OverviewActivitySection className="h-full" />;

      default:
        return null;
    }
  }, []);

  return (
    <PortfolioDashboardProvider>
    <AppShell
      dashboardTools={
        !isMobile && viewMode === "workspace" ? (
          <Suspense fallback={null}>
            <LazyLayoutModeToolbar />
          </Suspense>
        ) : undefined
      }
    >
      {viewMode === "focus" || isMobile ? (
        <div className="mx-auto w-full max-w-[1640px] space-y-3">
          {/* 一句話風控與總體判讀條 */}
          <DecisionSummaryStrip />

          {/* 第一層：12 欄黃金分割 — 大權益曲線 (7) + 曝險圓環 (5) */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <section className="xl:col-span-7 min-w-0 rounded-[6px] border border-white/[0.07] bg-surface overflow-hidden h-[492px] sm:h-[364px] [contain:layout_style]">
              <AccountEquityBand className="h-full" />
            </section>
            <section className="xl:col-span-5 min-w-0 rounded-[6px] border border-white/[0.07] bg-surface overflow-hidden min-h-[348px] xl:h-[364px] [contain:layout_style]">
              <AllocationDonutCard className="h-full" />
            </section>
          </div>

          {/* 第二層：12 欄黃金分割 — 策略實例與持倉 (7) + 待處理與事件審計 (5)
              左卡依內容長高（四個策略＋展開列全部看得到，不被固定高度切掉）；
              右卡用 contain:size 不參與列高計算，只跟著左卡撐滿同列、內部自己捲動，兩卡永遠等高。 */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <section className="xl:col-span-7 min-w-0 rounded-[6px] border border-white/[0.07] bg-surface overflow-hidden min-h-[320px] xl:min-h-[448px] flex flex-col [contain:layout_style]">
              <OverviewBotsSection className="flex-1" />
            </section>
            <section className="xl:col-span-5 min-w-0 rounded-[6px] border border-white/[0.07] bg-surface overflow-hidden min-h-[340px] xl:min-h-[448px] xl:[contain:size_layout_style] flex flex-col">
              <OverviewActivitySection className="flex-1 min-h-0" />
            </section>
          </div>

          {/* 第三層：全景策略管線（提案 → 研究 → 待核准 → 模擬盤 → 實盤），依策略數長高、不切列 */}
          <section className="min-w-0 rounded-[6px] border border-white/[0.07] bg-surface overflow-hidden min-h-[300px] flex flex-col [contain:layout_style]">
            <StrategyPipelineCard className="flex-1" />
          </section>
        </div>
      ) : (
        <Suspense
          fallback={
            <div className="flex h-[calc(100dvh-88px)] items-center justify-center text-t2 text-muted-foreground">
              載入多窗工作台中…
            </div>
          }
        >
          <LazyWorkspaceGrid renderCard={renderCard} />
        </Suspense>
      )}
    </AppShell>
    </PortfolioDashboardProvider>
  );
}
