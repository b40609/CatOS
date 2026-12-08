import React, { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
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

/** 上層頁籤列同列即時滑位排序預覽（Chrome / VS Code 級磁吸讓位） */
export interface TabReorderPreview {
  leafId: string;
  draggedCardId: CardId;
  fromIndex: number;
  toIndex: number;
  /** 被拖曳頁籤的總寬度（含 gap px），供鄰居頁籤精準滑讓 */
  draggedSpanPx: number;
}

/** 跨窗格拖曳卡片至目標上層頁籤列時的指定插槽預覽 */
export interface TabInsertPreview {
  targetLeafId: string;
  insertIndex: number;
  /** 相對於目標頁籤軌道左緣的垂直插入線座標 (px) */
  indicatorX: number;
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
  renderCard: (cardId: CardId) => ReactNode;
}

export function TreeNodeRenderer(props: TreeNodeRendererProps) {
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
          !props.isResizing && "transition-all duration-200"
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
}

interface LeafCardPaneProps extends TreeNodeRendererProps {
  leaf: LeafNode;
}

function LeafCardPane({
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
  renderCard,
}: LeafCardPaneProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const tabsTrackRef = useRef<HTMLDivElement>(null);
  const suppressTabClickUntilRef = useRef<number>(0);
  const [addMenuOpen, setAddMenuOpen] = useState(false);
  const [tabIndicator, setTabIndicator] = useState<{ left: number; width: number } | null>(null);

  const storeSeamStyle = useLayoutStore((s) => s.seamStyle);
  const seamStyle: ExtendedSeamStyle = seamOverride ?? storeSeamStyle;
  const replaceLeafNode = useLayoutStore((s) => s.replaceLeafNode);

  useEffect(() => {
    if (!addMenuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setAddMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [addMenuOpen]);

  const tabList = leaf.tabs && leaf.tabs.length > 1 ? leaf.tabs : null;
  const tabOrderSig = tabList ? tabList.join(",") : "";
  const cardId = (tabList && leaf.activeTab && tabList.includes(leaf.activeTab)
    ? leaf.activeTab
    : leaf.cardId) as CardId;
  const isReorderingHere = tabReorderPreview?.leafId === leaf.id;
  const isInsertingHere = tabInsertPreview?.targetLeafId === leaf.id;
  const isDraggingThis = draggingLeafId === leaf.id && !isReorderingHere;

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
  }, [enableTabStacking, tabOrderSig, cardId, isReorderingHere]);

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

  const stackableChoices = (availableCardsToStack ?? []).filter(
    (id) => !(tabList ? tabList.includes(id) : id === cardId)
  );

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
      {/* 3A 上層頁籤列判定區（支援點擊切換、左右拖曳即時滑位互換、跨格指定位置插入與拉離拆窗） */}
      {enableTabStacking && tabList && (
        <div
          data-testid={`leaf-tabbar-${leaf.id}`}
          data-tabbar-leaf={leaf.id}
          data-tab-insert-active={isInsertingHere ? "true" : undefined}
          data-no-drag
          className="relative flex h-9 shrink-0 items-center justify-between gap-1 px-2.5 overflow-x-auto no-scrollbar select-none transition-colors duration-150"
          style={{
            background: isInsertingHere
              ? "rgba(255, 255, 255, 0.055)"
              : "rgba(255, 255, 255, 0.02)",
            borderBottom: isInsertingHere
              ? "1px solid rgba(255, 255, 255, 0.24)"
              : "1px solid rgba(255, 255, 255, 0.048)",
          }}
        >
          <div
            ref={tabsTrackRef}
            data-tab-track={leaf.id}
            className="relative flex h-full items-center gap-1 min-w-0"
          >
            {tabIndicator && !isReorderingHere && (
              <span
                aria-hidden="true"
                className="v2-tab-indicator"
                style={{
                  transform: `translate3d(${tabIndicator.left}px, 0, 0)`,
                  width: `${tabIndicator.width}px`,
                }}
              />
            )}

            {/* 跨格拖入上層頁籤列時的冷銀垂直插入線 */}
            {isInsertingHere && tabInsertPreview && (
              <span
                aria-hidden="true"
                data-testid={`tab-insert-line-${leaf.id}`}
                className="pointer-events-none absolute top-1.5 bottom-1.5 z-30 w-[2px] rounded-full transition-transform duration-120 ease-out"
                style={{
                  left: 0,
                  transform: `translate3d(${Math.round(tabInsertPreview.indicatorX)}px, 0, 0)`,
                  background: "rgba(241, 245, 249, 0.92)",
                  boxShadow: "0 0 10px rgba(255, 255, 255, 0.45)",
                }}
              />
            )}

            {tabList.map((tid, idx) => {
              const active = tid === cardId;
              const label = CARD_TITLES[tid]?.zh ?? tid;
              const isDraggedTab = isReorderingHere && tabReorderPreview?.draggedCardId === tid;

              // 計算同列滑位互換時鄰居頁籤的讓位距離
              let shiftPx = 0;
              if (isReorderingHere && tabReorderPreview && !isDraggedTab) {
                const { fromIndex, toIndex, draggedSpanPx } = tabReorderPreview;
                if (fromIndex < toIndex && idx > fromIndex && idx <= toIndex) {
                  shiftPx = -draggedSpanPx;
                } else if (fromIndex > toIndex && idx >= toIndex && idx < fromIndex) {
                  shiftPx = draggedSpanPx;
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
                  onClick={() => {
                    if (Date.now() < suppressTabClickUntilRef.current) return;
                    onSwitchTab?.(leaf.id, tid);
                  }}
                  title="點擊切換 · 在頁籤列左右拖動可互換順序 · 往下拉離可拆為獨立窗格"
                  className={cn(
                    "group/tab relative flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-t1 font-medium cursor-pointer shrink-0",
                    isDraggedTab ? "z-30 cursor-grabbing" : "z-10 transition-colors"
                  )}
                  style={{
                    color: isDraggedTab || active ? "var(--v2-fg)" : "var(--v2-muted)",
                    ...(isDraggedTab
                      ? {
                          background: "rgba(255, 255, 255, 0.14)",
                          border: "1px solid rgba(255, 255, 255, 0.28)",
                          boxShadow: "0 6px 18px rgba(0, 0, 0, 0.55)",
                          willChange: "transform",
                        }
                      : isReorderingHere
                      ? {
                          transform: `translate3d(${Math.round(shiftPx)}px, 0, 0)`,
                          transition: "transform 180ms cubic-bezier(0.22, 1, 0.36, 1), color 150ms ease",
                        }
                      : undefined),
                  }}
                >
                  <span className="truncate max-w-[140px]">{label}</span>

                  {/* 關閉單頁籤 */}
                  {onCloseTab && (
                    <button
                      type="button"
                      data-tab-action="close"
                      aria-label={`關閉 ${label} 頁籤`}
                      title="關閉此頁籤"
                      onClick={(e) => {
                        e.stopPropagation();
                        onCloseTab(leaf.id, tid);
                      }}
                      className="grid size-4 place-items-center rounded opacity-45 group-hover/tab:opacity-90 hover:!opacity-100 hover:bg-white/10 transition-opacity cursor-pointer"
                    >
                      <X className="size-2.5" />
                    </button>
                  )}
                </div>
              );
            })}
          </div>

          {/* 窗格右側「+ 疊入卡片」按鈕 */}
          {onAddTab && stackableChoices.length > 0 && (
            <div ref={menuRef} className="relative flex items-center px-1.5 shrink-0">
              <button
                type="button"
                data-tab-action="add"
                aria-label="疊入其他卡片到此窗格"
                title="疊入卡片作為同格頁籤"
                onClick={() => setAddMenuOpen((v) => !v)}
                className="grid size-6 place-items-center rounded text-muted-foreground hover:text-foreground hover:bg-white/10 transition-colors cursor-pointer"
              >
                <Plus className="size-3.5" />
              </button>
              {addMenuOpen && (
                <div
                  className="absolute top-full right-1 mt-1 z-40 min-w-[156px] rounded-md py-1 text-t1"
                  style={{
                    background: "var(--v2-popover)",
                    border: "1px solid var(--v2-border-strong)",
                    boxShadow: "0 12px 32px rgba(0,0,0,0.8)",
                  }}
                >
                  <div className="px-2.5 py-1 text-t1 text-muted-foreground border-b border-white/[0.06]">
                    疊入為同格頁籤
                  </div>
                  {stackableChoices.map((cid) => (
                    <button
                      key={cid}
                      type="button"
                      onClick={() => {
                        onAddTab(leaf.id, cid);
                        setAddMenuOpen(false);
                      }}
                      className="flex w-full items-center justify-between px-2.5 py-1.5 text-left text-foreground hover:bg-white/[0.07] cursor-pointer"
                    >
                      <span>{CARD_TITLES[cid]?.zh ?? cid}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      <div className="flex-1 min-h-0 flex flex-col overflow-hidden [&_.panel]:border-0 [&_.panel]:rounded-none [&_.panel]:bg-transparent [&_.panel]:backdrop-blur-none [&_.panel]:shadow-none">
        <CardSlotContext.Provider
          value={{
            leafId: leaf.id,
            cardId,
            replaceCard: (newCardId) => replaceLeafNode(leaf.id, newCardId),
          }}
        >
          {renderCard(cardId)}
        </CardSlotContext.Provider>
      </div>
    </div>
  );
}
