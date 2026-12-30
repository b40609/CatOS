import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { WorkspaceGrid } from "@/components/catos/workspace-grid";
import { hadSavedLayout, useLayoutStore, type CardId, type LayoutPresetId } from "@/state/layoutStore";
import {
  collapseTreeToTabbed,
  expandTabbedTreeToScroll,
  getAllLeaves,
} from "@/lib/layout-tree/tree-ops";
import type { ExtendedSeamStyle } from "@/lib/layout-tree/tree-splitter";
import { useIsMobile } from "@/hooks/use-mobile";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import {
  MIN_HEIGHTS_3A,
  MIN_HEIGHTS_3C,
  MIN_HEIGHTS_SHORT_TEST,
  buildV2Short175Tree,
  useV2LayoutLabStore,
} from "@/v2/store/v2LayoutLabStore";
import { V2EnvDataScope } from "./V2EnvDataScope";
import { PortfolioAccess } from "./PortfolioAccess";
import { V2EquityCard } from "./cards/V2EquityCard";
import { V2AllocationCard } from "./cards/V2AllocationCard";
import { V2StrategiesCard } from "./cards/V2StrategiesCard";
import { V2AuditCard } from "./cards/V2AuditCard";

// 預設隱藏之抽屜與選配卡片改為懶載入，縮減首屏 JS 傳輸與解析成本
const LazyWidgetGalleryDrawer = lazy(() =>
  import("@/components/catos/widget-gallery-drawer").then((m) => ({
    default: m.WidgetGalleryDrawer,
  }))
);
const LazyStrategyPipelineCard = lazy(() =>
  import("@/components/catos/strategy-pipeline-card").then((m) => ({
    default: m.StrategyPipelineCard,
  }))
);
const LazyV2MarketPulseCard = lazy(() =>
  import("./cards/V2OptionalCards").then((m) => ({ default: m.V2MarketPulseCard }))
);
const LazyV2RiskGuardCard = lazy(() =>
  import("./cards/V2OptionalCards").then((m) => ({ default: m.V2RiskGuardCard }))
);

function CardFallback() {
  return (
    <div className="flex h-full min-h-[120px] items-center justify-center text-t2 text-muted-foreground">
      載入卡片中…
    </div>
  );
}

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
      return (
        <Suspense fallback={<CardFallback />}>
          <LazyV2MarketPulseCard />
        </Suspense>
      );
    case "strategy_intents":
      return (
        <Suspense fallback={<CardFallback />}>
          <LazyV2RiskGuardCard />
        </Suspense>
      );
    case "pipeline":
      return (
        <Suspense fallback={<CardFallback />}>
          <LazyStrategyPipelineCard className="border-0 bg-transparent shadow-none" />
        </Suspense>
      );
    default:
      return <V2EquityCard />;
  }
}

function DashboardWorkspace() {
  const isMobile = useIsMobile();
  const layoutDrawerOpen = useV2WorkspaceStore((s) => s.editMode);
  const setLayoutDrawerOpen = useV2WorkspaceStore((s) => s.setEditMode);
  const setRootNode = useLayoutStore((s) => s.setRootNode);
  const applyLayoutPreset = useLayoutStore((s) => s.applyLayoutPreset);

  const multiCardMode = useV2LayoutLabStore((s) => s.multiCardMode);
  const setMultiCardMode = useV2LayoutLabStore((s) => s.setMultiCardMode);
  const activeScene = useV2LayoutLabStore((s) => s.activeScene);
  const sceneTick = useV2LayoutLabStore((s) => s.sceneTick);
  const clearActiveScene = useV2LayoutLabStore((s) => s.clearActiveScene);

  const prevModeRef = useRef(multiCardMode);
  const prevSceneTickRef = useRef(0);
  const [drawerEverOpened, setDrawerEverOpened] = useState(layoutDrawerOpen);

  useEffect(() => {
    if (layoutDrawerOpen && !drawerEverOpened) setDrawerEverOpened(true);
  }, [layoutDrawerOpen, drawerEverOpened]);

  // 首次進入 v2 套用乾淨 4 卡二元分割樹
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (!localStorage.getItem(V2_INIT_FLAG_KEY)) {
      if (!hadSavedLayout) applyLayoutPreset("tsplit", { multiCardMode, silent: true });
      try {
        localStorage.setItem(V2_INIT_FLAG_KEY, "1");
      } catch {}
    }
  }, [applyLayoutPreset, multiCardMode]);

  // 快捷場景（含 URL query ?scene=4cards|7cards|short175）同步套用
  useEffect(() => {
    if (sceneTick === prevSceneTickRef.current) return;
    prevSceneTickRef.current = sceneTick;

    if (activeScene === "4cards") {
      applyLayoutPreset("tsplit", { multiCardMode, silent: true });
    } else if (activeScene === "short175") {
      setRootNode(buildV2Short175Tree(), true);
    } else if (activeScene === "7cards") {
      applyLayoutPreset("full9", { multiCardMode, silent: true });
    }
  }, [sceneTick, activeScene, multiCardMode, applyLayoutPreset, setRootNode]);

  // 切換 3A（分頁疊合）↔ 3C（展開捲動）時，完全依據目前真實分割樹無損轉換，不拿過時 scene 覆寫單卡或自訂佈局
  useEffect(() => {
    const prev = prevModeRef.current;
    prevModeRef.current = multiCardMode;
    if (prev === multiCardMode) return;

    const currentTree = useLayoutStore.getState().rootNode;
    if (!currentTree) return;
    const leaves = getAllLeaves(currentTree);
    const hasTabs = leaves.some((l) => l.tabs && l.tabs.length > 1);

    if (multiCardMode === "3C") {
      if (hasTabs) {
        const expanded = expandTabbedTreeToScroll(currentTree);
        if (expanded && expanded !== currentTree) {
          setRootNode(expanded, true);
        }
      }
    } else {
      if (leaves.length > 4) {
        const collapsed = collapseTreeToTabbed(currentTree);
        if (collapsed && collapsed !== currentTree) {
          setRootNode(collapsed, true);
        }
      }
    }
  }, [multiCardMode, setRootNode]);

  const handleApplyPreset = (presetId: LayoutPresetId) => {
    clearActiveScene();
    applyLayoutPreset(presetId, { multiCardMode });
  };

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

      {/* 版面與卡片配置抽屜：含 3A 分頁疊合 / 3C 展開捲動切換、預設佈局、自訂工作區與卡片開關（首次開啟才載入 chunk） */}
      {drawerEverOpened && (
        <Suspense fallback={null}>
          <LazyWidgetGalleryDrawer
            isOpen={layoutDrawerOpen}
            onClose={() => setLayoutDrawerOpen(false)}
            multiCardMode={multiCardMode}
            onChangeMultiCardMode={setMultiCardMode}
            onApplyPreset={handleApplyPreset}
            onApplyQuickScene={(sc) => handleApplyPreset(sc === "7cards" ? "full9" : "tsplit")}
          />
        </Suspense>
      )}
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
        <PortfolioAccess />
        <DashboardWorkspace />
      </V2EnvDataScope>
    </div>
  );
}
