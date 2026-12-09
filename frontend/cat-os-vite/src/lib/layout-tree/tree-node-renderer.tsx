import React, { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Plus, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { TreeSplitter, type ExtendedSeamStyle } from "./tree-splitter";
import {
  CARD_TITLES,
  type CardId,
  useLayoutStore,
} from "@/state/layoutStore";
import type { LayoutNode, LeafNode } from "./types";
import { CardSlotContext } from "./card-slot-context";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { usePresence } from "@/v2/hooks/usePresence";

/** 上層頁籤列同列即時滑位排序預覽（Chrome / VS Code 級磁吸讓位） */
export interface TabReorderPreview {
  leafId: string;
  draggedCardId: CardId;
  fromIndex: number;
  toIndex: number;
  /** 被拖曳頁籤的總寬度（含 gap px），供鄰居頁籤精準滑讓 */
  draggedSpanPx: number;
}

/** 跨窗格拖曳卡片至目標上層頁籤列時的即時吸納預覽（無白線，直接化成頁籤滑入並推開鄰居） */
export interface TabInsertPreview {
  targetLeafId: string;
  cardId: CardId;
  insertIndex: number;
  /** 預估頁籤寬度含間距（px），首幀即讓鄰居平滑讓位，掛載後以真實量測值精準微調 */
  estimatedSpanPx: number;
}

interface TreeNodeRendererProps {
  node: LayoutNode;
  isResizing: boolean;
  canRemove: boolean;
  draggingLeafId?: string | null;
  tabReorderPreview?: TabReorderPreview | null;
  tabInsertPreview?: TabInsertPreview | null;
  seamOverride?: ExtendedSeamStyle;
  minColPixel?: number;
  enableTabStacking?: boolean;
  availableCardsToStack?: CardId[];
  onStartDrag: (
    sourceLeafId: string,
    sourceCardId: CardId,
    coords?: { clientX: number; clientY: number; fromTabBar?: boolean }
  ) => void;
  onRatioChange: (splitId: string, ratio: number, persist: boolean) => void;
  onResetSplit: (splitId: string) => void;
  onRemoveLeaf: (leafId: string) => void;
  onSwitchTab?: (leafId: string, cardId: CardId) => void;
  onCloseTab?: (leafId: string, cardId: CardId) => void;
  onAddTab?: (leafId: string, cardId: CardId) => void;
  onToggleMaximize?: (leafId: string) => void;
  renderCard: (cardId: CardId) => ReactNode;
}

export const TreeNodeRenderer = memo(function TreeNodeRenderer(props: TreeNodeRendererProps) {
  const { node } = props;
  const storeSeamStyle = useLayoutStore((s) => s.seamStyle);
  const effectiveSeam: ExtendedSeamStyle = props.seamOverride ?? storeSeamStyle;
  // 像素級精準接縫：seamless 1px (0.5*2) / micro 6px (3*2) / obsidian 10px (5*2) / compact 8px (4*2) / floating 10px (5*2)
  const gapOffset =
    effectiveSeam === "seamless"
      ? 0.5
      : effectiveSeam === "micro"
      ? 3
      : effectiveSeam === "obsidian"
      ? 5
      : effectiveSeam === "compact"
      ? 4
      : 5;

  if (node.type === "split") {
    const isRow = node.direction === "row";
    const ratio = node.ratio;

    return (
      <div
        className={cn(
          "flex min-w-0 min-h-0 flex-1",
          isRow ? "flex-row items-stretch" : "flex-col items-stretch",
        )}
      >
        {/* 第一子分支 (First Child) */}
        <div
          style={
            isRow
              ? { width: `calc(${ratio * 100}% - ${gapOffset}px)`, flex: "0 0 auto" }
              : { height: `calc(${ratio * 100}% - ${gapOffset}px)`, flex: "0 0 auto" }
          }
          className="flex min-w-0 min-h-0 overflow-hidden"
        >
          <TreeNodeRenderer {...props} node={node.first} />
        </div>

        {/* 120 FPS rAF 樹分割線 */}
        <TreeSplitter
          direction={node.direction}
          currentRatio={node.ratio}
          seamStyle={effectiveSeam}
          minColPixel={props.minColPixel}
          onRatioChange={(newRatio, persist) =>
            props.onRatioChange(node.id, newRatio, persist)
          }
          onReset={() => props.onResetSplit(node.id)}
        />

        {/* 第二子分支 (Second Child) */}
        <div
          style={
            isRow
              ? { width: `calc(${(1 - ratio) * 100}% - ${gapOffset}px)`, flex: "0 0 auto" }
              : { height: `calc(${(1 - ratio) * 100}% - ${gapOffset}px)`, flex: "0 0 auto" }
          }
          className="flex min-w-0 min-h-0 overflow-hidden"
        >
          <TreeNodeRenderer {...props} node={node.second} />
        </div>
      </div>
    );
  }

  // 葉子卡片節點 (Leaf Node)
  return <LeafCardPane {...props} leaf={node} />;
});

interface LeafCardPaneProps extends TreeNodeRendererProps {
  leaf: LeafNode;
}

const LeafCardPane = memo(function LeafCardPane({
  leaf,
  isResizing,
  draggingLeafId,
  tabReorderPreview,
  tabInsertPreview,
  seamOverride,
  enableTabStacking,
  availableCardsToStack,
  onStartDrag,
  onSwitchTab,
  onCloseTab,
  onAddTab,
  onToggleMaximize,
  renderCard,
}: LeafCardPaneProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const addBtnRef = useRef<HTMLButtonElement>(null);
  const addMenuRef = useRef<HTMLDivElement>(null);
  const tabsTrackRef = useRef<HTMLDivElement>(null);
  const insertGhostRef = useRef<HTMLDivElement>(null);
  const suppressTabClickUntilRef = useRef<number>(0);
  const [addMenuOpen, setAddMenuOpen] = useState(false);
  const addMenuPresence = usePresence(addMenuOpen, 140);
  const [addMenuPos, setAddMenuPos] = useState<{ top: number; left: number; minWidth: number } | null>(null);
  const [tabIndicator, setTabIndicator] = useState<{ left: number; width: number } | null>(null);
  const [measuredInsertSpan, setMeasuredInsertSpan] = useState<number | null>(null);

  const storeSeamStyle = useLayoutStore((s) => s.seamStyle);
  const seamStyle: ExtendedSeamStyle = seamOverride ?? storeSeamStyle;
  const replaceLeafNode = useLayoutStore((s) => s.replaceLeafNode);

  const tabList = leaf.tabs && leaf.tabs.length > 1 ? leaf.tabs : null;
  const tabOrderSig = tabList ? tabList.join(",") : "";
  const cardId = (tabList && leaf.activeTab && tabList.includes(leaf.activeTab)
    ? leaf.activeTab
    : leaf.cardId) as CardId;
  const isReorderingHere = tabReorderPreview?.leafId === leaf.id;
  const isInsertingHere = tabInsertPreview?.targetLeafId === leaf.id;
  const isDraggingThis = draggingLeafId === leaf.id && !isReorderingHere;
  const stackableChoices = (availableCardsToStack ?? []).filter(
    (id) => !(tabList ? tabList.includes(id) : id === cardId)
  );
  const canShowAddMenu = Boolean(onAddTab && stackableChoices.length > 0 && enableTabStacking && tabList);

  const computeAddMenuPos = useCallback(() => {
    const btn = addBtnRef.current;
    if (!btn || typeof window === "undefined") return;
    const rect = btn.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const pad = 10;
    const gap = 6;
    const minW = 164;
    const measuredW = addMenuRef.current?.offsetWidth ?? minW;
    const w = Math.min(Math.max(minW, measuredW), vw - pad * 2);
    const estH = 34 + stackableChoices.length * 30;
    const measuredH = addMenuRef.current?.offsetHeight ?? estH;
    const h = Math.min(measuredH, vh - pad * 2);

    let left = rect.right - w;
    if (left < pad) left = pad;
    if (left + w > vw - pad) left = Math.max(pad, vw - w - pad);

    let top = rect.bottom + gap;
    if (top + h > vh - pad && rect.top - gap - h >= pad) {
      top = rect.top - gap - h;
    } else if (top + h > vh - pad) {
      top = Math.max(pad, vh - h - pad);
    }
    setAddMenuPos({ top: Math.round(top), left: Math.round(left), minWidth: minW });
  }, [stackableChoices.length]);

  useEffect(() => {
    if (!canShowAddMenu && addMenuOpen) {
      setAddMenuOpen(false);
    }
  }, [canShowAddMenu, addMenuOpen]);

  useLayoutEffect(() => {
    if (!addMenuPresence.mounted) {
      setAddMenuPos(null);
      return;
    }
    computeAddMenuPos();
    const raf = requestAnimationFrame(computeAddMenuPos);
    return () => cancelAnimationFrame(raf);
  }, [addMenuPresence.mounted, computeAddMenuPos]);

  useEffect(() => {
    if (!addMenuOpen) return;
    const onDown = (e: MouseEvent | PointerEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (addBtnRef.current?.contains(target) || addMenuRef.current?.contains(target)) return;
      setAddMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setAddMenuOpen(false);
        addBtnRef.current?.focus();
      }
    };
    window.addEventListener("pointerdown", onDown, true);
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("resize", computeAddMenuPos);
    window.addEventListener("scroll", computeAddMenuPos, true);
    return () => {
      window.removeEventListener("pointerdown", onDown, true);
      window.removeEventListener("keydown", onKey, true);
      window.removeEventListener("resize", computeAddMenuPos);
      window.removeEventListener("scroll", computeAddMenuPos, true);
    };
  }, [addMenuOpen, computeAddMenuPos]);

  // 量測跨格吸進來的真實預覽頁籤寬度，讓既有頁籤精準讓出 1:1 空位
  useLayoutEffect(() => {
    if (!isInsertingHere || !insertGhostRef.current) {
      setMeasuredInsertSpan(null);
      return;
    }
    const w = Math.round(insertGhostRef.current.getBoundingClientRect().width);
    if (w > 24) {
      setMeasuredInsertSpan(w + 4);
    }
  }, [isInsertingHere, tabInsertPreview?.cardId]);

  // 追蹤 3A 作用中頁籤幾何位置（含頁籤重排後即時重測），驅動平滑滑動指示器
  useLayoutEffect(() => {
    if (!enableTabStacking || !tabList || !tabsTrackRef.current) {
      setTabIndicator(null);
      return;
    }
    const track = tabsTrackRef.current;
    const activeEl = track.querySelector<HTMLElement>(`[data-testid="leaf-tab-${cardId}"]`);
    if (!activeEl) return;
    setTabIndicator({ left: activeEl.offsetLeft, width: activeEl.offsetWidth });
  }, [enableTabStacking, tabOrderSig, cardId, isReorderingHere, isInsertingHere]);

  // 標題列 6px 啟動死區門檻（源自 dnd-kit AbstractPointerSensor，杜絕點擊誤觸拖曳）
  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest("button, a, input, select, [role='button'], [data-no-drag]")) {
      return;
    }

    const rect = e.currentTarget.getBoundingClientRect();
    const headerDragLimit = enableTabStacking && tabList ? 76 : 44;
    if (e.clientY - rect.top > headerDragLimit) {
      return;
    }

    const startX = e.clientX;
    const startY = e.clientY;
    let started = false;

    const onMove = (ev: PointerEvent) => {
      if (started) return;
      if (Math.hypot(ev.clientX - startX, ev.clientY - startY) >= 6) {
        started = true;
        cleanup();
        onStartDrag(leaf.id, cardId, { clientX: ev.clientX, clientY: ev.clientY });
      }
    };
    const cleanup = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", cleanup);
      window.removeEventListener("pointercancel", cleanup);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", cleanup);
    window.addEventListener("pointercancel", cleanup);
  };

  // 從上層頁籤列直接按住拖曳單一頁籤（6px 啟動死區；留在上層頁籤列＝即時互換排序，拉離＝透明灰拆窗／移動）
  const handleTabPointerDown = (tabId: CardId, e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest("button[data-tab-action]")) return;
    const startX = e.clientX;
    const startY = e.clientY;
    let started = false;

    const onMove = (ev: PointerEvent) => {
      if (started) return;
      if (Math.hypot(ev.clientX - startX, ev.clientY - startY) >= 6) {
        started = true;
        suppressTabClickUntilRef.current = Date.now() + 260;
        cleanup();
        onStartDrag(leaf.id, tabId, {
          clientX: ev.clientX,
          clientY: ev.clientY,
          fromTabBar: true,
        });
      }
    };
    const cleanup = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", cleanup);
      window.removeEventListener("pointercancel", cleanup);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", cleanup);
    window.addEventListener("pointercancel", cleanup);
  };

  // 雙擊單卡標題列一鍵切換滿版專注（排除按鈕／輸入框等互動元件）
  const handleCardDoubleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!onToggleMaximize) return;
    if ((e.target as HTMLElement).closest("button, a, input, select, textarea, [role='button'], [data-no-drag]")) {
      return;
    }
    const rect = e.currentTarget.getBoundingClientRect();
    if (e.clientY - rect.top <= 44) {
      e.preventDefault();
      onToggleMaximize(leaf.id);
    }
  };

  return (
    <div
      ref={containerRef}
      data-leaf-id={leaf.id}
      data-card-id={cardId}
      data-has-tabs={enableTabStacking && tabList ? "true" : undefined}
      data-drag-source={isDraggingThis ? "true" : undefined}
      draggable={false}
      onDragStart={(e) => e.preventDefault()}
      onPointerDown={handlePointerDown}
      onDoubleClick={handleCardDoubleClick}
      className={cn(
        "relative flex flex-col flex-1 min-w-0 min-h-0 overflow-hidden bg-surface group/card select-none",
        seamStyle === "seamless" && "rounded-none border-0 shadow-none",
        seamStyle === "micro" && "rounded-[12px] border border-white/[0.07]",
        seamStyle === "obsidian" && "rounded-[16px] border border-white/[0.07]",
        seamStyle === "compact" && "rounded-[6px] border border-white/[0.07]",
        seamStyle === "floating" && "rounded-[6px] border border-white/[0.08]",
        isResizing && "pointer-events-none select-none"
      )}
    >
      {/* 3A 上層頁籤列判定區（支援點擊切換、雙擊滿版專注、中鍵關閉、同列滑位互換、跨格吸納與拉離拆窗） */}
      {enableTabStacking && tabList && (
        <div
          data-testid={`leaf-tabbar-${leaf.id}`}
          data-tabbar-leaf={leaf.id}
          data-tab-insert-active={isInsertingHere ? "true" : undefined}
          data-no-drag
          onDoubleClick={(e) => {
            if (!onToggleMaximize) return;
            if ((e.target as HTMLElement).closest("button[data-tab-action]")) return;
            e.preventDefault();
            e.stopPropagation();
            onToggleMaximize(leaf.id);
          }}
          className="relative flex h-9 shrink-0 items-center justify-between gap-1 px-2.5 select-none transition-colors duration-150"
          style={{
            background: isInsertingHere
              ? "rgba(255, 255, 255, 0.045)"
              : "rgba(255, 255, 255, 0.02)",
            borderBottom: isInsertingHere
              ? "1px solid rgba(255, 255, 255, 0.16)"
              : "1px solid rgba(255, 255, 255, 0.048)",
          }}
        >
          {(() => {
            const insertSpanPx =
              measuredInsertSpan ?? tabInsertPreview?.estimatedSpanPx ?? 108;
            const activeTabIndex = tabList.indexOf(cardId);
            const activeIndicatorShift =
              isInsertingHere &&
              tabInsertPreview &&
              activeTabIndex >= tabInsertPreview.insertIndex
                ? insertSpanPx
                : 0;

            return (
              <div className="flex-1 min-w-0 h-full overflow-x-auto no-scrollbar">
              <div
                ref={tabsTrackRef}
                data-tab-track={leaf.id}
                className="relative inline-flex h-full items-center gap-1 min-w-0"
                style={
                  isInsertingHere
                    ? { paddingRight: `${insertSpanPx}px` }
                    : undefined
                }
              >
                {tabIndicator && !isReorderingHere && (
                  <span
                    aria-hidden="true"
                    className="v2-tab-indicator"
                    style={{
                      transform: `translate3d(${Math.round(tabIndicator.left + activeIndicatorShift)}px, 0, 0)`,
                      width: `${tabIndicator.width}px`,
                    }}
                  />
                )}

                {/* 跨格拖入時直接化成真實高透透明灰頁籤吸進軌道，1:1 跟隨滑鼠橫向滑動 */}
                {isInsertingHere && tabInsertPreview && (
                  <div
                    ref={insertGhostRef}
                    data-testid={`tab-insert-ghost-${leaf.id}`}
                    data-tab-inserting-ghost={leaf.id}
                    className="pointer-events-none absolute left-0 top-1/2 -mt-[13px] z-30 flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-t1 font-medium shrink-0"
                    style={{
                      color: "var(--v2-fg)",
                      background: "rgba(28, 31, 38, 0.86)",
                      WebkitBackdropFilter: "blur(14px)",
                      backdropFilter: "blur(14px)",
                      border: "1px solid rgba(255, 255, 255, 0.28)",
                      boxShadow: "inset 0 1px 0 rgba(255, 255, 255, 0.18), 0 6px 18px rgba(0, 0, 0, 0.55)",
                      willChange: "transform",
                    }}
                  >
                    <span className="truncate max-w-[140px]">
                      {CARD_TITLES[tabInsertPreview.cardId]?.zh ?? tabInsertPreview.cardId}
                    </span>
                    <span className="grid size-4 place-items-center rounded opacity-45">
                      <X className="size-2.5" />
                    </span>
                  </div>
                )}

                {tabList.map((tid, idx) => {
                  const active = tid === cardId;
                  const label = CARD_TITLES[tid]?.zh ?? tid;
                  const isDraggedTab = isReorderingHere && tabReorderPreview?.draggedCardId === tid;

                  // 計算同列滑位互換 OR 跨格頁籤吸進來時，既有頁籤平滑讓位的距離
                  let shiftPx = 0;
                  if (isReorderingHere && tabReorderPreview && !isDraggedTab) {
                    const { fromIndex, toIndex, draggedSpanPx } = tabReorderPreview;
                    if (fromIndex < toIndex && idx > fromIndex && idx <= toIndex) {
                      shiftPx = -draggedSpanPx;
                    } else if (fromIndex > toIndex && idx >= toIndex && idx < fromIndex) {
                      shiftPx = draggedSpanPx;
                    }
                  } else if (isInsertingHere && tabInsertPreview) {
                    if (idx >= tabInsertPreview.insertIndex) {
                      shiftPx = insertSpanPx;
                    }
                  }

                  return (
                    <div
                      key={tid}
                      role="tab"
                      aria-selected={active}
                      data-testid={`leaf-tab-${tid}`}
                      data-tab-card-id={tid}
                      data-tab-dragging={isDraggedTab ? "true" : undefined}
                      onPointerDown={(e) => handleTabPointerDown(tid, e)}
                      onMouseDown={(e) => {
                        if (e.button === 1) e.preventDefault();
                      }}
                      onAuxClick={(e) => {
                        if (e.button === 1) {
                          e.preventDefault();
                          e.stopPropagation();
                          onCloseTab?.(leaf.id, tid);
                        }
                      }}
                      onClick={() => {
                        if (Date.now() < suppressTabClickUntilRef.current) return;
                        onSwitchTab?.(leaf.id, tid);
                      }}
                      title="點擊切換 · 雙擊滿版專注 · 中鍵關閉 · 左右拖互換 · 往下拉拆窗"
                      className={cn(
                        "group/tab relative flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-t1 font-medium cursor-pointer shrink-0",
                        isDraggedTab ? "z-30 cursor-grabbing" : "z-10 transition-colors"
                      )}
                      style={{
                        color: isDraggedTab || active ? "var(--v2-fg)" : "var(--v2-muted)",
                        ...(isDraggedTab
                          ? {
                              background: "rgba(28, 31, 38, 0.86)",
                              WebkitBackdropFilter: "blur(14px)",
                              backdropFilter: "blur(14px)",
                              border: "1px solid rgba(255, 255, 255, 0.28)",
                              boxShadow:
                                "inset 0 1px 0 rgba(255, 255, 255, 0.18), 0 6px 18px rgba(0, 0, 0, 0.55)",
                              willChange: "transform",
                            }
                          : isReorderingHere || isInsertingHere
                          ? {
                              transform: `translate3d(${Math.round(shiftPx)}px, 0, 0)`,
                              transition:
                                "transform 180ms cubic-bezier(0.22, 1, 0.36, 1), color 150ms ease",
                            }
                          : undefined),
                      }}
                    >
                      <span className="truncate max-w-[140px]">{label}</span>

                      {/* 關閉單頁籤 */}
                      {onCloseTab && (
                        <V2Tooltip label="關閉此頁籤" side="bottom">
                          <button
                            type="button"
                            data-tab-action="close"
                            aria-label={`關閉 ${label} 頁籤`}
                            onClick={(e) => {
                              e.stopPropagation();
                              onCloseTab(leaf.id, tid);
                            }}
                            className="grid size-4 place-items-center rounded opacity-45 group-hover/tab:opacity-90 hover:!opacity-100 hover:bg-white/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] transition-opacity cursor-pointer"
                          >
                            <X className="size-2.5" />
                          </button>
                        </V2Tooltip>
                      )}
                    </div>
                  );
                })}
              </div>
              </div>
            );
          })()}

          {/* 窗格右側「+ 疊入卡片」按鈕（選單經 Portal 掛載於 document.body，徹底杜絕頁籤列與卡片 overflow 裁切） */}
          {canShowAddMenu && (
            <div className="relative flex items-center pl-1 shrink-0">
              <V2Tooltip label="疊入卡片作為同格頁籤" disabled={addMenuOpen} side="bottom">
                <button
                  ref={addBtnRef}
                  type="button"
                  data-tab-action="add"
                  aria-label="疊入其他卡片到此窗格"
                  aria-haspopup="menu"
                  aria-expanded={addMenuOpen}
                  onClick={() => setAddMenuOpen((v) => !v)}
                  className="grid size-6 place-items-center rounded-[7px] text-muted-foreground hover:text-foreground hover:bg-white/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] transition-colors cursor-pointer"
                  style={
                    addMenuOpen
                      ? {
                          color: "var(--v2-accent)",
                          background: "var(--v2-accent-soft)",
                        }
                      : undefined
                  }
                >
                  <Plus className="size-3.5" />
                </button>
              </V2Tooltip>
              {addMenuPresence.mounted &&
                typeof document !== "undefined" &&
                createPortal(
                  <div
                    ref={addMenuRef}
                    role="menu"
                    aria-label="疊入為同格頁籤"
                    data-testid="leaf-tab-add-menu"
                    data-state={addMenuPresence.state}
                    data-no-drag
                    className="v2-popover-surface fixed z-[130] max-h-[60dvh] overflow-y-auto overscroll-contain rounded-xl py-1 text-t1"
                    style={{
                      top: addMenuPos ? `${addMenuPos.top}px` : "-9999px",
                      left: addMenuPos ? `${addMenuPos.left}px` : "-9999px",
                      minWidth: `${addMenuPos?.minWidth ?? 164}px`,
                      visibility: addMenuPos ? "visible" : "hidden",
                      background: "var(--v2-popover)",
                      border: "1px solid var(--v2-border-strong)",
                      boxShadow: "0 14px 36px rgba(0, 0, 0, 0.82)",
                    }}
                  >
                    <div className="px-2.5 py-1.5 text-t1 font-medium text-muted-foreground border-b border-white/[0.06]">
                      疊入為同格頁籤
                    </div>
                    {stackableChoices.map((cid) => (
                      <button
                        key={cid}
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          onAddTab?.(leaf.id, cid);
                          setAddMenuOpen(false);
                        }}
                        className="flex w-full items-center justify-between px-2.5 py-1.5 text-left text-t2 text-foreground hover:bg-white/[0.07] focus:outline-none focus-visible:bg-white/[0.09] cursor-pointer"
                      >
                        <span>{CARD_TITLES[cid]?.zh ?? cid}</span>
                      </button>
                    ))}
                  </div>,
                  document.body
                )}
            </div>
          )}
        </div>
      )}

      <div className="flex-1 min-h-0 flex flex-col overflow-hidden [&_.panel]:border-0 [&_.panel]:rounded-none [&_.panel]:bg-transparent [&_.panel]:backdrop-blur-none [&_.panel]:shadow-none">
        <LeafCardBody leafId={leaf.id} cardId={cardId} replaceLeafNode={replaceLeafNode} renderCard={renderCard} />
      </div>
    </div>
  );
});

const LeafCardBody = memo(function LeafCardBody({
  leafId,
  cardId,
  replaceLeafNode,
  renderCard,
}: {
  leafId: string;
  cardId: CardId;
  replaceLeafNode: (leafId: string, newCardId: CardId) => void;
  renderCard: (cardId: CardId) => ReactNode;
}) {
  const slotCtx = useMemo(
    () => ({
      leafId,
      cardId,
      replaceCard: (newCardId: CardId) => replaceLeafNode(leafId, newCardId),
    }),
    [leafId, cardId, replaceLeafNode],
  );
  return <CardSlotContext.Provider value={slotCtx}>{renderCard(cardId)}</CardSlotContext.Provider>;
});
