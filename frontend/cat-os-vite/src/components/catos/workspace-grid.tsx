import { useState, useRef, useEffect, useLayoutEffect, useCallback, useMemo, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  useLayoutStore,
  RECOMMENDED_PRESETS,
  CARD_TITLES,
  type CardId,
} from "@/state/layoutStore";
import {
  countLeaves,
  getAllCardIds,
  moveAndSplit,
  popOutTabFromLeaf,
  calculateTreeMinHeight,
} from "@/lib/layout-tree/tree-ops";
import { TreeNodeRenderer } from "@/lib/layout-tree/tree-node-renderer";
import type { ExtendedSeamStyle } from "@/lib/layout-tree/tree-splitter";
import type { DropPosition } from "@/lib/layout-tree/types";
import { ALL_CARDS, CARD_DEFAULT_MIN_HEIGHTS } from "./card-registry";
import {
  LayoutGrid,
  Plus,
  ArrowRight,
  Layers,
  GripHorizontal,
  ArrowLeftRight,
  PanelLeft,
  PanelRight,
  PanelTop,
  PanelBottom,
} from "lucide-react";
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
  initialX: number;
  initialY: number;
}

interface DropTargetState {
  targetLeafId: string;
  targetCardId: CardId;
  pos: DropPosition;
  /** 落點覆蓋層精準視口矩形（扣除內縮留邊） */
  box: { left: number; top: number; width: number; height: number };
}

interface PendingFlipState {
  rects: Map<string, DOMRect>;
  draggedCardId?: CardId;
}

/** 計算五分區落點並加上 ±3.5% 防抖遲滯帶（源自 FlexLayout + VS Code 邊緣演算法） */
function resolveDropZoneWithHysteresis(
  relX: number,
  relY: number,
  prevSameTargetPos: DropPosition | null
): DropPosition {
  const pad = prevSameTargetPos === "center" ? 0.205 : prevSameTargetPos ? 0.275 : 0.24;
  if (relX >= pad && relX <= 1 - pad && relY >= pad && relY <= 1 - pad) {
    return "center";
  }
  const bl = relY >= relX;
  const br = relY >= 1 - relX;
  if (bl) return br ? "bottom" : "left";
  return br ? "right" : "top";
}

/** 依目標窗格矩形與命中方向算出水銀落點覆蓋層座標 */
function computeOverlayBox(
  rect: DOMRect,
  pos: DropPosition
): { left: number; top: number; width: number; height: number } {
  const inset = 4;
  const x = rect.left + inset;
  const y = rect.top + inset;
  const w = Math.max(24, rect.width - inset * 2);
  const h = Math.max(24, rect.height - inset * 2);

  switch (pos) {
    case "left":
      return { left: x, top: y, width: w * 0.5, height: h };
    case "right":
      return { left: x + w * 0.5, top: y, width: w * 0.5, height: h };
    case "top":
      return { left: x, top: y, width: w, height: h * 0.5 };
    case "bottom":
      return { left: x, top: y + h * 0.5, width: w, height: h * 0.5 };
    case "center":
    default:
      return { left: x, top: y, width: w, height: h };
  }
}

function dropActionMeta(pos: DropPosition, enableTabStacking: boolean) {
  if (pos === "center") {
    return enableTabStacking
      ? { label: "疊入同格頁籤", Icon: Layers }
      : { label: "交換卡片位置", Icon: ArrowLeftRight };
  }
  if (pos === "left") return { label: "置於左側分割", Icon: PanelLeft };
  if (pos === "right") return { label: "置於右側分割", Icon: PanelRight };
  if (pos === "top") return { label: "置於上方分割", Icon: PanelTop };
  return { label: "置於下方分割", Icon: PanelBottom };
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

  // 業界級拖曳系統（凍結分割樹 ＋ 水銀平滑覆蓋層 ＋ 1:1 GPU 跟手浮卡 ＋ 放手 FLIP 動畫）
  const [draggingInfo, setDraggingInfo] = useState<DraggingState | null>(null);
  const [dropTarget, setDropTarget] = useState<DropTargetState | null>(null);

  const ghostRef = useRef<HTMLDivElement>(null);
  const leafSnapshotsRef = useRef<LeafSnapshot[]>([]);
  const currentHoverRef = useRef<DropTargetState | null>(null);
  const pointerPosRef = useRef<{
    x: number;
    y: number;
    lastX: number;
    tilt: number;
    rafId: number | null;
  }>({
    x: 0,
    y: 0,
    lastX: 0,
    tilt: 0,
    rafId: null,
  });
  const pendingFlipRef = useRef<PendingFlipState | null>(null);

  const rootNodeRef = useRef(rootNode);
  rootNodeRef.current = rootNode;

  const draggingInfoRef = useRef(draggingInfo);
  draggingInfoRef.current = draggingInfo;

  /** FLIP Step 1 (First)：在分割樹變更前快照畫面上所有卡片的真實視口幾何位置 */
  const captureCardRects = useCallback((draggedCardId?: CardId) => {
    const rects = new Map<string, DOMRect>();
    document.querySelectorAll<HTMLElement>("[data-leaf-id][data-card-id]").forEach((el) => {
      const cid = el.getAttribute("data-card-id");
      if (cid) rects.set(cid, el.getBoundingClientRect());
    });
    pendingFlipRef.current = { rects, draggedCardId };
  }, []);

  /** FLIP Step 2-4 (Last -> Invert -> Play)：提交新分割樹後，繪製前同步反推並以 GPU 260ms 平滑落位 */
  useLayoutEffect(() => {
    const pending = pendingFlipRef.current;
    if (!pending) return;
    pendingFlipRef.current = null;

    if (
      typeof window === "undefined" ||
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    ) {
      return;
    }

    const animatedEls: HTMLElement[] = [];
    document.querySelectorAll<HTMLElement>("[data-leaf-id][data-card-id]").forEach((el) => {
      const cid = el.getAttribute("data-card-id");
      if (!cid) return;
      const oldRect = pending.rects.get(cid);
      if (!oldRect || oldRect.width < 10 || oldRect.height < 10) return;

      const newRect = el.getBoundingClientRect();
      if (newRect.width < 10 || newRect.height < 10) return;

      const dx = oldRect.left - newRect.left;
      const dy = oldRect.top - newRect.top;
      const sx = Math.max(0.38, Math.min(2.2, oldRect.width / newRect.width));
      const sy = Math.max(0.38, Math.min(2.2, oldRect.height / newRect.height));

      if (
        Math.abs(dx) < 1.5 &&
        Math.abs(dy) < 1.5 &&
        Math.abs(sx - 1) < 0.015 &&
        Math.abs(sy - 1) < 0.015
      ) {
        return;
      }

      el.style.transition = "none";
      el.style.transformOrigin = "top left";
      el.style.transform = `translate3d(${dx.toFixed(1)}px, ${dy.toFixed(1)}px, 0) scale(${sx.toFixed(4)}, ${sy.toFixed(4)})`;
      if (cid === pending.draggedCardId) {
        el.style.zIndex = "30";
      }
      animatedEls.push(el);
    });

    if (animatedEls.length === 0) return;

    // 強制瀏覽器寫入 Invert 起始幀
    void document.body.offsetHeight;

    const cleanupEl = (el: HTMLElement) => {
      el.style.transition = "";
      el.style.transform = "";
      el.style.transformOrigin = "";
      el.style.zIndex = "";
    };

    const raf = requestAnimationFrame(() => {
      for (const el of animatedEls) {
        el.style.transition = "transform 260ms cubic-bezier(0.22, 1, 0.36, 1)";
        el.style.transform = "translate3d(0, 0, 0) scale(1, 1)";
        const onEnd = (ev: TransitionEvent) => {
          if (ev.target !== el || ev.propertyName !== "transform") return;
          el.removeEventListener("transitionend", onEnd);
          cleanupEl(el);
        };
        el.addEventListener("transitionend", onEnd);
      }
    });

    const fallbackTimer = window.setTimeout(() => {
      for (const el of animatedEls) cleanupEl(el);
    }, 340);

    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(fallbackTimer);
    };
  }, [rootNode]);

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

  // 開始拖曳卡片（由 6px 死區門檻通過後或卡片庫抽屜觸發）
  const handleStartDrag = useCallback(
    (sourceLeafId: string, sourceCardId: CardId, coords?: { clientX: number; clientY: number }) => {
      const snapshots: LeafSnapshot[] = [];
      document.querySelectorAll<HTMLElement>("[data-leaf-id][data-card-id]").forEach((el) => {
        const id = el.getAttribute("data-leaf-id");
        const cardId = el.getAttribute("data-card-id") as CardId;
        if (id && cardId) {
          snapshots.push({
            id,
            cardId,
            rect: el.getBoundingClientRect(),
          });
        }
      });

      const initX = coords?.clientX ?? window.innerWidth / 2;
      const initY = coords?.clientY ?? window.innerHeight / 2;
      leafSnapshotsRef.current = snapshots;
      currentHoverRef.current = null;
      pointerPosRef.current = { x: initX, y: initY, lastX: initX, tilt: 0, rafId: null };
      setDropTarget(null);
      setDraggingInfo({ sourceLeafId, sourceCardId, initialX: initX, initialY: initY });
    },
    []
  );

  // 全域監聽從卡片庫抽屜觸發的拖曳放置事件
  useEffect(() => {
    const handleGalleryDrag = (e: Event) => {
      const customEvent = e as CustomEvent<{ cardId: CardId; clientX?: number; clientY?: number }>;
      if (!customEvent.detail?.cardId) return;
      handleStartDrag(`gallery-new-${customEvent.detail.cardId}`, customEvent.detail.cardId, {
        clientX: customEvent.detail.clientX ?? window.innerWidth - 220,
        clientY: customEvent.detail.clientY ?? 180,
      });
    };

    window.addEventListener("catos-start-gallery-drag", handleGalleryDrag);
    return () => window.removeEventListener("catos-start-gallery-drag", handleGalleryDrag);
  }, [handleStartDrag]);

  // 全域監聽 Pointer Events：TRACK 階段直接 GPU 寫入浮動跟手卡，零 React 重繪、零分割樹抖動
  useEffect(() => {
    if (!draggingInfo) return;

    const prevCursor = document.body.style.cursor;
    document.body.style.cursor = "grabbing";

    // 首幀立即定位浮動跟手卡片（含視口邊界夾限）
    const clampGhostCoords = (cx: number, cy: number) => ({
      gx: Math.round(Math.max(8, Math.min(window.innerWidth - 232, cx - 110))),
      gy: Math.round(Math.max(8, Math.min(window.innerHeight - 60, cy - 22))),
    });
    if (ghostRef.current) {
      const { gx, gy } = clampGhostCoords(draggingInfo.initialX, draggingInfo.initialY);
      ghostRef.current.style.transform = `translate3d(${gx}px, ${gy}px, 0) scale(1.02)`;
    }

    const updateGhostPosition = () => {
      pointerPosRef.current.rafId = null;
      const el = ghostRef.current;
      if (!el) return;
      const st = pointerPosRef.current;
      const vx = st.x - st.lastX;
      st.lastX = st.x;
      const targetTilt = Math.max(-2.2, Math.min(2.2, vx * 0.14));
      st.tilt = Math.abs(vx) > 0.25 ? st.tilt * 0.5 + targetTilt * 0.5 : st.tilt * 0.72;
      if (Math.abs(st.tilt) < 0.05) st.tilt = 0;
      const { gx, gy } = clampGhostCoords(st.x, st.y);
      el.style.transform = `translate3d(${gx}px, ${gy}px, 0) rotate(${st.tilt.toFixed(2)}deg) scale(1.02)`;
      // 滑鼠停駐時以阻尼平滑回正傾角，避免卡在斜角
      if (st.tilt !== 0) {
        st.rafId = requestAnimationFrame(updateGhostPosition);
      }
    };

    const handlePointerMove = (e: PointerEvent) => {
      const currentDrag = draggingInfoRef.current;
      if (!currentDrag) return;

      const clientX = e.clientX;
      const clientY = e.clientY;
      pointerPosRef.current.x = clientX;
      pointerPosRef.current.y = clientY;
      if (pointerPosRef.current.rafId === null) {
        pointerPosRef.current.rafId = requestAnimationFrame(updateGhostPosition);
      }

      // 命中檢測（僅讀快取 rect，零 DOM reflow）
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

      if (!hitSnapshot || hitSnapshot.id === currentDrag.sourceLeafId) {
        if (currentHoverRef.current !== null) {
          currentHoverRef.current = null;
          setDropTarget(null);
        }
        return;
      }

      const rect = hitSnapshot.rect;
      const relX = (clientX - rect.left) / Math.max(1, rect.width);
      const relY = (clientY - rect.top) / Math.max(1, rect.height);
      const prevPos =
        currentHoverRef.current?.targetLeafId === hitSnapshot.id ? currentHoverRef.current.pos : null;
      const pos = resolveDropZoneWithHysteresis(relX, relY, prevPos);

      if (
        currentHoverRef.current?.targetLeafId === hitSnapshot.id &&
        currentHoverRef.current?.pos === pos
      ) {
        return;
      }

      const nextTarget: DropTargetState = {
        targetLeafId: hitSnapshot.id,
        targetCardId: hitSnapshot.cardId,
        pos,
        box: computeOverlayBox(rect, pos),
      };
      currentHoverRef.current = nextTarget;
      setDropTarget(nextTarget);
    };

    const cleanupDrag = () => {
      if (pointerPosRef.current.rafId !== null) {
        cancelAnimationFrame(pointerPosRef.current.rafId);
        pointerPosRef.current.rafId = null;
      }
      document.body.style.cursor = prevCursor;
      setDraggingInfo(null);
      setDropTarget(null);
      currentHoverRef.current = null;
      leafSnapshotsRef.current = [];
    };

    const handlePointerUp = () => {
      const currentDrag = draggingInfoRef.current;
      const target = currentHoverRef.current;

      if (target && currentDrag && rootNodeRef.current) {
        // 提交前執行 FLIP First 快照，讓放手瞬間所有卡片平滑滑動縮放到新槽位
        captureCardRects(currentDrag.sourceCardId);
        const nextTree = moveAndSplit(
          rootNodeRef.current,
          currentDrag.sourceLeafId,
          target.targetLeafId,
          target.pos,
          undefined,
          currentDrag.sourceCardId,
          enableTabStacking ? "tab" : "swap"
        );
        setRootNode(nextTree, true);
        if (target.pos === "center") {
          showToast(enableTabStacking ? "已疊入同格頁籤" : "已完成卡片對調換位 ⇄");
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
      if (pointerPosRef.current.rafId !== null) {
        cancelAnimationFrame(pointerPosRef.current.rafId);
        pointerPosRef.current.rafId = null;
      }
      document.body.style.cursor = prevCursor;
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("pointercancel", cleanupDrag);
      window.removeEventListener("blur", cleanupDrag);
      window.removeEventListener("contextmenu", cleanupDrag);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [draggingInfo, setRootNode, showToast, enableTabStacking, captureCardRects]);

  // 拖曳期間底層分割樹完全凍結，徹底根除即時重掛閃爍
  const displayTree = rootNode;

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
      captureCardRects(cardId);
      const next = popOutTabFromLeaf(cur, leafId, cardId, "row", "after");
      setRootNode(next, true);
      showToast("已將頁籤拆出為獨立窗格");
    },
    [setRootNode, showToast, captureCardRects]
  );

  // 行動端（< 768px）：結構性改為全寬垂直卡片流，並展開所有頁籤卡片，避免桌機左右分割擠壓裁切
  if (isMobile) {
    const mobileCardIds = displayTree ? getAllCardIds(displayTree) : [];
    const heightForCard = (id: CardId): string => {
      switch (id) {
        case "activity_deck":
        case "incidents":
        case "fills":
          return "h-[420px]";
        default:
          return "h-auto";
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
            draggingLeafId={draggingInfo?.sourceLeafId ?? null}
            seamOverride={seamOverride}
            minColPixel={minColPixel}
            enableTabStacking={enableTabStacking}
            availableCardsToStack={availableCardsToStack}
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

      {/* Portal 1：全域單一水銀變形落點覆蓋層（拖曳不改 DOM 樹，單一框連續平滑滑動變形） */}
      {draggingInfo &&
        typeof document !== "undefined" &&
        createPortal(
          <>
            <div
              data-testid="v2-drop-overlay"
              data-drop-pos={dropTarget?.pos ?? "none"}
              className="v2-drop-overlay"
              style={{
                transform: dropTarget
                  ? `translate3d(${Math.round(dropTarget.box.left)}px, ${Math.round(dropTarget.box.top)}px, 0)`
                  : `translate3d(${Math.round(draggingInfo.initialX - 60)}px, ${Math.round(draggingInfo.initialY - 20)}px, 0)`,
                width: dropTarget ? `${Math.round(dropTarget.box.width)}px` : "120px",
                height: dropTarget ? `${Math.round(dropTarget.box.height)}px` : "40px",
                opacity: dropTarget ? 1 : 0,
              }}
            />

            {/* Portal 2：1:1 零延遲 GPU 跟手浮動預覽卡（純 transform 直寫，集中呈現目標動作避免與覆蓋層撞字） */}
            <div
              ref={ghostRef}
              data-testid="v2-drag-ghost"
              className="v2-drag-ghost flex w-[224px] items-center justify-between gap-2 px-3.5 py-2.5 select-none"
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <GripHorizontal className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
                <div className="min-w-0">
                  <div className="text-t2 font-semibold text-foreground truncate">
                    {CARD_TITLES[draggingInfo.sourceCardId]?.zh ?? draggingInfo.sourceCardId}
                  </div>
                  <div
                    className="flex items-center gap-1 text-t1 truncate"
                    style={{ color: dropTarget ? "var(--v2-accent)" : "var(--v2-muted)" }}
                  >
                    {dropTarget ? (
                      (() => {
                        const { label, Icon } = dropActionMeta(dropTarget.pos, enableTabStacking);
                        return (
                          <>
                            <Icon className="size-3 shrink-0" />
                            <span className="truncate">{label}</span>
                          </>
                        );
                      })()
                    ) : (
                      <span className="truncate">拖移至其他卡片邊緣或中央</span>
                    )}
                  </div>
                </div>
              </div>
              <span
                className="size-2 rounded-full shrink-0"
                style={{ background: dropTarget ? "var(--v2-accent)" : "rgba(255,255,255,0.28)" }}
              />
            </div>
          </>,
          document.body
        )}
    </div>
  );
}
