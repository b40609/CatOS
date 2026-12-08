import { useEffect, useRef } from "react";
import { WorkspaceGrid } from "@/components/catos/workspace-grid";
import { WidgetGalleryDrawer } from "@/components/catos/widget-gallery-drawer";
import { StrategyPipelineCard } from "@/components/catos/strategy-pipeline-card";
import { useLayoutStore, type CardId } from "@/state/layoutStore";
import { getAllCardIds, getAllLeaves } from "@/lib/layout-tree/tree-ops";
import type { ExtendedSeamStyle } from "@/lib/layout-tree/tree-splitter";
import { useIsMobile } from "@/hooks/use-mobile";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import {
  MIN_HEIGHTS_3A,
  MIN_HEIGHTS_3C,
  MIN_HEIGHTS_SHORT_TEST,
  buildV2SevenCardScrollTree,
  buildV2SevenCardTabbedTree,
  buildV2Short175Tree,
  buildV2Standard4Tree,
  useV2LayoutLabStore,
} from "@/v2/store/v2LayoutLabStore";
import { V2EnvDataScope } from "./V2EnvDataScope";
import { V2EquityCard } from "./cards/V2EquityCard";
import { V2AllocationCard } from "./cards/V2AllocationCard";
import { V2StrategiesCard } from "./cards/V2StrategiesCard";
import { V2AuditCard } from "./cards/V2AuditCard";
import { V2MarketPulseCard, V2RiskGuardCard } from "./cards/V2OptionalCards";

const V2_INIT_FLAG_KEY = "catos_v2_binary_tree_init_v1";
const LOCKED_SEAM_STYLE: ExtendedSeamStyle = "micro";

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

function DashboardWorkspace() {
  const isMobile = useIsMobile();
  const layoutDrawerOpen = useV2WorkspaceStore((s) => s.editMode);
  const setLayoutDrawerOpen = useV2WorkspaceStore((s) => s.setEditMode);
  const setRootNode = useLayoutStore((s) => s.setRootNode);

  const multiCardMode = useV2LayoutLabStore((s) => s.multiCardMode);
  const setMultiCardMode = useV2LayoutLabStore((s) => s.setMultiCardMode);
  const activeScene = useV2LayoutLabStore((s) => s.activeScene);
  const sceneTick = useV2LayoutLabStore((s) => s.sceneTick);
  const triggerScene = useV2LayoutLabStore((s) => s.triggerScene);

  const prevModeRef = useRef(multiCardMode);
  const prevSceneTickRef = useRef(0);

  // 首次進入 v2 套用乾淨 4 卡二元分割樹
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (!localStorage.getItem(V2_INIT_FLAG_KEY)) {
      setRootNode(buildV2Standard4Tree(), true);
      try {
        localStorage.setItem(V2_INIT_FLAG_KEY, "1");
      } catch {}
    }
  }, [setRootNode]);

  // 快捷場景（4卡 / 7卡全開 / 拉矮壓測）同步套用到 3A 或 3C 分割樹
  useEffect(() => {
    if (sceneTick === prevSceneTickRef.current) return;
    prevSceneTickRef.current = sceneTick;

    if (activeScene === "4cards") {
      setRootNode(buildV2Standard4Tree(), true);
    } else if (activeScene === "short175") {
      setRootNode(buildV2Short175Tree(), true);
    } else if (activeScene === "7cards") {
      setRootNode(
        multiCardMode === "3C" ? buildV2SevenCardScrollTree() : buildV2SevenCardTabbedTree(),
        true
      );
    }
  }, [sceneTick, activeScene, multiCardMode, setRootNode]);

  // 切換 3A（一屏分頁）↔ 3C（舒展捲動）時，智慧轉換 6–7 卡結構
  useEffect(() => {
    const prev = prevModeRef.current;
    prevModeRef.current = multiCardMode;
    if (prev === multiCardMode) return;

    const currentTree = useLayoutStore.getState().rootNode;
    const leaves = getAllLeaves(currentTree);
    const hasTabs = leaves.some((l) => l.tabs && l.tabs.length > 1);
    const allIds = getAllCardIds(currentTree);

    if (multiCardMode === "3C") {
      if (hasTabs || activeScene === "7cards" || allIds.length >= 6) {
        setRootNode(buildV2SevenCardScrollTree(), true);
      }
    } else {
      if (activeScene === "7cards" || (!hasTabs && allIds.length >= 6)) {
        setRootNode(buildV2SevenCardTabbedTree(), true);
      }
    }
  }, [multiCardMode, activeScene, setRootNode]);

  // 快捷鍵 Alt+M / Alt+W 開啟看板排版與卡片庫抽屜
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

  const minHeightsOverride =
    activeScene === "short175"
      ? MIN_HEIGHTS_SHORT_TEST
      : multiCardMode === "3C"
      ? MIN_HEIGHTS_3C
      : MIN_HEIGHTS_3A;
  const minColPixel = activeScene === "short175" ? 130 : 145;

  return (
    <div
      data-testid="v2-workspace-host"
      data-seam="1B"
      data-scale="2A"
      data-multi={multiCardMode}
      className={
        isMobile
          ? "v2-workspace-host w-full min-w-0"
          : "v2-workspace-host flex flex-1 min-h-0 w-full min-w-0 flex-col overflow-hidden"
      }
    >
      <WorkspaceGrid
        renderCard={renderV2Card}
        fillContainer={!isMobile}
        seamOverride={LOCKED_SEAM_STYLE}
        minHeightsOverride={minHeightsOverride}
        minColPixel={minColPixel}
        enableTabStacking={multiCardMode === "3A"}
      />

      {/* 版面與卡片配置抽屜：含 3A 一屏分頁 / 3C 舒展捲動雙模式切換、快速 4/7 卡場景與卡片開關 */}
      <WidgetGalleryDrawer
        isOpen={layoutDrawerOpen}
        onClose={() => setLayoutDrawerOpen(false)}
        multiCardMode={multiCardMode}
        onChangeMultiCardMode={setMultiCardMode}
        onApplyQuickScene={(sc) => triggerScene(sc)}
      />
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
  const isMobile = useIsMobile();
  return (
    <div
      className={
        isMobile
          ? "w-full min-w-0"
          : "flex flex-1 min-h-0 w-full min-w-0 flex-col overflow-hidden"
      }
    >
      <V2EnvDataScope>
        <DashboardWorkspace />
      </V2EnvDataScope>
    </div>
  );
}
