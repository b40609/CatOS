import { useState, useRef, useEffect, useCallback, useMemo, type ReactNode } from "react";
import {
  useLayoutStore,
  RECOMMENDED_PRESETS,
  type CardId,
} from "@/state/layoutStore";
import {
  countLeaves,
  getAllCardIds,
  moveAndSplit,
  popOutTabFromLeaf,
  finalizeTree,
  calculateTreeMinHeight,
} from "@/lib/layout-tree/tree-ops";
import { TreeNodeRenderer } from "@/lib/layout-tree/tree-node-renderer";
import type { ExtendedSeamStyle } from "@/lib/layout-tree/tree-splitter";
import type { LayoutNode, DropPosition } from "@/lib/layout-tree/types";
import { ALL_CARDS, CARD_DEFAULT_MIN_HEIGHTS } from "./card-registry";
import { LayoutGrid, Plus, ArrowRight, Layers } from "lucide-react";
import { useIsMobile } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

interface WorkspaceGridProps {
  renderCard: (cardId: CardId) => ReactNode;
  /** 貼滿父容器 100% 高度（修復 v2 總覽底部多扣 36px 黑洞；預設 false 相容舊版） */
  fillContainer?: boolean;
  /** 覆寫卡片邊縫樣式（供 v2 軸 1 的 1A / 1B / legacy 切換） */
  seamOverride?: ExtendedSeamStyle;
  /** 覆寫各卡片最小安全高度表（供 3A / 3C / 拉矮壓測切換） */
  minHeightsOverride?: Partial<Record<CardId, number>>;
  /** 分割線拖曳縱向最小像素底線 */
  minColPixel?: number;
  /** 啟用 3A 同格頁籤堆疊互動（拖到卡片中央即疊為頁籤，並渲染頁籤列） */
  enableTabStacking?: boolean;
}

interface LeafSnapshot {
  id: string;
  cardId: CardId;
  rect: DOMRect;
}

interface DraggingState {
  sourceLeafId: string;
  sourceCardId: CardId;
}


function EmptyWorkspacePrompt() {
  const { applyLayoutPreset, addNewCard } = useLayoutStore();

  return (
    <div className="h-full w-full flex flex-col items-center justify-center p-6 select-none bg-surface/30 backdrop-blur-sm animate-in fade-in zoom-in-95 duration-200">
      <div className="max-w-[820px] w-full flex flex-col items-center text-center gap-5">
        {/* 微型狀態徽章 */}
        <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full border border-primary/30 bg-primary/10 text-primary text-t3 font-mono shadow-xs">
          <span className="size-1.5 rounded-full bg-primary animate-pulse" />
          工作區目前已清空 · 自由自訂模式
        </div>

        {/* 標題與說明 */}
        <div className="flex flex-col gap-1.5">
          <h2 className="text-xl font-bold text-foreground tracking-tight flex items-center justify-center gap-2">
            <LayoutGrid className="size-5 text-primary" />
            自訂您的 CatOS 量化戰情面板
          </h2>
          <p className="text-xs text-muted-foreground leading-relaxed max-w-lg">
            您已關閉所有卡片。可直接點選下方推薦的量化戰情排版立即就位，或透過快捷按鈕單點加入所需卡片：
          </p>
        </div>

        {/* 推薦預設排版卡片網格 (4 個主要推薦 + 單卡) */}
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-2.5 w-full mt-1">
          {RECOMMENDED_PRESETS.filter((p) => p.id !== "empty" && p.id !== "focus_positions").map((preset) => (
            <button
              key={preset.id}
              type="button"
              onClick={() => applyLayoutPreset(preset.id)}
              className="flex flex-col items-start p-3 rounded-lg border border-border/80 bg-surface/90 hover:border-primary/60 hover:bg-secondary/50 text-left transition-all group cursor-pointer shadow-xs"
            >
              <div className="flex items-center justify-between w-full mb-1.5">
                <span className="text-t4 font-bold text-foreground group-hover:text-primary transition-colors">
                  {preset.shortName}
                </span>
                <span className="text-t1 font-mono px-1.5 py-0.2 rounded bg-primary/15 text-primary border border-primary/30 font-semibold">
                  {preset.cardCount} 卡
                </span>
              </div>
              <p className="text-t2 text-muted-foreground leading-tight line-clamp-2">
                {preset.desc}
              </p>
              <span className="mt-3 text-t2 font-mono text-primary font-semibold flex items-center gap-1 group-hover:translate-x-0.5 transition-transform">
                套用排版 <ArrowRight className="size-3" />
              </span>
            </button>
          ))}
        </div>

        {/* 快捷單卡加入區 */}
        <div className="flex flex-col items-center gap-2 mt-2 w-full pt-4 border-t border-border/60">
          <span className="text-t2 font-mono text-muted-foreground flex items-center gap-1.5">
            <Layers className="size-3.5 text-primary/70" />
            或由零開始自由單點組裝卡片：
          </span>
          <div className="flex flex-wrap items-center justify-center gap-1.5 max-w-2xl">
            {ALL_CARDS.map((card) => (
              <button
                key={card.id}
                type="button"
                onClick={() => addNewCard(card.id)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-t3 font-mono font-medium border border-border/70 bg-secondary/60 hover:bg-primary/15 hover:border-primary/50 hover:text-primary text-foreground transition-all cursor-pointer shadow-2xs"
              >
                <Plus className="size-3 text-primary" />
                <span>{card.nameZh}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export function WorkspaceGrid({
  renderCard,
  fillContainer = false,
  seamOverride,
  minHeightsOverride,
  minColPixel,
  enableTabStacking = false,
}: WorkspaceGridProps) {
  const {
    rootNode,
    setRootNode,
    updateSplitRatio,
    removeLeafNode,
    addTabToLeafNode,
    switchLeafTabNode,
    removeTabFromLeafNode,
    showToast,
  } = useLayoutStore();

  const containerRef = useRef<HTMLDivElement>(null);
  const [isResizing, setIsResizing] = useState(false);
  const isMobile = useIsMobile();

  // 實時流體排版預演 (Live Fluid Morphing) 狀態
  const [draggingInfo, setDraggingInfo] = useState<DraggingState | null>(null);
  const [previewTree, setPreviewTree] = useState<LayoutNode | null>(null);
  const [previewTabTargetId, setPreviewTabTargetId] = useState<string | null>(null);

  // 幾何位置快照：在 pointerdown 瞬間固化，杜絕 DOM 重排造成的震顫跳動迴圈 (Jitter Loop)
  const leafSnapshotsRef = useRef<LeafSnapshot[]>([]);
  const currentHoverRef = useRef<{ targetLeafId: string; pos: DropPosition } | null>(null);
  const rootNodeRef = useRef(rootNode);
  rootNodeRef.current = rootNode;

  const draggingInfoRef = useRef(draggingInfo);
  draggingInfoRef.current = draggingInfo;

  const previewTreeRef = useRef(previewTree);
  previewTreeRef.current = previewTree;

  // 統計目前樹中卡片數
  const totalLeaves = countLeaves(rootNode);
  const canRemove = totalLeaves > 1;

  // 120 FPS 自由拉伸比例處理
  const handleRatioChange = (splitId: string, ratio: number, persist: boolean) => {
    if (!persist) {
      setIsResizing(true);
    } else {
      setIsResizing(false);
    }
    updateSplitRatio(splitId, ratio, persist);
  };

  const handleResetSplit = (splitId: string) => {
    updateSplitRatio(splitId, splitId === "split-root" ? 0.6 : 0.5, true);
  };

  // 開始拖曳卡片 (由卡片頂部 44px 標題列或卡片庫抽屜觸發)
  const handleStartDrag = useCallback(
    (sourceLeafId: string, sourceCardId: CardId, _e?: React.PointerEvent) => {
      // 1. 快照當前所有卡片的真實視口幾何位置 (安定判定基準)
      const snapshots: LeafSnapshot[] = [];
      const leafElements = document.querySelectorAll<HTMLElement>("[data-leaf-id]");
      leafElements.forEach((el) => {
        const id = el.getAttribute("data-leaf-id");
        const cardId = el.getAttribute("data-card-id") as CardId;
        if (id && cardId && !id.startsWith("preview-slot-")) {
          snapshots.push({
            id,
            cardId,
            rect: el.getBoundingClientRect(),
          });
        }
      });

      leafSnapshotsRef.current = snapshots;
      currentHoverRef.current = null;
      setDraggingInfo({ sourceLeafId, sourceCardId });
      setPreviewTree(null);
    },
    []
  );

  // 全域監聽從卡片庫抽屜觸發的拖曳放置事件
  useEffect(() => {
    const handleGalleryDrag = (e: Event) => {
      const customEvent = e as CustomEvent<{ cardId: CardId; clientX?: number; clientY?: number }>;
      if (!customEvent.detail?.cardId) return;
      handleStartDrag(`gallery-new-${customEvent.detail.cardId}`, customEvent.detail.cardId);
    };

    window.addEventListener("catos-start-gallery-drag", handleGalleryDrag);
    return () => window.removeEventListener("catos-start-gallery-drag", handleGalleryDrag);
  }, [handleStartDrag]);

  // 全域監聽滑鼠 Pointer Events，達成實時流體排版預演
  useEffect(() => {
    if (!draggingInfo) return;

    const handlePointerMove = (e: PointerEvent) => {
      const currentDrag = draggingInfoRef.current;
      if (!currentDrag) return;

      const clientX = e.clientX;
      const clientY = e.clientY;

      // 檢查游標命中哪張卡片快照
      let hitSnapshot: LeafSnapshot | null = null;
      for (const snap of leafSnapshotsRef.current) {
        const { rect } = snap;
        if (
          clientX >= rect.left &&
          clientX <= rect.right &&
          clientY >= rect.top &&
          clientY <= rect.bottom
        ) {
          hitSnapshot = snap;
          break;
        }
      }

      // 若游標在自身卡片上或移出所有卡片：還原預覽樹
      if (!hitSnapshot || hitSnapshot.id === currentDrag.sourceLeafId) {
        if (currentHoverRef.current !== null) {
          currentHoverRef.current = null;
          setPreviewTree(null);
          setPreviewTabTargetId(null);
        }
        return;
      }

      // 五分區扇區判定：中央區域在 3A 觸發同格頁籤堆疊，否則對調換位；外圍為四向邊界分裂
      const rect = hitSnapshot.rect;
      const relX = (clientX - rect.left) / rect.width;
      const relY = (clientY - rect.top) / rect.height;

      let pos: DropPosition = "right";
      if (relX >= 0.25 && relX <= 0.75 && relY >= 0.25 && relY <= 0.75) {
        pos = "center";
      } else if (relX + relY < 1) {
        pos = relX < relY ? "left" : "top";
      } else {
        pos = relX < relY ? "bottom" : "right";
      }

      // 防震顫：若目標節點與扇區未變，維持當前預覽樹
      if (
        currentHoverRef.current?.targetLeafId === hitSnapshot.id &&
        currentHoverRef.current?.pos === pos
      ) {
        return;
      }

      currentHoverRef.current = { targetLeafId: hitSnapshot.id, pos };
      if (!rootNodeRef.current) return;

      const nextTree = moveAndSplit(
        rootNodeRef.current,
        currentDrag.sourceLeafId,
        hitSnapshot.id,
        pos,
        `preview-slot-${currentDrag.sourceCardId}`,
        currentDrag.sourceCardId,
        enableTabStacking ? "tab" : "swap"
      );
      setPreviewTabTargetId(enableTabStacking && pos === "center" ? hitSnapshot.id : null);
      setPreviewTree(nextTree);
    };

    const cleanupDrag = () => {
      setDraggingInfo(null);
      setPreviewTree(null);
      setPreviewTabTargetId(null);
      currentHoverRef.current = null;
      leafSnapshotsRef.current = [];
    };

    const handlePointerUp = () => {
      const activePreview = previewTreeRef.current;
      const currentDrag = draggingInfoRef.current;
      const lastHover = currentHoverRef.current;

      // 如果有落位預演樹，提交為最終佈局
      if (activePreview && currentDrag) {
        const finalTree = finalizeTree(activePreview);
        setRootNode(finalTree, true);
        if (lastHover?.pos === "center") {
          showToast(enableTabStacking ? "已將卡片疊入同格頁籤" : "已完成卡片對調換位 ⇄");
        }
      }

      cleanupDrag();
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        cleanupDrag();
      }
    };

    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", handlePointerUp);
    window.addEventListener("pointercancel", cleanupDrag);
    window.addEventListener("blur", cleanupDrag);
    window.addEventListener("contextmenu", cleanupDrag);
    window.addEventListener("keydown", handleKeyDown);

    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("pointercancel", cleanupDrag);
      window.removeEventListener("blur", cleanupDrag);
      window.removeEventListener("contextmenu", cleanupDrag);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [draggingInfo, setRootNode, showToast, enableTabStacking]);

  // 當前渲染樹：若在預演中則直接渲染預演樹，達成極致直觀的即時版面形態演進 (Live Morphing)
  const displayTree = previewTree || rootNode;

  // 依據各卡片最小安全閱讀高度計算縱向畫布所需高度 (超出視窗時自動平滑滾動)
  const requiredCanvasHeight = useMemo(() => {
    return calculateTreeMinHeight(displayTree, minHeightsOverride ?? CARD_DEFAULT_MIN_HEIGHTS);
  }, [displayTree, minHeightsOverride]);

  const mountedCardIds = useMemo(() => getAllCardIds(displayTree), [displayTree]);
  const availableCardsToStack = useMemo(
    () => ALL_CARDS.map((c) => c.id).filter((id) => !mountedCardIds.includes(id)),
    [mountedCardIds]
  );

  const handlePopOutTab = useCallback(
    (leafId: string, cardId: CardId) => {
      const cur = rootNodeRef.current;
      if (!cur) return;
      const next = popOutTabFromLeaf(cur, leafId, cardId, "row", "after");
      setRootNode(next, true);
      showToast("已將頁籤拆出為獨立窗格");
    },
    [setRootNode, showToast]
  );

  // 行動端（< 768px）：結構性改為全寬垂直卡片流，並展開所有頁籤卡片，避免桌機左右分割擠壓裁切
  if (isMobile) {
    const mobileCardIds = displayTree ? getAllCardIds(displayTree) : [];
    const heightForCard = (id: CardId): string => {
      switch (id) {
        case "equity":
          return "h-[360px]";
        case "allocation":
          return "h-[300px]";
        case "bots":
        case "positions":
          return "h-[320px]";
        case "pipeline":
          return "h-[310px]";
        default:
          return "h-[380px]";
      }
    };

    return (
      <div className="flex w-full min-w-0 flex-col gap-3">
        {mobileCardIds.length > 0 ? (
          mobileCardIds.map((cid) => (
            <div
              key={cid}
              data-leaf-id={`mobile-${cid}`}
              data-card-id={cid}
              className={cn(
                "flex w-full min-w-0 flex-col overflow-hidden rounded-xl border border-white/[0.08] bg-surface",
                heightForCard(cid)
              )}
            >
              {renderCard(cid)}
            </div>
          ))
        ) : (
          <EmptyWorkspacePrompt />
        )}
      </div>
    );
  }

  return (
    <div
      data-testid="workspace-grid-scroll"
      className={cn(
        "relative flex flex-col w-full min-w-0 overflow-y-auto overflow-x-hidden custom-scrollbar v2-scroll",
        fillContainer ? "h-full flex-1 min-h-0" : "h-[calc(100dvh-88px)] min-h-[540px]",
        draggingInfo ? "select-none" : "select-text"
      )}
    >
      {/* 平鋪樹狀工作區：正常貼合 100% 視窗高度，讓使用者拖拉比例 1:1 跟手；多層極限堆疊或 3C 安全捲動時真正撐開高度供平滑縱向捲動 */}
      <div
        ref={containerRef}
        style={{
          minHeight: requiredCanvasHeight > 0 ? `max(100%, ${requiredCanvasHeight}px)` : "100%",
          height: requiredCanvasHeight > 0 ? `max(100%, ${requiredCanvasHeight}px)` : "100%",
        }}
        className="relative flex flex-col min-w-0 w-full shrink-0"
      >
        {displayTree ? (
          <TreeNodeRenderer
            node={displayTree}
            isResizing={isResizing}
            canRemove={canRemove}
            draggingLeafId={previewTree ? null : draggingInfo?.sourceLeafId}
            seamOverride={seamOverride}
            minColPixel={minColPixel}
            enableTabStacking={enableTabStacking}
            availableCardsToStack={availableCardsToStack}
            previewTargetLeafId={previewTabTargetId}
            onStartDrag={handleStartDrag}
            onRatioChange={handleRatioChange}
            onResetSplit={handleResetSplit}
            onRemoveLeaf={removeLeafNode}
            onSwitchTab={switchLeafTabNode}
            onCloseTab={removeTabFromLeafNode}
            onAddTab={addTabToLeafNode}
            onPopOutTab={handlePopOutTab}
            renderCard={renderCard}
          />
        ) : (
          <EmptyWorkspacePrompt />
        )}
      </div>
    </div>
  );
}
