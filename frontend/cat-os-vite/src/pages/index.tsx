import { useState } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import { AlertTriangle, ArrowRight, Plus } from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { LayoutModeToolbar } from "@/components/catos/layout-mode-toolbar";
import { WorkspaceGrid } from "@/components/catos/workspace-grid";
import { StrategyPipelineCard } from "@/components/catos/strategy-pipeline-card";
import { PortfolioEquityBand } from "@/components/catos/portfolio-equity-band";
import {
  ActivityCard,
  Card,
  EmptyHint,
  ExposureCard,
  PositionsCard,
  heldPositions,
  SegTabs,
  StrategyTable,
  useInstances,
  useSingleBot,
} from "@/components/catos/instance-widgets";
import { usePersonalOs } from "@/state/personalOsStore";
import type { CardId } from "@/state/layoutStore";
import { useIsMobile } from "@/hooks/use-mobile";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "系統總覽 · catOS Quant OS" },
      { name: "description", content: "catOS 量化作業系統總覽：雙欄髮絲帳本、獨立策略啟停、曝險歸屬與本機帳本事件審計。" },
    ],
  }),
  component: Dashboard,
});

function FocusOverview() {
  const { data, error, reload } = useInstances(15000);
  const singleBot = useSingleBot();
  const [deckTab, setDeckTab] = useState<"strategies" | "positions">("strategies");

  if (!data) {
    return (
      <div className="rounded-md border border-border bg-surface">
        <EmptyHint text={error ? `讀不到本機帳本狀態：${error}` : "讀取本機帳本中…"} />
      </div>
    );
  }

  const singleBotRunning = singleBot.run?.state === "running";
  const posCount = heldPositions(data).length;

  return (
    <div className="mx-auto w-full max-w-[1640px] space-y-3">
      {/* 僅於舊單幣 Bot 真的運行中時提醒，平時不跟現行獨立策略搶版面 */}
      {singleBotRunning && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-warn/40 bg-warn/10 px-3.5 py-2 text-t2 text-foreground">
          <div className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0 text-warn" />
            <span>
              舊版單幣 Bot（<strong className="font-mono">{singleBot.run?.strategy_id}</strong>）目前仍在運行中，請確認是否需管理或停止。
            </span>
          </div>
          <Link
            to="/demo-bot"
            className="inline-flex items-center gap-1 rounded border border-warn/50 bg-background/70 px-2.5 py-1 font-mono text-t1 font-semibold text-warn hover:bg-warn/15"
          >
            前往管理 <ArrowRight className="size-3" />
          </Link>
        </div>
      )}

      {/* 第一層 12 欄黃金分割（7 : 5）：7777 雙欄髮絲帳本權益卡 + 曝險環圈卡 */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <PortfolioEquityBand data={data} onReload={() => void reload()} className="xl:col-span-7" />
        <div className="xl:col-span-5">
          <ExposureCard data={data} />
        </div>
      </div>

      {/* 第二層 12 欄黃金分割（7 : 5）：我的策略獨立實例 / 帳戶持倉合一卡 + 事件委託審計卡 */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Card
          className="xl:col-span-7"
          title="我的策略"
          meta={
            <div className="flex items-center gap-2">
              <SegTabs
                value={deckTab}
                onChange={(v) => setDeckTab(v as typeof deckTab)}
                items={[
                  { id: "strategies", label: `策略(${data.instances.length})` },
                  { id: "positions", label: `持倉(${posCount})` },
                ]}
              />
              <Link
                to="/strategies"
                title="前往策略中心管理與新增策略"
                className="inline-flex size-7 items-center justify-center rounded border border-primary/50 bg-primary/15 text-primary hover:bg-primary/25 transition-colors"
              >
                <Plus className="size-3.5" />
              </Link>
            </div>
          }
          bodyClassName="p-0"
        >
          {deckTab === "strategies" ? (
            <StrategyTable data={data} onChanged={() => void reload()} />
          ) : (
            <div className="p-0">
              <PositionsCard data={data} />
            </div>
          )}
        </Card>

        <div className="min-w-0 xl:col-span-5">
          <ActivityCard data={data} />
        </div>
      </div>

      {/* 第三層：全景策略管線（7777 小圓角外殼） */}
      <section className="min-w-0 overflow-hidden rounded-md border border-border bg-surface min-h-[280px] xl:h-[320px]">
        <StrategyPipelineCard className="h-full" />
      </section>
    </div>
  );
}

function MultiPaneOverview() {
  const { data, error, reload } = useInstances(15000);

  if (!data) {
    return (
      <div className="rounded-md border border-border bg-surface">
        <EmptyHint text={error ? `讀不到本機帳本狀態：${error}` : "讀取本機帳本中…"} />
      </div>
    );
  }

  const renderCard = (cardId: CardId) => {
    switch (cardId) {
      case "equity":
        return <PortfolioEquityBand data={data} onReload={() => void reload()} className="h-full border-0 rounded-none" />;
      case "allocation":
        return <ExposureCard data={data} />;
      case "positions":
        return <PositionsCard data={data} />;
      case "bots":
        return (
          <Card title="我的策略" bodyClassName="p-0" className="h-full border-0 rounded-none">
            <StrategyTable data={data} onChanged={() => void reload()} />
          </Card>
        );
      case "pipeline":
        return <StrategyPipelineCard className="h-full" />;
      case "activity_deck":
      case "incidents":
      case "fills":
        return <ActivityCard data={data} />;
      default:
        return null;
    }
  };

  return <WorkspaceGrid renderCard={renderCard} />;
}

function Dashboard() {
  const overviewLayout = usePersonalOs((s) => s.overviewLayout);
  const isMobile = useIsMobile();
  const isWorkspace = !isMobile && overviewLayout === "workspace";

  return (
    <AppShell dashboardTools={isWorkspace ? <LayoutModeToolbar /> : undefined}>
      {isWorkspace ? <MultiPaneOverview /> : <FocusOverview />}
    </AppShell>
  );
}
