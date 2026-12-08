import { useEffect, useMemo } from "react";
import { ArrowUpRight, Lock } from "lucide-react";
import {
  PortfolioDashboardProvider,
  StaticPortfolioDashboardProvider,
} from "@/state/dashboardData";
import { buildShowcaseInstances } from "@/adapters/showcase-instances";
import { WorkspaceGrid } from "@/components/catos/workspace-grid";
import { WidgetGalleryDrawer } from "@/components/catos/widget-gallery-drawer";
import { StrategyPipelineCard } from "@/components/catos/strategy-pipeline-card";
import { useLayoutStore, type CardId } from "@/state/layoutStore";
import type { LayoutNode } from "@/lib/layout-tree/types";
import { useRouter } from "@/lib/router";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { V2EquityCard } from "./cards/V2EquityCard";
import { V2AllocationCard } from "./cards/V2AllocationCard";
import { V2StrategiesCard } from "./cards/V2StrategiesCard";
import { V2AuditCard } from "./cards/V2AuditCard";
import { V2MarketPulseCard, V2RiskGuardCard } from "./cards/V2OptionalCards";

const V2_INIT_FLAG_KEY = "catos_v2_binary_tree_init_v1";

/** 首次進入 v2 時建立乾淨克制的 4 卡二元分割樹（上 64:36 權益＋比例尺圓餅；下 58:42 策略持倉＋原樣審計） */
function buildCleanV2DefaultTree(): LayoutNode {
  return {
    id: "v2-split-root",
    type: "split",
    direction: "col",
    ratio: 0.5,
    first: {
      id: "v2-split-top",
      type: "split",
      direction: "row",
      ratio: 0.64,
      first: { id: "v2-leaf-equity", type: "leaf", cardId: "equity" },
      second: { id: "v2-leaf-allocation", type: "leaf", cardId: "allocation" },
    },
    second: {
      id: "v2-split-bottom",
      type: "split",
      direction: "row",
      ratio: 0.58,
      first: { id: "v2-leaf-bots", type: "leaf", cardId: "bots" },
      second: { id: "v2-leaf-audit", type: "leaf", cardId: "activity_deck" },
    },
  };
}

function renderV2Card(cardId: CardId) {
  switch (cardId) {
    case "equity":
      return <V2EquityCard />;
    case "allocation":
      return <V2AllocationCard />;
    case "bots":
    case "positions":
    case "bot_inspector":
      return <V2StrategiesCard />;
    case "activity_deck":
    case "incidents":
    case "fills":
      return <V2AuditCard />;
    case "market_watch":
      return <V2MarketPulseCard />;
    case "strategy_intents":
      return <V2RiskGuardCard />;
    case "pipeline":
      return <StrategyPipelineCard className="border-0 bg-transparent shadow-none" />;
    default:
      return <V2EquityCard />;
  }
}

function LiveShowcaseBanner() {
  const { navigate } = useRouter();
  return (
    <div
      className="mb-2.5 flex flex-wrap items-center justify-between gap-2 rounded-md px-3.5 py-2 text-t2"
      style={{
        border: "1px solid rgba(217, 83, 96, 0.35)",
        background: "rgba(217, 83, 96, 0.09)",
      }}
    >
      <div className="flex items-center gap-2 min-w-0">
        <Lock className="size-3.5 shrink-0" style={{ color: "var(--v2-down)" }} />
        <span className="font-semibold" style={{ color: "var(--v2-down)" }}>
          OKX 實盤 · 程式層硬鎖
        </span>
        <span className="text-muted-foreground truncate">
          目前顯示示範假資料供預覽版面與互動，未連線實盤且絕不送出任何實盤委託
        </span>
      </div>
      <button
        type="button"
        onClick={() => navigate("/live")}
        className="inline-flex shrink-0 items-center gap-1 rounded px-2 py-0.5 text-t1 font-medium text-foreground hover:opacity-85 cursor-pointer"
        style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
      >
        <span>實盤前置檢核</span>
        <ArrowUpRight className="size-3" />
      </button>
    </div>
  );
}

function DashboardWorkspace() {
  const layoutDrawerOpen = useV2WorkspaceStore((s) => s.editMode);
  const setLayoutDrawerOpen = useV2WorkspaceStore((s) => s.setEditMode);
  const setRootNode = useLayoutStore((s) => s.setRootNode);

  // 首次進入 v2 套用乾淨 4 卡二元分割樹；之後保留使用者自由拖曳與儲存的自訂排版
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (!localStorage.getItem(V2_INIT_FLAG_KEY)) {
      setRootNode(buildCleanV2DefaultTree(), true);
      try {
        localStorage.setItem(V2_INIT_FLAG_KEY, "1");
      } catch {}
    }
  }, [setRootNode]);

  // 快捷鍵 Alt+M / Alt+W 快速開啟看板排版與卡片庫抽屜（與 18770 一致）
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && (e.key.toLowerCase() === "m" || e.key.toLowerCase() === "w")) {
        e.preventDefault();
        setLayoutDrawerOpen(!useV2WorkspaceStore.getState().editMode);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [setLayoutDrawerOpen]);

  return (
    <div className="v2-workspace-host w-full min-w-0">
      {/* 18770 原版二元切分樹引擎：隨時拖曳頂部換位/分裂（實時流體預演）+ 120 FPS 分割線拉伸 + 雙擊復位 */}
      <WorkspaceGrid renderCard={renderV2Card} />

      {/* 18770 原版卡片庫與排版設定抽屜：新增/隱藏卡片、拖放加入、儲存與切換自訂命名排版 */}
      <WidgetGalleryDrawer isOpen={layoutDrawerOpen} onClose={() => setLayoutDrawerOpen(false)} />
    </div>
  );
}

/**
 * 總覽三軌資料口徑：
 * - 虛擬 (local)：讀真實本機模擬後端 (catStore)
 * - OKX 模擬 (demo)：讀真實 OKX Demo 四大策略帳本 (PortfolioDashboardProvider)
 * - OKX 實盤 (live)：程式層硬鎖，顯示明確標註之示範假資料 (StaticPortfolioDashboardProvider)
 */
export function V2Dashboard() {
  const envMode = useV2WorkspaceStore((s) => s.envMode);
  const showcaseData = useMemo(() => buildShowcaseInstances(), []);

  if (envMode === "live") {
    return (
      <StaticPortfolioDashboardProvider
        data={showcaseData}
        envLabel="OKX 實盤硬鎖 · 示範假資料"
      >
        <LiveShowcaseBanner />
        <DashboardWorkspace />
      </StaticPortfolioDashboardProvider>
    );
  }

  if (envMode === "demo") {
    return (
      <PortfolioDashboardProvider pollMs={15000}>
        <DashboardWorkspace />
      </PortfolioDashboardProvider>
    );
  }

  // envMode === "local"：本機虛擬模擬真資料（不掛 PortfolioDashboardProvider，全部卡片直連 catStore）
  return <DashboardWorkspace />;
}
