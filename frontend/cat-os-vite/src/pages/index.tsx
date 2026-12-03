import { useEffect, useState } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import { LayoutGrid, Plus, Sparkles } from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { AccountEquityBand } from "@/components/catos/account-equity-band";
import { BotsPositionsCard } from "@/components/catos/bots-positions-card";
import { StrategyPipelineCard } from "@/components/catos/strategy-pipeline-card";
import { AllocationDonutCard } from "@/components/catos/allocation-donut-card";
import { LayoutModeToolbar } from "@/components/catos/layout-mode-toolbar";
import { UnifiedIncidentActivityCard } from "@/components/catos/unified-incident-activity-card";
import { WorkspaceGrid } from "@/components/catos/workspace-grid";
import {
  ActivityCard,
  Card,
  EmptyHint,
  EquityAreaChart,
  ExposureCard,
  KpiTile,
  Money,
  Pill,
  PositionsCard,
  RefreshAccountButton,
  SchedulerLine,
  SegTabs,
  StrategyPnlChart,
  StrategyTable,
  useInstances,
  useSingleBot,
} from "@/components/catos/instance-widgets";
import { instanceStatus, isoMs } from "@/adapters/strategy-instances-adapter";
import type { CardId } from "@/state/layoutStore";
import { formatDateTime, formatDecimal, toPlotNumber } from "@/lib/format";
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

function TradingOverview() {
  const { data, error, reload } = useInstances(15000);
  const singleBot = useSingleBot();
  const [chart, setChart] = useState<"equity" | "strategies">("equity");

  if (!data) {
    return (
      <div className="rounded-2xl border border-white/[0.07] bg-surface">
        <EmptyHint text={error ? `讀不到交易狀態：${error}` : "讀取中…"} />
      </div>
    );
  }
  const account = data.account;
  const eqCurve = data.equity_curve ?? [];
  const eqSpark = eqCurve.slice(-120).map(([, v]) => toPlotNumber(v));
  const running = data.instances.filter((i) => i.state === "running").length;
  const attention = data.instances.filter((i) => instanceStatus(i).tone === "bad").length + (singleBot.run?.stale ? 1 : 0);
  const todayPnl =
    account && data.day_baseline_usdt && toPlotNumber(data.day_baseline_usdt) > 0
      ? (toPlotNumber(account.equity_usdt) - toPlotNumber(data.day_baseline_usdt)).toFixed(2)
      : null;
  const todayPct =
    todayPnl !== null ? ((toPlotNumber(todayPnl) / toPlotNumber(data.day_baseline_usdt)) * 100).toFixed(2) : null;

  return (
    <div className="mx-auto w-full max-w-[1640px] space-y-3">
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-white/[0.07] bg-surface px-4 py-2.5">
        <SchedulerLine data={data} />
        {attention > 0 ? <Pill tone="bad">需要處理 {attention}</Pill> : <Pill tone="ok">沒有待處理</Pill>}
        <Pill tone={data.kill_switch_engaged ? "bad" : "muted"}>Kill-Switch {data.kill_switch_engaged ? "已觸發" : "未觸發"}</Pill>
        {data.disaster_latched && <Pill tone="bad">日損鎖定中：只減不增</Pill>}
        <span className="ml-auto flex items-center gap-2 text-t2 text-muted-foreground">
          帳戶快照 {account ? formatDateTime(isoMs(account.ts)) : "還沒有"}
          <RefreshAccountButton onDone={() => void reload()} />
        </span>
      </div>

      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <KpiTile
          label="OKX 模擬盤權益"
          value={<Money value={account?.equity_usdt ?? null} />}
          sub={account ? <>可用 <Money value={account.avail_usdt} /></> : "等帳戶快照"}
          spark={eqSpark}
        />
        <KpiTile
          label="今日損益（台北 00:00 起）"
          value={<Money value={todayPnl} sign />}
          sub={todayPct !== null ? <span className={toPlotNumber(todayPct) > 0 ? "text-up" : toPlotNumber(todayPct) < 0 ? "text-down" : ""}>{`${toPlotNumber(todayPct) > 0 ? "+" : ""}${todayPct}%`}</span> : "今天還沒有基準"}
        />
        <KpiTile
          label="保證金使用率"
          value={<span className="font-mono">{account ? `${formatDecimal(account.margin_usage_pct, { digits: 1 })}%` : "—"}</span>}
          sub={account ? <>已用 <Money value={account.imr_usdt} /> · 未實現 <Money value={account.upl_usdt} sign /></> : undefined}
        />
        <KpiTile
          label="運行中的策略"
          value={<span className="font-mono">{running + (singleBot.run?.state === "running" ? 1 : 0)}</span>}
          sub={`共 ${data.instances.length + 1} 個 · 資金已分配 ${formatDecimal(data.alloc_used_pct, { digits: 0 })}%`}
        />
      </div>

      <Card
        title={<>我的策略 <span className="text-t2 font-normal text-muted-foreground">每列一個獨立策略，點名稱看詳情</span></>}
        meta={
          <Link to="/strategies" className="inline-flex h-7 items-center gap-1 rounded-full bg-primary px-3 text-t2 font-semibold text-primary-foreground hover:bg-primary/90">
            <Plus className="size-3.5" /> 啟用策略
          </Link>
        }
        bodyClassName="p-0"
      >
        <StrategyTable data={data} onChanged={() => void reload()} singleBot={singleBot.run} />
      </Card>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Card
          className="xl:col-span-7"
          title={chart === "equity" ? "帳戶權益" : "各策略估算損益"}
          meta={
            <SegTabs
              value={chart}
              onChange={(v) => setChart(v as typeof chart)}
              items={[
                { id: "equity", label: "帳戶權益" },
                { id: "strategies", label: "各策略損益" },
              ]}
            />
          }
        >
          {chart === "equity" ? <EquityAreaChart points={eqCurve} height={240} /> : <StrategyPnlChart instances={data.instances} height={240} />}
          {chart === "strategies" && <p className="mt-1 text-t1 text-muted-foreground">策略損益是用各自的目標部位按市價估算，不含手續費與資金費。</p>}
        </Card>
        <div className="xl:col-span-5">
          <ExposureCard data={data} />
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <div className="min-w-0 xl:col-span-7">
          <PositionsCard data={data} />
        </div>
        <div className="min-w-0 xl:col-span-5">
          <ActivityCard data={data} />
        </div>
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
        <TradingOverview />
      ) : (
        <WorkspaceGrid renderCard={renderCard} />
      )}
    </AppShell>
  );
}
