import React, { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";
import { usePresence } from "@/v2/hooks/usePresence";

export interface V2SelectOption<T extends string | number = string> {
  value: T;
  label: string;
  desc?: string;
  badge?: string;
  disabled?: boolean;
}

export interface V2SelectProps<T extends string | number = string> {
  value: T;
  onChange: (value: T) => void;
  options: ReadonlyArray<V2SelectOption<T>>;
  id?: string;
  "aria-label"?: string;
  placeholder?: string;
  disabled?: boolean;
  size?: "sm" | "md" | "lg";
  mono?: boolean;
  align?: "left" | "right";
  menuMinWidth?: number;
  className?: string;
}

interface MenuCoords {
  top: number;
  left: number;
  width: number;
  maxHeight: number;
  placement: "bottom" | "top";
}

/**
 * V2 統一玻璃下拉選單（全面取代系統原生 <select>）
 * - Portal 掛載（z-[130]），絕不被卡片 overflow-hidden 或抽屜裁切
 * - 上下碰撞自動翻轉、鍵盤導覽（↑↓ / Home / End / Enter / Esc）
 * - Esc 只關選單並攔截冒泡，不誤關外層 Dialog / Drawer
 * - 幾何對齊 9px 外框 ＋ 7px 選中塊，手機維持 16px 字級防 iOS 自動放大
 */
export function V2Select<T extends string | number = string>({
  value,
  onChange,
  options,
  id,
  "aria-label": ariaLabel,
  placeholder = "請選擇",
  disabled = false,
  size = "md",
  mono = false,
  align = "left",
  menuMinWidth = 0,
  className,
}: V2SelectProps<T>) {
  const [open, setOpen] = useState(false);
  const { mounted, state } = usePresence(open, 140);
  const [highlightedIdx, setHighlightedIdx] = useState(-1);
  const [coords, setCoords] = useState<MenuCoords>({
    top: -9999,
    left: -9999,
    width: 160,
    maxHeight: 260,
    placement: "bottom",
  });

  const listboxId = useId();
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const selectedIndex = useMemo(
    () => options.findIndex((o) => o.value === value),
    [options, value],
  );
  const selectedOption = selectedIndex >= 0 ? options[selectedIndex] : undefined;

  const findEnabledIndex = useCallback(
    (start: number, step: 1 | -1) => {
      if (options.length === 0) return -1;
      for (let i = 0; i < options.length; i += 1) {
        const idx = (start + i * step + options.length) % options.length;
        if (!options[idx]?.disabled) return idx;
      }
      return -1;
    },
    [options],
  );

  const computePos = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();

    // 若觸發鈕已捲出可視範圍，自動收起
    if (rect.bottom < 0 || rect.top > window.innerHeight) {
      setOpen(false);
      return;
    }

    const pad = 10;
    const gap = 6;
    const maxViewportW = window.innerWidth - pad * 2;
    const width = Math.min(maxViewportW, Math.max(rect.width, menuMinWidth));
    const spaceBelow = Math.max(0, window.innerHeight - rect.bottom - pad - gap);
    const spaceAbove = Math.max(0, rect.top - pad - gap);

    const estimatedMenuH = Math.min(280, options.length * 36 + 12);
    const placement: "bottom" | "top" =
      spaceBelow >= Math.min(estimatedMenuH, 160) || spaceBelow >= spaceAbove ? "bottom" : "top";
    const availableH = placement === "bottom" ? spaceBelow : spaceAbove;
    const maxHeight = Math.max(120, Math.min(280, availableH));

    let left = align === "right" ? rect.right - width : rect.left;
    left = Math.max(pad, Math.min(window.innerWidth - width - pad, left));

    const actualMenuH = Math.min(maxHeight, menuRef.current?.scrollHeight ?? estimatedMenuH);
    const top =
      placement === "bottom"
        ? rect.bottom + gap
        : Math.max(pad, rect.top - gap - actualMenuH);

    setCoords({ top, left, width, maxHeight, placement });
  }, [align, menuMinWidth, options.length]);

  const openMenu = useCallback(
    (preferredIdx?: number) => {
      if (disabled || options.length === 0) return;
      const start =
        preferredIdx !== undefined
          ? preferredIdx
          : selectedIndex >= 0 && !options[selectedIndex]?.disabled
            ? selectedIndex
            : findEnabledIndex(0, 1);
      setHighlightedIdx(start);
      setOpen(true);
    },
    [disabled, findEnabledIndex, options, selectedIndex],
  );

  const closeMenu = useCallback((returnFocus = false) => {
    setOpen(false);
    if (returnFocus) {
      requestAnimationFrame(() => triggerRef.current?.focus());
    }
  }, []);

  const commitOption = useCallback(
    (opt: V2SelectOption<T> | undefined) => {
      if (!opt || opt.disabled) return;
      if (opt.value !== value) {
        onChange(opt.value);
      }
      closeMenu(true);
    },
    [closeMenu, onChange, value],
  );

  useLayoutEffect(() => {
    if (!mounted) return;
    computePos();
    const raf = requestAnimationFrame(computePos);
    return () => cancelAnimationFrame(raf);
  }, [mounted, computePos]);

  // 捲動高亮項進視野
  useEffect(() => {
    if (!open || highlightedIdx < 0) return;
    const el = menuRef.current?.querySelector<HTMLElement>(`[data-opt-idx="${highlightedIdx}"]`);
    el?.scrollIntoView({ block: "nearest" });
  }, [open, highlightedIdx]);

  // 點空白處關閉、鍵盤導覽、視窗重算定位
  useEffect(() => {
    if (!open) return;

    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      closeMenu(false);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeMenu(true);
        return;
      }
      if (e.key === "Tab") {
        closeMenu(false);
        return;
      }
      if (e.key === "ArrowDown") {
        e.preventDefault();
        e.stopPropagation();
        setHighlightedIdx((prev) => findEnabledIndex(prev < 0 ? 0 : prev + 1, 1));
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        e.stopPropagation();
        setHighlightedIdx((prev) =>
          findEnabledIndex(prev < 0 ? options.length - 1 : prev - 1, -1),
        );
        return;
      }
      if (e.key === "Home") {
        e.preventDefault();
        e.stopPropagation();
        setHighlightedIdx(findEnabledIndex(0, 1));
        return;
      }
      if (e.key === "End") {
        e.preventDefault();
        e.stopPropagation();
        setHighlightedIdx(findEnabledIndex(options.length - 1, -1));
        return;
      }
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        e.stopPropagation();
        if (highlightedIdx >= 0) commitOption(options[highlightedIdx]);
      }
    };

    const onScroll = (e: Event) => {
      const target = e.target as Node | null;
      if (target && menuRef.current?.contains(target)) return;
      computePos();
    };

    window.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("resize", computePos);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("resize", computePos);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, closeMenu, commitOption, computePos, findEnabledIndex, highlightedIdx, options]);

  const onTriggerKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (open) return;
    if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      openMenu();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      openMenu(findEnabledIndex(options.length - 1, -1));
    }
  };

  const sizeCls =
    size === "lg"
      ? "min-h-[44px] px-3 text-base sm:text-sm"
      : size === "sm"
        ? "h-8 px-2.5 text-t2"
        : "h-9 px-3 text-base md:text-xs";

  return (
    <>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        role="combobox"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={mounted ? listboxId : undefined}
        disabled={disabled}
        onClick={() => (open ? closeMenu(false) : openMenu())}
        onKeyDown={onTriggerKeyDown}
        className={cn(
          "group inline-flex items-center justify-between gap-2 rounded-[9px] border text-left text-foreground transition-colors outline-none cursor-pointer disabled:cursor-not-allowed disabled:opacity-45",
          sizeCls,
          mono && "font-mono",
          open
            ? "border-primary/65 bg-white/[0.06]"
            : "border-white/[0.11] bg-white/[0.03] hover:border-white/[0.2] hover:bg-white/[0.05]",
          className,
        )}
      >
        <span className={cn("min-w-0 flex-1 truncate", !selectedOption && "text-muted-foreground")}>
          {selectedOption ? selectedOption.label : placeholder}
        </span>
        <ChevronDown
          className={cn(
            "size-3.5 shrink-0 text-muted-foreground transition-transform duration-150",
            open && "rotate-180 text-primary",
          )}
        />
      </button>

      {mounted &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            id={listboxId}
            role="listbox"
            aria-label={ariaLabel}
            data-state={state}
            data-placement={coords.placement}
            onClick={(e) => e.stopPropagation()}
            onMouseDown={(e) => e.stopPropagation()}
            style={{
              top: `${coords.top}px`,
              left: `${coords.left}px`,
              width: `${coords.width}px`,
              maxHeight: `${coords.maxHeight}px`,
              background: "color-mix(in srgb, var(--v2-popover, #111114) 96%, #000)",
              border: "1px solid var(--v2-border-strong, rgba(255, 255, 255, 0.14))",
              boxShadow: "0 18px 48px rgba(0, 0, 0, 0.8)",
              backdropFilter: "blur(24px)",
              WebkitBackdropFilter: "blur(24px)",
              transformOrigin: coords.placement === "bottom" ? "top center" : "bottom center",
            }}
            className={cn(
              "v2-scroll fixed z-[130] overflow-y-auto overscroll-contain rounded-xl p-1 transition-[opacity,transform] duration-150 ease-out",
              state === "open"
                ? "opacity-100 translate-y-0 scale-100"
                : coords.placement === "bottom"
                  ? "opacity-0 -translate-y-1 scale-[0.985] pointer-events-none"
                  : "opacity-0 translate-y-1 scale-[0.985] pointer-events-none",
            )}
          >
            {options.map((opt, idx) => {
              const isSelected = opt.value === value;
              const isHighlighted = idx === highlightedIdx;
              return (
                <button
                  key={String(opt.value)}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  disabled={opt.disabled}
                  data-opt-idx={idx}
                  onMouseEnter={() => {
                    if (!opt.disabled) setHighlightedIdx(idx);
                  }}
                  onClick={() => commitOption(opt)}
                  className={cn(
                    "flex w-full items-center justify-between gap-2 rounded-[7px] px-2.5 py-2 text-left transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-40",
                    size === "lg" ? "min-h-[40px] text-sm" : "text-t2",
                    mono && "font-mono",
                    isHighlighted
                      ? "bg-white/[0.08] text-foreground"
                      : isSelected
                        ? "bg-white/[0.045] text-foreground"
                        : "text-foreground/85 hover:bg-white/[0.06]",
                  )}
                >
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <span className={cn("truncate", isSelected && "font-medium text-foreground")}>
                        {opt.label}
                      </span>
                      {opt.badge && (
                        <span className="shrink-0 rounded px-1.5 py-0.5 text-t1 font-medium bg-up/15 text-up">
                          {opt.badge}
                        </span>
                      )}
                    </span>
                    {opt.desc && (
                      <span className="mt-0.5 block truncate text-t1 text-muted-foreground">
                        {opt.desc}
                      </span>
                    )}
                  </span>
                  <Check
                    className={cn(
                      "size-3.5 shrink-0 transition-opacity",
                      isSelected ? "opacity-100 text-primary" : "opacity-0",
                    )}
                  />
                </button>
              );
            })}
          </div>,
          document.body,
        )}
    </>
  );
}
