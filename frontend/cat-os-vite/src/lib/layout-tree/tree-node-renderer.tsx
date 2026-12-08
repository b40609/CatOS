import React, { useEffect, useRef, useState, type ReactNode } from "react";
import { Columns2, Plus, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { TreeSplitter, type ExtendedSeamStyle } from "./tree-splitter";
import {
  CARD_TITLES,
  type CardId,
  useLayoutStore,
} from "@/state/layoutStore";
import type { LayoutNode, LeafNode } from "./types";
import { CardSlotContext } from "./card-slot-context";

interface TreeNodeRendererProps {
  node: LayoutNode;
  isResizing: boolean;
  canRemove: boolean;
  draggingLeafId?: string | null;
  seamOverride?: ExtendedSeamStyle;
  minColPixel?: number;
  enableTabStacking?: boolean;
  availableCardsToStack?: CardId[];
  previewTargetLeafId?: string | null;
  onStartDrag: (sourceLeafId: string, sourceCardId: CardId, e: React.PointerEvent) => void;
  onRatioChange: (splitId: string, ratio: number, persist: boolean) => void;
  onResetSplit: (splitId: string) => void;
  onRemoveLeaf: (leafId: string) => void;
  onSwitchTab?: (leafId: string, cardId: CardId) => void;
  onCloseTab?: (leafId: string, cardId: CardId) => void;
  onAddTab?: (leafId: string, cardId: CardId) => void;
  onPopOutTab?: (leafId: string, cardId: CardId) => void;
  renderCard: (cardId: CardId) => ReactNode;
}

export function TreeNodeRenderer(props: TreeNodeRendererProps) {
  const { node } = props;
  const storeSeamStyle = useLayoutStore((s) => s.seamStyle);
  const effectiveSeam: ExtendedSeamStyle = props.seamOverride ?? storeSeamStyle;
  // 像素級精準接縫：seamless 1px (0.5*2) / micro 3px (1.5*2) / compact 8px (4*2) / floating 10px (5*2)
  const gapOffset =
    effectiveSeam === "seamless"
      ? 0.5
      : effectiveSeam === "micro"
      ? 1.5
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
  seamOverride,
  enableTabStacking,
  availableCardsToStack,
  previewTargetLeafId,
  onStartDrag,
  onSwitchTab,
  onCloseTab,
  onAddTab,
  onPopOutTab,
  renderCard,
}: LeafCardPaneProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [addMenuOpen, setAddMenuOpen] = useState(false);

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
  const cardId = (tabList && leaf.activeTab && tabList.includes(leaf.activeTab)
    ? leaf.activeTab
    : leaf.cardId) as CardId;
  const isDraggingThis = draggingLeafId === leaf.id;
  const isTabDropPreview = Boolean(enableTabStacking && previewTargetLeafId === leaf.id);

  // 1. 實時流體落位預演槽 (Live Landing Slot)
  if (leaf.id.startsWith("preview-slot-")) {
    const dragPreviewMode = useLayoutStore.getState().dragPreviewMode;

    if (dragPreviewMode === "real-card") {
      return (
        <div
          ref={containerRef}
          data-leaf-id={leaf.id}
          data-card-id={leaf.cardId}
          className={cn(
            "relative flex flex-col flex-1 min-w-0 min-h-0 overflow-hidden bg-surface/90 backdrop-blur-md ring-2 ring-primary/80 shadow-[0_0_30px_rgba(232,180,94,0.3)] animate-in zoom-in-95 duration-150 group/card",
            seamStyle === "seamless" && "rounded-none",
            seamStyle === "micro" && "rounded-[4px] border border-primary/75",
            seamStyle === "compact" && "rounded-md border border-primary/75",
            seamStyle === "floating" && "rounded-xl border border-primary/80"
          )}
        >
          <div className="absolute top-0 left-0 right-0 h-[2px] bg-gradient-to-r from-transparent via-primary to-transparent animate-pulse z-20 pointer-events-none" />
          <div className="flex-1 min-h-0 flex flex-col overflow-hidden [&_.panel]:border-0 [&_.panel]:rounded-none [&_.panel]:bg-transparent [&_.panel]:backdrop-blur-none [&_.panel]:shadow-none">
            {renderCard(leaf.cardId)}
          </div>
        </div>
      );
    }

    if (dragPreviewMode === "minimal-blueprint") {
      return (
        <div
          ref={containerRef}
          data-leaf-id={leaf.id}
          data-card-id={leaf.cardId}
          className={cn(
            "relative flex flex-col flex-1 min-w-0 min-h-0 overflow-hidden bg-primary/[0.08] border-2 border-dashed border-primary/70 backdrop-blur-sm animate-in zoom-in-95 duration-150 items-center justify-center select-none",
            seamStyle === "seamless" && "rounded-none",
            seamStyle === "micro" && "rounded-[4px]",
            seamStyle === "compact" && "rounded-md",
            seamStyle === "floating" && "rounded-xl"
          )}
        >
          <div className="size-2 rounded-full bg-primary/70 animate-ping" />
        </div>
      );
    }

    return (
      <div
        ref={containerRef}
        data-leaf-id={leaf.id}
        data-card-id={leaf.cardId}
        className={cn(
          "relative flex flex-col flex-1 min-w-0 min-h-0 overflow-hidden bg-surface/80 border border-primary/50 shadow-sm animate-in zoom-in-95 duration-150 select-none",
          seamStyle === "seamless" && "rounded-none",
          seamStyle === "micro" && "rounded-[4px]",
          seamStyle === "compact" && "rounded-md",
          seamStyle === "floating" && "rounded-xl"
        )}
      >
        <div className="flex items-center justify-between px-3 py-2 bg-secondary/50 border-b border-border/80 shrink-0">
          <span className="text-t4 font-semibold text-primary">
            {CARD_TITLES[leaf.cardId]?.zh || leaf.cardId}
          </span>
          <span className="text-t2 font-mono text-primary/80">⊞ 就位</span>
        </div>
        <div className="flex-1 flex items-center justify-center p-4">
          <div className="w-16 h-1 bg-primary/20 rounded-full" />
        </div>
      </div>
    );
  }

  // 2. 一般卡片節點（含 3A 同格頁籤堆疊列）
  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("button, a, input, select, [role='button'], [data-no-drag]")) {
      return;
    }

    const rect = e.currentTarget.getBoundingClientRect();
    const headerDragLimit = enableTabStacking && tabList ? 76 : 44;
    if (e.clientY - rect.top > headerDragLimit) {
      return;
    }

    e.preventDefault();
    try {
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    } catch {
      // 容錯略過
    }

    onStartDrag(leaf.id, cardId, e);
  };

  // 從頁籤列直接按住拖曳單一頁籤（需移動超過 6px 才啟動拖曳，避免影響單擊切換頁籤）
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
        cleanup();
        onStartDrag(leaf.id, tabId, e);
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
      draggable={false}
      onDragStart={(e) => e.preventDefault()}
      onPointerDown={handlePointerDown}
      className={cn(
        "relative flex flex-col flex-1 min-w-0 min-h-0 overflow-hidden bg-surface group/card select-none",
        seamStyle === "seamless" && "rounded-none border-0 shadow-none",
        seamStyle === "micro" && "rounded-[4px] border border-white/[0.07]",
        seamStyle === "compact" && "rounded-[6px] border border-white/[0.07]",
        seamStyle === "floating" && "rounded-[6px] border border-white/[0.08]",
        !isResizing && "transition-all duration-200",
        isResizing && "pointer-events-none select-none",
        isDraggingThis && "opacity-35 border-2 border-dashed border-primary/70 ring-1 ring-primary/30",
        isTabDropPreview && "ring-2 ring-inset ring-primary/85"
      )}
    >
      {/* 3A 同格頁籤堆疊列（Tab Stack）：僅當多卡疊入同一窗格時呈現，支援單擊切換、拖出拆窗、一鍵拆開與疊入新卡 */}
      {enableTabStacking && tabList && (
        <div
          data-testid={`leaf-tabbar-${leaf.id}`}
          data-no-drag
          className="relative flex h-8 shrink-0 items-stretch justify-between overflow-x-auto no-scrollbar select-none"
          style={{
            background: "var(--v2-sidebar, #060709)",
            borderBottom: "1px solid var(--v2-border)",
          }}
        >
          <div className="flex items-stretch min-w-0">
            {tabList.map((tid) => {
              const active = tid === cardId;
              const label = CARD_TITLES[tid]?.zh ?? tid;
              return (
                <div
                  key={tid}
                  role="tab"
                  aria-selected={active}
                  data-testid={`leaf-tab-${tid}`}
                  onPointerDown={(e) => handleTabPointerDown(tid, e)}
                  onClick={() => onSwitchTab?.(leaf.id, tid)}
                  title="點擊切換頁籤 · 拖曳至邊緣拆出獨立窗格"
                  className="group/tab relative flex items-center gap-1.5 px-3 text-t1 font-medium transition-colors cursor-pointer shrink-0"
                  style={{
                    background: active ? "var(--v2-surface)" : "transparent",
                    color: active ? "var(--v2-fg)" : "var(--v2-muted)",
                    borderRight: "1px solid var(--v2-border)",
                  }}
                >
                  {active && (
                    <span
                      className="absolute top-0 right-0 left-0 h-[1.5px]"
                      style={{ background: "var(--v2-accent)" }}
                    />
                  )}
                  <span className="truncate max-w-[140px]">{label}</span>

                  {/* 一鍵拆出獨立窗格 */}
                  {onPopOutTab && (
                    <button
                      type="button"
                      data-tab-action="popout"
                      aria-label={`拆出 ${label} 為獨立窗格`}
                      title="拆出為獨立窗格"
                      onClick={(e) => {
                        e.stopPropagation();
                        onPopOutTab(leaf.id, tid);
                      }}
                      className="grid size-4 place-items-center rounded opacity-0 group-hover/tab:opacity-80 hover:!opacity-100 hover:bg-white/10 transition-opacity cursor-pointer"
                    >
                      <Columns2 className="size-2.5" />
                    </button>
                  )}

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
                      className="grid size-4 place-items-center rounded opacity-60 hover:opacity-100 hover:bg-white/10 transition-opacity cursor-pointer"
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

      {/* 3A 中央拖曳疊入提示條 */}
      {isTabDropPreview && (
        <div
          className="pointer-events-none absolute top-2 right-2 z-30 rounded px-2 py-0.5 text-t1 font-medium"
          style={{
            background: "var(--v2-accent)",
            color: "var(--v2-accent-ink)",
          }}
        >
          放開即疊入為同格頁籤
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
