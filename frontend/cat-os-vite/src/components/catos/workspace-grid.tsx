import { useState, useRef, useEffect, useLayoutEffect, useCallback, useMemo, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  useLayoutStore,
  RECOMMENDED_PRESETS,
  CARD_TITLES,
  type CardId,
} from "@/state/layoutStore";
import {
  cloneTree,
  countLeaves,
  findNode,
  getAllCardIds,
  moveAndSplit,
  reorderLeafTabs,
  calculateTreeMinHeight,
} from "@/lib/layout-tree/tree-ops";
import {
  TreeNodeRenderer,
  type TabReorderPreview,
  type TabInsertPreview,
} from "@/lib/layout-tree/tree-node-renderer";
import type { ExtendedSeamStyle } from "@/lib/layout-tree/tree-splitter";
import type { DropPosition, LayoutNode } from "@/lib/layout-tree/types";
import { ALL_CARDS, CARD_DEFAULT_MIN_HEIGHTS } from "./card-registry";
import {
  LayoutGrid,
  Plus,
  ArrowRight,
  Layers,
  ArrowLeftRight,
  PanelLeft,
  PanelRight,
  PanelTop,
  PanelBottom,
  Minimize2,
  RotateCcw,
  X,
} from "lucide-react";
import { useIsMobile } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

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

interface TabItemSnapshot {
  cardId: CardId;
  index: number;
  rect: DOMRect;
  midX: number;
}

interface TabBarSnapshot {
  leafId: string;
  barRect: DOMRect;
  trackLeft: number;
  trackWidth: number;
  tabs: TabItemSnapshot[];
}

interface DraggingState {
  sourceLeafId: string;
  sourceCardId: CardId;
  fromTabBar: boolean;
  sourceTabCount: number;
  sourceTabIndex: number;
  sourceTabSpanPx: number;
  sourceTabRect: DOMRect | null;
  initialX: number;
  initialY: number;
}

interface DropTargetState {
  targetLeafId: string;
  targetCardId: CardId;
  pos: DropPosition;
  /** 是否為同格多頁籤拖向自身邊緣的拆出操作 */
  isSelfPopOut?: boolean;
  /** 落點覆蓋層精準視口矩形（扣除內縮留邊） */
  box: { left: number; top: number; width: number; height: number };
}

interface PendingFlipState {
  rects: Map<string, DOMRect>;
  draggedCardId?: CardId;
}

interface UndoCloseSnapshot {
  prevTree: LayoutNode;
  cardId: CardId;
  label: string;
}

/** 各分割線雙擊還原的預設黃金比例（涵蓋 v2 總覽樹、四象限、展開列與舊版相容樹） */
const DEFAULT_SPLIT_RATIOS: Record<string, number> = {
  "v2-split-root": 0.46,
  "v2-split-top": 0.62,
  "v2-split-bottom": 0.58,
  "v2-split-quad-root": 0.5,
  "v2-split-quad-left": 0.5,
  "v2-split-quad-right": 0.5,
  "v2-scroll-outer": 0.72,
  "v2-scroll-bottom": 0.5,
  "v2-scroll-extra-row": 0.36,
  "v2-scroll-extra-right": 0.52,
  "split-root": 0.46,
  "split-top-tier": 0.62,
  "split-bottom-tier": 0.58,
  "split-bottom-left": 0.52,
};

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

function estimateTabSpanPx(cardId: CardId): number {
  const label = CARD_TITLES[cardId]?.zh ?? cardId;
  let textW = 0;
  for (const ch of label) {
    textW += ch.charCodeAt(0) > 127 ? 11.5 : 6.8;
  }
  return Math.round(Math.min(140, textW) + 20 + 22 + 4);
}

function dropActionMeta(
  pos: DropPosition,
  enableTabStacking: boolean,
  isSelfPopOut = false
) {
  if (isSelfPopOut) {
    if (pos === "left") return { label: "拆出至左側獨立窗格", Icon: PanelLeft };
    if (pos === "right") return { label: "拆出至右側獨立窗格", Icon: PanelRight };
    if (pos === "top") return { label: "拆出至上方獨立窗格", Icon: PanelTop };
    return { label: "拆出至下方獨立窗格", Icon: PanelBottom };
  }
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
  const applyLayoutPreset = useLayoutStore((s) => s.applyLayoutPreset);
  const addNewCard = useLayoutStore((s) => s.addNewCard);

  return (
    <div className="h-full w-full flex flex-col items-center justify-center p-6 select-none bg-surface/30 backdrop-blur-sm animate-in fade-in zoom-in-95 duration-200">
      <div className="max-w-[820px] w-full flex flex-col items-center text-center gap-5">
        {/* 微型狀態徽章 */}
        <div
          className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-t2 font-medium"
          style={{
            border: "1px solid var(--v2-accent-ring, rgba(211,178,115,0.3))",
            background: "var(--v2-accent-soft, rgba(211,178,115,0.1))",
            color: "var(--v2-accent, var(--primary))",
          }}
        >
          <span className="size-1.5 rounded-full animate-pulse" style={{ background: "var(--v2-accent, var(--primary))" }} />
          工作區目前已清空 · 自由自訂模式
        </div>

        {/* 標題與說明 */}
        <div className="flex flex-col gap-1.5">
          <h2 className="text-t5 font-semibold text-foreground tracking-tight flex items-center justify-center gap-2">
            <LayoutGrid className="size-5 text-primary" />
            自訂您的 CatOS 量化戰情面板
          </h2>
          <p className="text-t2 text-muted-foreground leading-relaxed max-w-lg">
            您已關閉所有卡片。可直接點選下方推薦的量化戰情排版立即就位，或透過快捷按鈕單點加入所需卡片：
          </p>
        </div>

        {/* 推薦預設排版卡片網格 (4 個主要預設佈局) */}
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-2.5 w-full mt-1">
          {RECOMMENDED_PRESETS.filter((p) =>
            p.id === "tsplit" || p.id === "full9" || p.id === "quad" || p.id === "focus_positions"
          ).map((preset) => (
            <button
              key={preset.id}
              type="button"
              onClick={() => applyLayoutPreset(preset.id)}
              className="flex flex-col items-start p-3.5 rounded-xl border border-border/80 bg-surface/90 hover:border-primary/60 hover:bg-secondary/50 text-left transition-all group cursor-pointer"
            >
              <div className="flex items-center justify-between w-full mb-1.5">
                <span className="text-t4 font-semibold text-foreground group-hover:text-primary transition-colors">
                  {preset.shortName}
                </span>
                <span className="text-t1 px-1.5 py-0.5 rounded bg-primary/15 text-primary border border-primary/30 font-semibold">
                  <span className="v2-num">{preset.cardCount}</span> 卡
                </span>
              </div>
              <p className="text-t2 text-muted-foreground leading-tight line-clamp-2">
                {preset.desc}
              </p>
              <span className="mt-3 text-t2 text-primary font-semibold flex items-center gap-1 group-hover:translate-x-0.5 transition-transform">
                套用排版 <ArrowRight className="size-3" />
              </span>
            </button>
          ))}
        </div>

        {/* 快捷單卡加入區 */}
        <div className="flex flex-col items-center gap-2 mt-2 w-full pt-4 border-t border-border/60">
          <span className="text-t2 text-muted-foreground flex items-center gap-1.5">
            <Layers className="size-3.5 text-primary/70" />
            或由零開始自由單點組裝卡片：
          </span>
          <div className="flex flex-wrap items-center justify-center gap-1.5 max-w-2xl">
            {ALL_CARDS.map((card) => (
              <button
                key={card.id}
                type="button"
                onClick={() => addNewCard(card.id)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[9px] text-t2 font-medium border border-border/70 bg-secondary/60 hover:bg-primary/15 hover:border-primary/50 hover:text-primary text-foreground transition-all cursor-pointer"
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
  const rootNode = useLayoutStore((s) => s.rootNode);
  const setRootNode = useLayoutStore((s) => s.setRootNode);
  const updateSplitRatio = useLayoutStore((s) => s.updateSplitRatio);
  const removeLeafNode = useLayoutStore((s) => s.removeLeafNode);
  const addTabToLeafNode = useLayoutStore((s) => s.addTabToLeafNode);
  const switchLeafTabNode = useLayoutStore((s) => s.switchLeafTabNode);
  const removeTabFromLeafNode = useLayoutStore((s) => s.removeTabFromLeafNode);
  const maximizedLeafId = useLayoutStore((s) => s.maximizedLeafId);
  const toggleMaximizeLeaf = useLayoutStore((s) => s.toggleMaximizeLeaf);
  const restoreMaximizedLeaf = useLayoutStore((s) => s.restoreMaximizedLeaf);
  const showToast = useLayoutStore((s) => s.showToast);

  const containerRef = useRef<HTMLDivElement>(null);
  const [isResizing, setIsResizing] = useState(false);
  const [undoClose, setUndoClose] = useState<UndoCloseSnapshot | null>(null);
  const undoTimerRef = useRef<number | null>(null);
  const isMobile = useIsMobile();

  // 業界級拖曳系統（上層頁籤列排序互換 ＋ 跨格頁籤列指定位置插入 ＋ 透明灰水銀覆蓋層 ＋ 1:1 GPU 跟手浮卡 ＋ FLIP 落位）
  const [draggingInfo, setDraggingInfo] = useState<DraggingState | null>(null);
  const [dropTarget, setDropTarget] = useState<DropTargetState | null>(null);
  const [tabReorderPreview, setTabReorderPreview] = useState<TabReorderPreview | null>(null);
  const [tabInsertPreview, setTabInsertPreview] = useState<TabInsertPreview | null>(null);

  const ghostRef = useRef<HTMLDivElement>(null);
  const draggedTabElRef = useRef<HTMLElement | null>(null);
  const leafSnapshotsRef = useRef<LeafSnapshot[]>([]);
  const tabBarSnapshotsRef = useRef<TabBarSnapshot[]>([]);
  const currentHoverRef = useRef<DropTargetState | null>(null);
  const tabReorderRef = useRef<TabReorderPreview | null>(null);
  const tabInsertRef = useRef<TabInsertPreview | null>(null);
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
  }, [rootNode, maximizedLeafId]);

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

  const handleResetSplit = useCallback(
    (splitId: string) => {
      captureCardRects();
      updateSplitRatio(splitId, DEFAULT_SPLIT_RATIOS[splitId] ?? 0.5, true);
    },
    [captureCardRects, updateSplitRatio]
  );

  // 滿版專注（雙擊標題列／頁籤放大與 Esc 還原，附 260ms GPU FLIP 過渡）
  const maximizedLeaf = useMemo(() => {
    if (!maximizedLeafId || !rootNode) return null;
    const found = findNode(rootNode, maximizedLeafId);
    return found && found.type === "leaf" ? found : null;
  }, [maximizedLeafId, rootNode]);

  useEffect(() => {
    if (maximizedLeafId && !maximizedLeaf) {
      restoreMaximizedLeaf();
    }
  }, [maximizedLeafId, maximizedLeaf, restoreMaximizedLeaf]);

  const handleToggleMaximize = useCallback(
    (leafId: string) => {
      const cur = rootNodeRef.current;
      const found = cur ? findNode(cur, leafId) : null;
      const focusCardId =
        found && found.type === "leaf" ? ((found.activeTab ?? found.cardId) as CardId) : undefined;
      captureCardRects(focusCardId);
      toggleMaximizeLeaf(leafId);
    },
    [captureCardRects, toggleMaximizeLeaf]
  );

  const handleRestoreMaximize = useCallback(() => {
    if (!maximizedLeaf) return;
    captureCardRects((maximizedLeaf.activeTab ?? maximizedLeaf.cardId) as CardId);
    restoreMaximizedLeaf();
  }, [maximizedLeaf, captureCardRects, restoreMaximizedLeaf]);

  // 誤關頁籤／卡片 6 秒一鍵復原機制（含 Ctrl+Z）
  const clearUndoClose = useCallback(() => {
    if (undoTimerRef.current !== null) {
      window.clearTimeout(undoTimerRef.current);
      undoTimerRef.current = null;
    }
    setUndoClose(null);
  }, []);

  const scheduleUndoClose = useCallback(
    (prevTree: LayoutNode, cardId: CardId) => {
      if (undoTimerRef.current !== null) {
        window.clearTimeout(undoTimerRef.current);
      }
      const label = CARD_TITLES[cardId]?.zh ?? cardId;
      setUndoClose({ prevTree, cardId, label });
      undoTimerRef.current = window.setTimeout(() => {
        undoTimerRef.current = null;
        setUndoClose(null);
      }, 6000);
    },
    []
  );

  const handleCloseTabWithUndo = useCallback(
    (leafId: string, cardId: CardId) => {
      const cur = rootNodeRef.current;
      if (cur) {
        scheduleUndoClose(cloneTree(cur), cardId);
      }
      captureCardRects();
      removeTabFromLeafNode(leafId, cardId);
    },
    [scheduleUndoClose, captureCardRects, removeTabFromLeafNode]
  );

  const handleRemoveLeafWithUndo = useCallback(
    (leafId: string) => {
      const cur = rootNodeRef.current;
      if (cur) {
        const found = findNode(cur, leafId);
        if (found && found.type === "leaf") {
          scheduleUndoClose(cloneTree(cur), (found.activeTab ?? found.cardId) as CardId);
        }
      }
      captureCardRects();
      removeLeafNode(leafId);
    },
    [scheduleUndoClose, captureCardRects, removeLeafNode]
  );

  const handleUndoClose = useCallback(() => {
    if (!undoClose) return;
    captureCardRects(undoClose.cardId);
    setRootNode(undoClose.prevTree, true);
    clearUndoClose();
  }, [undoClose, captureCardRects, setRootNode, clearUndoClose]);

  useEffect(() => {
    return () => {
      if (undoTimerRef.current !== null) {
        window.clearTimeout(undoTimerRef.current);
      }
    };
  }, []);

  // 全域快捷鍵：Esc 退出滿版專注（不搶對話框 Esc）；Ctrl+Z / Cmd+Z 復原剛關閉的頁籤或卡片
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (draggingInfoRef.current) return;

      if (e.key === "Escape" && maximizedLeaf) {
        if (document.querySelector('[role="dialog"]')) return;
        e.preventDefault();
        handleRestoreMaximize();
        return;
      }

      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z" && undoClose) {
        const target = e.target as HTMLElement | null;
        if (
          target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.tagName === "SELECT" ||
            target.isContentEditable)
        ) {
          return;
        }
        e.preventDefault();
        handleUndoClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [maximizedLeaf, handleRestoreMaximize, undoClose, handleUndoClose]);

  // 開始拖曳卡片或頁籤（由 6px 死區門檻通過後或卡片庫抽屜觸發）
  const handleStartDrag = useCallback(
    (
      sourceLeafId: string,
      sourceCardId: CardId,
      coords?: { clientX: number; clientY: number; fromTabBar?: boolean }
    ) => {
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

      const barSnapshots: TabBarSnapshot[] = [];
      document.querySelectorAll<HTMLElement>("[data-tabbar-leaf]").forEach((barEl) => {
        const leafId = barEl.getAttribute("data-tabbar-leaf");
        if (!leafId) return;
        const barRect = barEl.getBoundingClientRect();
        const trackEl = barEl.querySelector<HTMLElement>(`[data-tab-track="${leafId}"]`);
        const trackRect = trackEl ? trackEl.getBoundingClientRect() : barRect;
        const tabs: TabItemSnapshot[] = [];
        barEl.querySelectorAll<HTMLElement>("[data-tab-card-id]").forEach((tEl, index) => {
          const cid = tEl.getAttribute("data-tab-card-id") as CardId | null;
          if (!cid) return;
          const tRect = tEl.getBoundingClientRect();
          tabs.push({
            cardId: cid,
            index,
            rect: tRect,
            midX: tRect.left + tRect.width / 2,
          });
        });
        if (tabs.length > 0) {
          barSnapshots.push({
            leafId,
            barRect,
            trackLeft: trackRect.left,
            trackWidth: trackRect.width,
            tabs,
          });
        }
      });

      const initX = coords?.clientX ?? window.innerWidth / 2;
      const initY = coords?.clientY ?? window.innerHeight / 2;
      const fromTabBar = Boolean(coords?.fromTabBar);

      const srcBar = barSnapshots.find((b) => b.leafId === sourceLeafId) ?? null;
      const srcTab = srcBar?.tabs.find((t) => t.cardId === sourceCardId) ?? null;
      const sourceTabCount = srcBar?.tabs.length ?? 1;
      const sourceTabIndex = srcTab?.index ?? -1;
      const sourceTabSpanPx = srcTab ? Math.round(srcTab.rect.width + 4) : 0;
      const sourceTabRect = srcTab?.rect ?? null;

      draggedTabElRef.current =
        fromTabBar && srcTab
          ? document.querySelector<HTMLElement>(
              `[data-leaf-id="${sourceLeafId}"] [data-testid="leaf-tab-${sourceCardId}"]`
            )
          : null;

      leafSnapshotsRef.current = snapshots;
      tabBarSnapshotsRef.current = barSnapshots;
      currentHoverRef.current = null;
      tabInsertRef.current = null;
      pointerPosRef.current = { x: initX, y: initY, lastX: initX, tilt: 0, rafId: null };
      setDropTarget(null);
      setTabInsertPreview(null);

      // 若從上層頁籤列起手且仍在頁籤列判定區內，立即進入同列即時滑位排序模式（不閃現大浮卡）
      const startInReorderZone =
        fromTabBar &&
        srcBar !== null &&
        sourceTabIndex >= 0 &&
        sourceTabCount > 1 &&
        initY >= srcBar.barRect.top - 26 &&
        initY <= srcBar.barRect.bottom + 26;

      if (startInReorderZone) {
        const initReorder: TabReorderPreview = {
          leafId: sourceLeafId,
          draggedCardId: sourceCardId,
          fromIndex: sourceTabIndex,
          toIndex: sourceTabIndex,
          draggedSpanPx: sourceTabSpanPx,
        };
        tabReorderRef.current = initReorder;
        setTabReorderPreview(initReorder);
      } else {
        tabReorderRef.current = null;
        setTabReorderPreview(null);
      }

      setDraggingInfo({
        sourceLeafId,
        sourceCardId,
        fromTabBar,
        sourceTabCount,
        sourceTabIndex,
        sourceTabSpanPx,
        sourceTabRect,
        initialX: initX,
        initialY: initY,
      });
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

  // 跨格頁籤吸進目標頁籤列時，繪製前同步將預覽頁籤定位到當前游標 X 座標，避免首幀閃在左端 0px
  useLayoutEffect(() => {
    if (!tabInsertPreview) return;
    const hitBar = tabBarSnapshotsRef.current.find(
      (b) => b.leafId === tabInsertPreview.targetLeafId
    );
    const ghostTab = document.querySelector<HTMLElement>(
      `[data-tab-inserting-ghost="${tabInsertPreview.targetLeafId}"]`
    );
    if (!hitBar || !ghostTab) return;
    const w = ghostTab.getBoundingClientRect().width || tabInsertPreview.estimatedSpanPx - 4;
    const rawLeft = pointerPosRef.current.x - hitBar.trackLeft - w / 2;
    const clampedLeft = Math.max(0, Math.min(Math.max(0, hitBar.trackWidth + 4), rawLeft));
    ghostTab.style.transform = `translate3d(${Math.round(clampedLeft)}px, 0, 0)`;
  }, [tabInsertPreview?.targetLeafId, tabInsertPreview?.cardId]);

  // 全域監聽 Pointer Events：TRACK 階段直接 GPU 寫入浮動跟手卡，零 React 重繪、零分割樹抖動
  useEffect(() => {
    if (!draggingInfo) return;

    const prevCursor = document.body.style.cursor;
    document.body.style.cursor = "grabbing";

    // 首幀立即定位浮動跟手卡片（H1：游標小手精準對齊左側白點圓心 16px，右方兩行文字零遮擋）
    const GHOST_DOT_ANCHOR_X = 16;
    const clampGhostCoords = (cx: number, cy: number) => {
      const gw = ghostRef.current?.offsetWidth || 144;
      const gh = ghostRef.current?.offsetHeight || 48;
      return {
        gx: Math.round(Math.max(8, Math.min(window.innerWidth - gw - 8, cx - GHOST_DOT_ANCHOR_X))),
        gy: Math.round(Math.max(8, Math.min(window.innerHeight - gh - 8, cy - gh / 2))),
      };
    };
    if (ghostRef.current) {
      const { gx, gy } = clampGhostCoords(draggingInfo.initialX, draggingInfo.initialY);
      ghostRef.current.style.transform = `translate3d(${gx}px, ${gy}px, 0)`;
    }

    const srcBarSnapshot = draggingInfo.fromTabBar
      ? tabBarSnapshotsRef.current.find((b) => b.leafId === draggingInfo.sourceLeafId) ?? null
      : null;

    const resetDraggedTabTransform = () => {
      if (draggedTabElRef.current) {
        draggedTabElRef.current.style.transform = "";
      }
    };

    const updateVisualPosition = () => {
      pointerPosRef.current.rafId = null;
      const st = pointerPosRef.current;

      // 模式 A1：上層頁籤列同列即時排序 → 1:1 橫向滑動頁籤本體（夾限在頁籤軌道內）
      if (tabReorderRef.current && srcBarSnapshot && draggingInfo.sourceTabRect) {
        const tabEl = draggedTabElRef.current;
        if (tabEl) {
          const rawDx = st.x - draggingInfo.initialX;
          const minDx = srcBarSnapshot.trackLeft - draggingInfo.sourceTabRect.left - 2;
          const maxDx =
            srcBarSnapshot.trackLeft +
            srcBarSnapshot.trackWidth -
            draggingInfo.sourceTabRect.right +
            2;
          const clampedDx = Math.max(minDx, Math.min(maxDx, rawDx));
          tabEl.style.transform = `translate3d(${Math.round(clampedDx)}px, 0, 0)`;
        }
        if (ghostRef.current) {
          const { gx, gy } = clampGhostCoords(st.x, st.y);
          ghostRef.current.style.transform = `translate3d(${gx}px, ${gy}px, 0)`;
        }
        st.lastX = st.x;
        st.tilt = 0;
        return;
      }

      // 模式 A2：跨格拖入目標上層頁籤列 → 直接化成真實透明灰頁籤 1:1 橫向跟手滑動（無白線、無大浮卡）
      if (tabInsertRef.current) {
        const hitBar = tabBarSnapshotsRef.current.find(
          (b) => b.leafId === tabInsertRef.current?.targetLeafId
        );
        const insertingEl = document.querySelector<HTMLElement>(
          `[data-tab-inserting-ghost="${tabInsertRef.current.targetLeafId}"]`
        );
        if (hitBar && insertingEl) {
          const w =
            insertingEl.getBoundingClientRect().width ||
            tabInsertRef.current.estimatedSpanPx - 4;
          const rawLeft = st.x - hitBar.trackLeft - w / 2;
          const clampedLeft = Math.max(0, Math.min(Math.max(0, hitBar.trackWidth + 4), rawLeft));
          insertingEl.style.transform = `translate3d(${Math.round(clampedLeft)}px, 0, 0)`;
        }
        if (ghostRef.current) {
          const { gx, gy } = clampGhostCoords(st.x, st.y);
          ghostRef.current.style.transform = `translate3d(${gx}px, ${gy}px, 0)`;
        }
        st.lastX = st.x;
        st.tilt = 0;
        return;
      }

      // 模式 B：跨窗格／拆窗跟手大浮卡（純 GPU transform ＋ 停駐回正傾角）
      const el = ghostRef.current;
      if (!el) return;
      const vx = st.x - st.lastX;
      st.lastX = st.x;
      const targetTilt = Math.max(-2.2, Math.min(2.2, vx * 0.14));
      st.tilt = Math.abs(vx) > 0.25 ? st.tilt * 0.5 + targetTilt * 0.5 : st.tilt * 0.72;
      if (Math.abs(st.tilt) < 0.05) st.tilt = 0;
      const { gx, gy } = clampGhostCoords(st.x, st.y);
      el.style.transform = `translate3d(${gx}px, ${gy}px, 0) rotate(${st.tilt.toFixed(2)}deg)`;
      if (st.tilt !== 0) {
        st.rafId = requestAnimationFrame(updateVisualPosition);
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
        pointerPosRef.current.rafId = requestAnimationFrame(updateVisualPosition);
      }

      // 優先判定 1：來源同格「上層頁籤列互換區」（Chrome 級即時滑位，不跳大灰框）
      if (
        currentDrag.fromTabBar &&
        srcBarSnapshot &&
        currentDrag.sourceTabIndex >= 0 &&
        currentDrag.sourceTabCount > 1 &&
        currentDrag.sourceTabRect
      ) {
        const { barRect } = srcBarSnapshot;
        const inSourceTabZone =
          clientY >= barRect.top - 26 &&
          clientY <= barRect.bottom + 26 &&
          clientX >= barRect.left - 24 &&
          clientX <= barRect.right + 24;

        if (inSourceTabZone) {
          if (currentHoverRef.current !== null) {
            currentHoverRef.current = null;
            setDropTarget(null);
          }
          if (tabInsertRef.current !== null) {
            tabInsertRef.current = null;
            setTabInsertPreview(null);
          }

          const dx = clientX - currentDrag.initialX;
          const dragCenterX =
            currentDrag.sourceTabRect.left + dx + currentDrag.sourceTabRect.width / 2;
          const fromIdx = currentDrag.sourceTabIndex;
          let toIdx = fromIdx;
          if (dx < 0) {
            for (let i = fromIdx - 1; i >= 0; i--) {
              if (dragCenterX < srcBarSnapshot.tabs[i].midX) toIdx = i;
            }
          } else if (dx > 0) {
            for (let i = fromIdx + 1; i < srcBarSnapshot.tabs.length; i++) {
              if (dragCenterX > srcBarSnapshot.tabs[i].midX) toIdx = i;
            }
          }

          if (
            !tabReorderRef.current ||
            tabReorderRef.current.toIndex !== toIdx
          ) {
            const nextReorder: TabReorderPreview = {
              leafId: currentDrag.sourceLeafId,
              draggedCardId: currentDrag.sourceCardId,
              fromIndex: fromIdx,
              toIndex: toIdx,
              draggedSpanPx: currentDrag.sourceTabSpanPx,
            };
            tabReorderRef.current = nextReorder;
            setTabReorderPreview(nextReorder);
          }
          return;
        }

        // 已拉離上層頁籤列 → 立刻清掉頁籤 inline transform 並無縫轉為跨窗格／自拆模式
        if (tabReorderRef.current !== null) {
          resetDraggedTabTransform();
          tabReorderRef.current = null;
          setTabReorderPreview(null);
        }
      }

      // 優先判定 2：跨窗格「目標上層頁籤列即時吸納區」（Chrome 級直接化成頁籤吸進軌道並推開鄰居，零白線）
      if (enableTabStacking) {
        let hitBar: TabBarSnapshot | null = null;
        for (const bar of tabBarSnapshotsRef.current) {
          if (bar.leafId === currentDrag.sourceLeafId) continue;
          if (
            clientX >= bar.barRect.left &&
            clientX <= bar.barRect.right &&
            clientY >= bar.barRect.top - 10 &&
            clientY <= bar.barRect.bottom + 14
          ) {
            hitBar = bar;
            break;
          }
        }

        if (hitBar) {
          if (currentHoverRef.current !== null) {
            currentHoverRef.current = null;
            setDropTarget(null);
          }

          let insertIndex = hitBar.tabs.length;
          for (let i = 0; i < hitBar.tabs.length; i++) {
            if (clientX < hitBar.tabs[i].midX) {
              insertIndex = i;
              break;
            }
          }

          const estimatedSpanPx =
            currentDrag.sourceTabSpanPx > 32
              ? currentDrag.sourceTabSpanPx
              : estimateTabSpanPx(currentDrag.sourceCardId);

          if (
            tabInsertRef.current?.targetLeafId !== hitBar.leafId ||
            tabInsertRef.current?.insertIndex !== insertIndex
          ) {
            const nextInsert: TabInsertPreview = {
              targetLeafId: hitBar.leafId,
              cardId: currentDrag.sourceCardId,
              insertIndex,
              estimatedSpanPx,
            };
            tabInsertRef.current = nextInsert;
            setTabInsertPreview(nextInsert);
          }
          return;
        }

        if (tabInsertRef.current !== null) {
          tabInsertRef.current = null;
          setTabInsertPreview(null);
        }
      }

      // 優先判定 3：窗格本體五區分割／疊入（含同格多頁籤往下拉至自身四邊緣自拆）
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

      if (!hitSnapshot) {
        if (currentHoverRef.current !== null) {
          currentHoverRef.current = null;
          setDropTarget(null);
        }
        return;
      }

      const isSelfLeaf = hitSnapshot.id === currentDrag.sourceLeafId;
      if (isSelfLeaf && !(currentDrag.fromTabBar && currentDrag.sourceTabCount > 1)) {
        if (currentHoverRef.current !== null) {
          currentHoverRef.current = null;
          setDropTarget(null);
        }
        return;
      }

      const rect = hitSnapshot.rect;
      // 若目標／來源有上層頁籤列，計算本體區相對座標避開頁籤列高度讓四邊更均衡
      const hitBarForBody = tabBarSnapshotsRef.current.find((b) => b.leafId === hitSnapshot.id);
      const bodyTop = hitBarForBody ? hitBarForBody.barRect.bottom : rect.top;
      const bodyHeight = Math.max(1, rect.bottom - bodyTop);
      const relX = (clientX - rect.left) / Math.max(1, rect.width);
      const relY = Math.max(0, Math.min(1, (clientY - bodyTop) / bodyHeight));
      const prevPos =
        currentHoverRef.current?.targetLeafId === hitSnapshot.id ? currentHoverRef.current.pos : null;
      const pos = resolveDropZoneWithHysteresis(relX, relY, prevPos);

      // 自己這一格只允許四邊緣拆出；落回自身中央表示維持原狀取消
      if (isSelfLeaf && pos === "center") {
        if (currentHoverRef.current !== null) {
          currentHoverRef.current = null;
          setDropTarget(null);
        }
        return;
      }

      if (
        currentHoverRef.current?.targetLeafId === hitSnapshot.id &&
        currentHoverRef.current?.pos === pos &&
        Boolean(currentHoverRef.current?.isSelfPopOut) === isSelfLeaf
      ) {
        return;
      }

      const nextTarget: DropTargetState = {
        targetLeafId: hitSnapshot.id,
        targetCardId: hitSnapshot.cardId,
        pos,
        isSelfPopOut: isSelfLeaf,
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
      resetDraggedTabTransform();
      draggedTabElRef.current = null;
      document.body.style.cursor = prevCursor;
      setDraggingInfo(null);
      setDropTarget(null);
      setTabReorderPreview(null);
      setTabInsertPreview(null);
      currentHoverRef.current = null;
      tabReorderRef.current = null;
      tabInsertRef.current = null;
      leafSnapshotsRef.current = [];
      tabBarSnapshotsRef.current = [];
    };

    const handlePointerUp = () => {
      const currentDrag = draggingInfoRef.current;
      const reorder = tabReorderRef.current;
      const insert = tabInsertRef.current;
      const target = currentHoverRef.current;

      if (reorder && currentDrag && rootNodeRef.current) {
        resetDraggedTabTransform();
        if (reorder.toIndex !== reorder.fromIndex) {
          const nextTree = reorderLeafTabs(
            rootNodeRef.current,
            reorder.leafId,
            reorder.draggedCardId,
            reorder.toIndex
          );
          setRootNode(nextTree, true);
          showToast("已交換頁籤順序");
        }
      } else if (insert && currentDrag && rootNodeRef.current) {
        captureCardRects(currentDrag.sourceCardId);
        const nextTree = moveAndSplit(
          rootNodeRef.current,
          currentDrag.sourceLeafId,
          insert.targetLeafId,
          "center",
          undefined,
          currentDrag.sourceCardId,
          "tab",
          insert.insertIndex
        );
        setRootNode(nextTree, true);
        showToast("已插入指定頁籤位置");
      } else if (target && currentDrag && rootNodeRef.current) {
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
        if (target.isSelfPopOut) {
          showToast("已拆出為獨立窗格");
        } else if (target.pos === "center") {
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
      resetDraggedTabTransform();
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
      {/* 平鋪樹狀工作區（滿版專注時只渲染目標單格並貼滿 100% 視窗） */}
      <div
        ref={containerRef}
        data-focus-maximized={maximizedLeaf ? "true" : undefined}
        style={{
          minHeight:
            !maximizedLeaf && requiredCanvasHeight > 0
              ? `max(100%, ${requiredCanvasHeight}px)`
              : "100%",
          height:
            !maximizedLeaf && requiredCanvasHeight > 0
              ? `max(100%, ${requiredCanvasHeight}px)`
              : "100%",
        }}
        className={cn(
          "relative flex flex-col min-w-0 w-full shrink-0",
          draggingInfo && "pointer-events-none"
        )}
      >
        {maximizedLeaf ? (
          <TreeNodeRenderer
            node={maximizedLeaf}
            isResizing={false}
            canRemove={false}
            draggingLeafId={draggingInfo?.sourceLeafId ?? null}
            tabReorderPreview={tabReorderPreview}
            tabInsertPreview={tabInsertPreview}
            seamOverride={seamOverride}
            minColPixel={minColPixel}
            enableTabStacking={enableTabStacking}
            availableCardsToStack={availableCardsToStack}
            onStartDrag={handleStartDrag}
            onRatioChange={handleRatioChange}
            onResetSplit={handleResetSplit}
            onRemoveLeaf={handleRemoveLeafWithUndo}
            onSwitchTab={switchLeafTabNode}
            onCloseTab={handleCloseTabWithUndo}
            onAddTab={addTabToLeafNode}
            onToggleMaximize={handleToggleMaximize}
            renderCard={renderCard}
          />
        ) : displayTree ? (
          <TreeNodeRenderer
            node={displayTree}
            isResizing={isResizing}
            canRemove={canRemove}
            draggingLeafId={draggingInfo?.sourceLeafId ?? null}
            tabReorderPreview={tabReorderPreview}
            tabInsertPreview={tabInsertPreview}
            seamOverride={seamOverride}
            minColPixel={minColPixel}
            enableTabStacking={enableTabStacking}
            availableCardsToStack={availableCardsToStack}
            onStartDrag={handleStartDrag}
            onRatioChange={handleRatioChange}
            onResetSplit={handleResetSplit}
            onRemoveLeaf={handleRemoveLeafWithUndo}
            onSwitchTab={switchLeafTabNode}
            onCloseTab={handleCloseTabWithUndo}
            onAddTab={addTabToLeafNode}
            onToggleMaximize={handleToggleMaximize}
            renderCard={renderCard}
          />
        ) : (
          <EmptyWorkspacePrompt />
        )}

        {/* 滿版專注頂部居中極簡透明灰還原膠囊（絕不遮擋卡片右上分段控制鈕） */}
        {maximizedLeaf && (
          <V2Tooltip label="還原分割檢視" desc="也可雙擊標題列還原" shortcut="Esc" side="bottom">
            <button
              type="button"
              data-testid="v2-focus-restore-pill"
              onClick={handleRestoreMaximize}
              className="pointer-events-auto absolute top-2 left-1/2 -translate-x-1/2 z-40 inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-t1 font-medium text-foreground/90 transition-colors hover:text-foreground cursor-pointer"
              style={{
                background: "rgba(20, 22, 28, 0.84)",
                WebkitBackdropFilter: "blur(16px)",
                backdropFilter: "blur(16px)",
                border: "1px solid rgba(255, 255, 255, 0.18)",
                boxShadow: "inset 0 1px 0 rgba(255, 255, 255, 0.14), 0 8px 24px rgba(0, 0, 0, 0.55)",
              }}
            >
              <Minimize2 className="size-3 opacity-80" />
              <span>滿版專注 · 雙擊或 Esc 還原</span>
            </button>
          </V2Tooltip>
        )}
      </div>

      {/* 誤關頁籤／卡片 6 秒一鍵復原浮動提示（高透透明灰玻璃＋Ctrl+Z） */}
      {undoClose &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            data-testid="v2-undo-close-toast"
            role="status"
            className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 flex items-center gap-2.5 rounded-full px-3.5 py-2 text-t2 text-foreground select-none"
            style={{
              background: "rgba(18, 20, 26, 0.88)",
              WebkitBackdropFilter: "blur(20px)",
              backdropFilter: "blur(20px)",
              border: "1px solid rgba(255, 255, 255, 0.18)",
              boxShadow: "inset 0 1px 0 rgba(255, 255, 255, 0.14), 0 16px 40px rgba(0, 0, 0, 0.65)",
            }}
          >
            <span className="text-foreground/85">已關閉「{undoClose.label}」</span>
            <button
              type="button"
              data-testid="v2-undo-close-btn"
              onClick={handleUndoClose}
              className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-t1 font-semibold text-foreground transition-colors hover:bg-white/20 cursor-pointer"
              style={{
                background: "rgba(255, 255, 255, 0.12)",
                border: "1px solid rgba(255, 255, 255, 0.22)",
              }}
            >
              <RotateCcw className="size-3" />
              <span>復原</span>
              <span className="opacity-60 font-mono">Ctrl+Z</span>
            </button>
            <button
              type="button"
              aria-label="關閉提示"
              onClick={clearUndoClose}
              className="grid size-5 place-items-center rounded-full text-muted-foreground hover:text-foreground hover:bg-white/10 transition-colors cursor-pointer"
            >
              <X className="size-3" />
            </button>
          </div>,
          document.body
        )}

      {/* Portal 1：全域單一高透透明灰水銀覆蓋層（同列頁籤排序或目標頁籤列插入時隱藏） */}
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
                opacity: dropTarget && !tabReorderPreview && !tabInsertPreview ? 1 : 0,
              }}
            />

            {/* Portal 2：1:1 零延遲 GPU 跟手浮動預覽卡（左側狀態亮點＋右側靠左雙行文字，gap 18px / px 11px / py 11px） */}
            <div
              ref={ghostRef}
              data-testid="v2-drag-ghost"
              className="v2-drag-ghost inline-flex w-fit max-w-[244px] items-center gap-[18px] px-[11px] py-[11px] select-none"
              style={{
                opacity: tabReorderPreview || tabInsertPreview ? 0 : 1,
                transition: "opacity 100ms ease-out",
                transformOrigin: "16px 50%",
              }}
            >
              <span
                className="size-2 rounded-full shrink-0"
                style={{
                  background: dropTarget
                    ? "rgba(255, 255, 255, 0.9)"
                    : "rgba(255, 255, 255, 0.28)",
                  boxShadow: dropTarget ? "0 0 8px rgba(255, 255, 255, 0.4)" : "none",
                }}
              />
              <div className="min-w-0 flex flex-col items-start text-left">
                <div className="text-t2 font-semibold text-foreground leading-snug truncate max-w-full">
                  {CARD_TITLES[draggingInfo.sourceCardId]?.zh ?? draggingInfo.sourceCardId}
                </div>
                <div
                  className="mt-0.5 inline-flex items-center justify-start gap-1 text-t1 leading-snug truncate max-w-full"
                  style={{
                    color: dropTarget
                      ? "rgba(241, 245, 249, 0.88)"
                      : "rgba(148, 163, 184, 0.72)",
                  }}
                >
                  {dropTarget ? (
                    (() => {
                      const { label, Icon } = dropActionMeta(
                        dropTarget.pos,
                        enableTabStacking,
                        Boolean(dropTarget.isSelfPopOut)
                      );
                      return (
                        <>
                          <Icon className="size-3 shrink-0" />
                          <span className="truncate">{label}</span>
                        </>
                      );
                    })()
                  ) : (
                    <span className="truncate">
                      {draggingInfo.fromTabBar
                        ? "拖至邊緣拆出 · 拖回頁籤列互換"
                        : "拖移至其他卡片邊緣或頁籤列"}
                    </span>
                  )}
                </div>
              </div>
            </div>
          </>,
          document.body
        )}
    </div>
  );
}
