import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

export type TooltipSide = "top" | "bottom" | "left" | "right";

export interface V2TooltipProps {
  label: string;
  desc?: string;
  shortcut?: string;
  side?: TooltipSide;
  /** 停用時不顯示 Tooltip */
  disabled?: boolean;
  /** 手動覆寫開啟延遲 (ms)；預設 260ms，連續滑動時自動降至 0ms */
  delayMs?: number;
  children: React.ReactElement<Record<string, unknown>>;
}

// 全域群組暖機時間戳：380ms 內連續滑過工具列圖示時 0ms 瞬切，無延遲感
let lastClosedAt = 0;
const WARM_WINDOW_MS = 380;

/**
 * V2 統一自訂 Tooltip（取代瀏覽器原生慢半拍 title）
 * - Portal 掛載＋視窗邊界自動避讓
 * - 首開 260ms 防誤觸，同列連續移動 0ms 瞬切
 * - 支援快捷鍵 `<kbd>` 徽章與選填副說明
 * - 觸控裝置（coarse pointer）不誤觸殘留
 */
export function V2Tooltip({
  label,
  desc,
  shortcut,
  side = "bottom",
  disabled = false,
  delayMs = 260,
  children,
}: V2TooltipProps) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState<{ top: number; left: number; actualSide: TooltipSide }>({
    top: -9999,
    left: -9999,
    actualSide: side,
  });

  const anchorRef = useRef<HTMLElement | null>(null);
  const tipRef = useRef<HTMLDivElement | null>(null);
  const openTimerRef = useRef<number | null>(null);
  const suppressedUntilLeaveRef = useRef(false);

  const clearTimer = () => {
    if (openTimerRef.current !== null) {
      window.clearTimeout(openTimerRef.current);
      openTimerRef.current = null;
    }
  };

  const computePos = useCallback(() => {
    const anchor = anchorRef.current;
    if (!anchor) return;
    const rect = anchor.getBoundingClientRect();
    const tipRect = tipRef.current?.getBoundingClientRect();
    const tw = tipRect?.width ?? 140;
    const th = tipRect?.height ?? 32;
    const gap = 8;
    const pad = 10;

    let actualSide = side;
    if (side === "bottom" && rect.bottom + gap + th > window.innerHeight - pad) {
      actualSide = "top";
    } else if (side === "top" && rect.top - gap - th < pad) {
      actualSide = "bottom";
    } else if (side === "right" && rect.right + gap + tw > window.innerWidth - pad) {
      actualSide = "left";
    } else if (side === "left" && rect.left - gap - tw < pad) {
      actualSide = "right";
    }

    let top = 0;
    let left = 0;
    if (actualSide === "bottom") {
      top = rect.bottom + gap;
      left = rect.left + rect.width / 2 - tw / 2;
    } else if (actualSide === "top") {
      top = rect.top - gap - th;
      left = rect.left + rect.width / 2 - tw / 2;
    } else if (actualSide === "right") {
      top = rect.top + rect.height / 2 - th / 2;
      left = rect.right + gap;
    } else {
      top = rect.top + rect.height / 2 - th / 2;
      left = rect.left - gap - tw;
    }

    left = Math.max(pad, Math.min(window.innerWidth - tw - pad, left));
    top = Math.max(pad, Math.min(window.innerHeight - th - pad, top));
    setCoords({ top, left, actualSide });
  }, [side]);

  const scheduleOpen = useCallback(() => {
    if (disabled || !label || suppressedUntilLeaveRef.current) return;
    if (typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)").matches) {
      return;
    }
    clearTimer();
    const warm = Date.now() - lastClosedAt < WARM_WINDOW_MS;
    const wait = warm ? 0 : delayMs;
    if (wait <= 0) {
      setOpen(true);
    } else {
      openTimerRef.current = window.setTimeout(() => setOpen(true), wait);
    }
  }, [delayMs, disabled, label]);

  const closeNow = useCallback(() => {
    clearTimer();
    setOpen((prev) => {
      if (prev) lastClosedAt = Date.now();
      return false;
    });
  }, []);

  useEffect(() => {
    if (!open) return;
    computePos();
    const raf = requestAnimationFrame(computePos);
    const onScrollOrResize = () => closeNow();
    window.addEventListener("scroll", onScrollOrResize, true);
    window.addEventListener("resize", onScrollOrResize);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("scroll", onScrollOrResize, true);
      window.removeEventListener("resize", onScrollOrResize);
    };
  }, [open, computePos, closeNow]);

  useEffect(() => {
    if (disabled) closeNow();
  }, [disabled, closeNow]);

  useEffect(() => () => clearTimer(), []);

  const childProps = children.props as Record<string, unknown>;
  const existingRef =
    (childProps.ref as React.Ref<HTMLElement> | undefined) ??
    (children as unknown as { ref?: React.Ref<HTMLElement> }).ref;

  const setMergedRef = useCallback(
    (node: HTMLElement | null) => {
      anchorRef.current = node;
      if (typeof existingRef === "function") existingRef(node);
      else if (existingRef && typeof existingRef === "object") {
        (existingRef as React.MutableRefObject<HTMLElement | null>).current = node;
      }
    },
    [existingRef]
  );

  const cloned = React.cloneElement(children, {
    ref: setMergedRef,
    onMouseEnter: (e: React.MouseEvent) => {
      (childProps.onMouseEnter as ((ev: React.MouseEvent) => void) | undefined)?.(e);
      scheduleOpen();
    },
    onMouseLeave: (e: React.MouseEvent) => {
      (childProps.onMouseLeave as ((ev: React.MouseEvent) => void) | undefined)?.(e);
      suppressedUntilLeaveRef.current = false;
      closeNow();
    },
    onFocus: (e: React.FocusEvent) => {
      (childProps.onFocus as ((ev: React.FocusEvent) => void) | undefined)?.(e);
      scheduleOpen();
    },
    onBlur: (e: React.FocusEvent) => {
      (childProps.onBlur as ((ev: React.FocusEvent) => void) | undefined)?.(e);
      suppressedUntilLeaveRef.current = false;
      closeNow();
    },
    onPointerDown: (e: React.PointerEvent) => {
      (childProps.onPointerDown as ((ev: React.PointerEvent) => void) | undefined)?.(e);
      suppressedUntilLeaveRef.current = true;
      closeNow();
    },
  });

  return (
    <>
      {cloned}
      {open &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={tipRef}
            role="tooltip"
            data-side={coords.actualSide}
            className="v2-tooltip-box pointer-events-none fixed z-[160] w-max max-w-[280px] rounded-lg px-2.5 py-1.5 select-none"
            style={{
              top: `${coords.top}px`,
              left: `${coords.left}px`,
              background: "color-mix(in srgb, var(--v2-popover) 96%, #000)",
              border: "1px solid var(--v2-border-strong)",
              boxShadow: "0 10px 28px rgba(0, 0, 0, 0.72)",
              backdropFilter: "blur(16px)",
              WebkitBackdropFilter: "blur(16px)",
            }}
          >
            <div className="flex items-center gap-2">
              <span className="text-t1 font-medium leading-snug text-foreground break-words">
                {label}
              </span>
              {shortcut && (
                <kbd
                  className="v2-num shrink-0 rounded px-1 py-0.5 text-t1 leading-none text-muted-foreground"
                  style={{
                    background: "rgba(255, 255, 255, 0.08)",
                    border: "1px solid rgba(255, 255, 255, 0.12)",
                  }}
                >
                  {shortcut}
                </kbd>
              )}
            </div>
            {desc && (
              <p className="mt-0.5 text-t1 leading-snug text-muted-foreground">
                {desc}
              </p>
            )}
          </div>,
          document.body
        )}
    </>
  );
}

interface V2IconButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  tooltip: string;
  tooltipDesc?: string;
  shortcut?: string;
  tooltipSide?: TooltipSide;
  active?: boolean;
  size?: "sm" | "md";
}

/** 統一 V2 純圖示按鈕：內建 V2Tooltip、aria-label、active 狀態與 hover 微光 */
export const V2IconButton = React.forwardRef<HTMLButtonElement, V2IconButtonProps>(
  function V2IconButton(
    {
      tooltip,
      tooltipDesc,
      shortcut,
      tooltipSide = "bottom",
      active = false,
      size = "md",
      className = "",
      style,
      children,
      ...rest
    },
    ref
  ) {
    const dimCls = size === "sm" ? "size-7 rounded-[7px]" : "size-8 rounded-[9px]";
    return (
      <V2Tooltip
        label={tooltip}
        desc={tooltipDesc}
        shortcut={shortcut}
        side={tooltipSide}
        disabled={active}
      >
        <button
          ref={ref}
          type="button"
          aria-label={rest["aria-label"] ?? tooltip}
          className={`relative grid place-items-center transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed ${dimCls} ${className}`}
          style={{
            border: "1px solid transparent",
            background: active ? "rgba(255, 255, 255, 0.095)" : "transparent",
            boxShadow: active ? "inset 0 1px 0 rgba(255, 255, 255, 0.08)" : undefined,
            color: active ? "var(--v2-accent)" : "var(--v2-muted)",
            ...style,
          }}
          {...rest}
        >
          {children}
        </button>
      </V2Tooltip>
    );
  }
);
