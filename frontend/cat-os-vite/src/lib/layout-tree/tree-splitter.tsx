import React, { useRef, useState } from "react";
import { cn } from "@/lib/utils";
import type { SplitDirection } from "./types";
import { useLayoutStore, type SeamStyle } from "@/state/layoutStore";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

export type ExtendedSeamStyle = SeamStyle | "micro" | "obsidian";

interface TreeSplitterProps {
  direction: SplitDirection;
  currentRatio: number;
  onRatioChange: (newRatio: number, persist: boolean) => void;
  onReset: () => void;
  seamStyle?: ExtendedSeamStyle;
  /** 縱向最小像素防壓爆底線（預設 120px，可依軸 2 / 軸 3 調整） */
  minColPixel?: number;
}

export function TreeSplitter({
  direction,
  currentRatio,
  onRatioChange,
  onReset,
  seamStyle: propSeamStyle,
  minColPixel = 120,
}: TreeSplitterProps) {
  const storeSeamStyle = useLayoutStore((s) => s.seamStyle);
  const seamStyle: ExtendedSeamStyle = propSeamStyle || storeSeamStyle || "seamless";

  const [isDragging, setIsDragging] = useState(false);
  const [isSnapped, setIsSnapped] = useState(false);
  const splitterRef = useRef<HTMLDivElement>(null);

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const splitterEl = splitterRef.current;
    if (!splitterEl) return;

    // 取得父容器尺寸
    const parent = splitterEl.parentElement;
    if (!parent) return;

    const parentRect = parent.getBoundingClientRect();
    const isRow = direction === "row";
    const containerSize = isRow ? parentRect.width : parentRect.height;
    if (containerSize <= 0) return;

    setIsDragging(true);
    const startCoord = isRow ? e.clientX : e.clientY;
    const startRatio = currentRatio;

    document.body.style.cursor = isRow ? "col-resize" : "row-resize";
    document.body.style.userSelect = "none";

    let rafId: number | null = null;
    let latestRatio = startRatio;

    // 業界標準安全底線 (VS Code / Bloomberg / TradingView 規格)：
    // 橫向寬度至少 260px，縱向高度依設定防壓爆底線，防止被拉出畸形死角
    const minPixel = isRow ? 260 : minColPixel;
    const minRatio = Math.max(0.12, Math.min(0.42, minPixel / containerSize));
    const maxRatio = 1 - minRatio;

    const onPointerMove = (moveEvt: PointerEvent) => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        const currentCoord = isRow ? moveEvt.clientX : moveEvt.clientY;
        const delta = currentCoord - startCoord;
        const deltaRatio = delta / containerSize;
        const rawNext = startRatio + deltaRatio;
        // 接近 50% 中線 (±1.5%) 時輕微磁吸，方便雙欄／上下精準均分
        const snapped = Math.abs(rawNext - 0.5) <= 0.015 && minRatio <= 0.5 && maxRatio >= 0.5;
        const nextRatio = snapped
          ? 0.5
          : Math.min(maxRatio, Math.max(minRatio, Number(rawNext.toFixed(4))));
        latestRatio = nextRatio;
        setIsSnapped(snapped);
        onRatioChange(nextRatio, false); // 拖曳中 120 FPS rAF，不呼叫持久化，0 I/O 阻塞
      });
    };

    const onPointerUp = () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      setIsDragging(false);
      setIsSnapped(false);
      onRatioChange(latestRatio, true); // 放開滑鼠時持久化儲存
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerUp);
    };

    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerUp);
  };

  const isRow = direction === "row";

  return (
    <V2Tooltip
      label="拖曳調整比例（接近 50% 自動磁吸）"
      desc="雙擊還原預設比例"
      disabled={isDragging}
      delayMs={450}
      side={isRow ? "right" : "bottom"}
    >
      <div
        ref={splitterRef}
        role="separator"
        aria-orientation={isRow ? "vertical" : "horizontal"}
        aria-label={isRow ? "調整左右面板寬度" : "調整上下卡片高度"}
        data-tree-splitter={direction}
        data-dragging={isDragging ? "true" : undefined}
        data-snapped={isSnapped ? "true" : undefined}
        onPointerDown={handlePointerDown}
        onDoubleClick={onReset}
        className={cn(
          "relative flex items-center justify-center select-none group touch-none shrink-0 z-20",
          seamStyle === "compact" && (
            isRow
              ? "w-[8px] cursor-col-resize self-stretch before:absolute before:inset-y-0 before:-inset-x-1.5 before:z-10"
              : "h-[8px] cursor-row-resize w-full before:absolute before:inset-x-0 before:-inset-y-1.5 before:z-10"
          ),
          /* 1B 精工中隙：精準 6px 純黑溝槽＋透明拖曳熱區 */
          seamStyle === "micro" && (
            isRow
              ? "w-[6px] cursor-col-resize self-stretch before:absolute before:inset-y-0 before:-inset-x-[2px] before:z-10"
              : "h-[6px] cursor-row-resize w-full before:absolute before:inset-x-0 before:-inset-y-[2px] before:z-10"
          ),
          /* 1C 曜石大圓角：精準 10px 透氣純黑溝槽，平時純淨無雜訊，hover 浮現居中冷銀導軌 */
          seamStyle === "obsidian" && (
            isRow
              ? "w-[10px] cursor-col-resize self-stretch before:absolute before:inset-y-0 before:-inset-x-[2px] before:z-10"
              : "h-[10px] cursor-row-resize w-full before:absolute before:inset-x-0 before:-inset-y-[2px] before:z-10"
          ),
          /* 1A VS Code / Allotment 貼邊共享 1px 暗線＋4px 透明浮動 Sash（零版面推擠） */
          seamStyle === "seamless" && (
            isRow
              ? "w-[1px] cursor-col-resize self-stretch before:absolute before:inset-y-0 before:-inset-x-[3px] before:z-10"
              : "h-[1px] cursor-row-resize w-full before:absolute before:inset-x-0 before:-inset-y-[3px] before:z-10"
          ),
          seamStyle === "floating" && (
            isRow
              ? "w-2.5 cursor-col-resize self-stretch -mx-[3px]"
              : "h-2.5 cursor-row-resize w-full -my-[3px]"
          )
        )}
      >
      {/* 分割線導軌：全面統一冷中性高透銀灰微光（零黃偏），拖至 50% 磁吸時微亮回饋 */}
      <div
        data-testid="tree-splitter-rail"
        className={cn(
          "pointer-events-none transition-all",
          seamStyle === "seamless" ? "duration-150 delay-75 group-hover:delay-75" : "duration-150",
          isRow ? "h-full" : "w-full",
          (seamStyle === "micro" || seamStyle === "obsidian") && (
            isDragging
              ? cn(
                  "rounded-full",
                  isSnapped
                    ? "bg-white/80 shadow-[0_0_12px_rgba(255,255,255,0.38)]"
                    : "bg-white/50 shadow-[0_0_8px_rgba(255,255,255,0.2)]",
                  isRow ? "w-[2px] h-full" : "h-[2px] w-full"
                )
              : cn("bg-transparent rounded-full group-hover:bg-white/28", isRow ? "w-[2px] h-14" : "h-[2px] w-14")
          ),
          (seamStyle === "compact" || seamStyle === "floating") && (
            isDragging
              ? cn(
                  isSnapped
                    ? "bg-white/80 shadow-[0_0_12px_rgba(255,255,255,0.38)]"
                    : "bg-white/50 shadow-[0_0_8px_rgba(255,255,255,0.2)]",
                  isRow ? "w-[2px]" : "h-[2px]"
                )
              : cn("bg-transparent group-hover:bg-white/30", isRow ? "w-[1px]" : "h-[1px]")
          ),
          seamStyle === "seamless" && (
            isDragging
              ? cn(
                  isSnapped
                    ? "bg-white/80 shadow-[0_0_12px_rgba(255,255,255,0.38)]"
                    : "bg-white/50 shadow-[0_0_8px_rgba(255,255,255,0.2)]",
                  isRow ? "w-[2px]" : "h-[2px]"
                )
              : cn(
                  "bg-white/[0.08] group-hover:bg-white/35",
                  isRow ? "w-[1px] group-hover:w-[2px]" : "h-[1px] group-hover:h-[2px]"
                )
          )
        )}
      />
      </div>
    </V2Tooltip>
  );
}
