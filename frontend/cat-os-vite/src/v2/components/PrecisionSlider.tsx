import React, { useRef, useState, useCallback } from "react";
import { V2Tooltip } from "./V2Tooltip";

interface PrecisionSliderProps {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  defaultValue?: number;
  formatValue?: (val: number) => string;
  /** 可選漸層背景（例如色相軌道或飽和度軌道） */
  trackBackground?: string;
  /** 可選刻線位置（原始數值陣列） */
  ticks?: number[];
  onChange: (val: number) => void;
  /** 拖曳狀態回呼（供置中設定視窗進入透視預覽） */
  onDragStateChange?: (dragging: boolean) => void;
  hint?: string;
}

export function PrecisionSlider({
  label,
  value,
  min,
  max,
  step = 1,
  defaultValue,
  formatValue,
  trackBackground,
  ticks,
  onChange,
  onDragStateChange,
  hint,
}: PrecisionSliderProps) {
  const railRef = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState(false);

  const clampAndStep = useCallback(
    (raw: number) => {
      const clamped = Math.max(min, Math.min(max, raw));
      const stepped = Math.round((clamped - min) / step) * step + min;
      const decimals = step < 1 ? String(step).split(".")[1]?.length ?? 2 : 0;
      return Number(Math.max(min, Math.min(max, stepped)).toFixed(decimals));
    },
    [min, max, step]
  );

  const valueFromClientX = useCallback(
    (clientX: number) => {
      const el = railRef.current;
      if (!el) return value;
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0) return value;
      const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
      return clampAndStep(min + ratio * (max - min));
    },
    [clampAndStep, max, min, value]
  );

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragging(true);
    onDragStateChange?.(true);
    onChange(valueFromClientX(e.clientX));
  };

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    onChange(valueFromClientX(e.clientX));
  };

  const onPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    setDragging(false);
    onDragStateChange?.(false);
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {}
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const mult = e.shiftKey ? 5 : 1;
    if (e.key === "ArrowRight" || e.key === "ArrowUp") {
      e.preventDefault();
      onChange(clampAndStep(value + step * mult));
    } else if (e.key === "ArrowLeft" || e.key === "ArrowDown") {
      e.preventDefault();
      onChange(clampAndStep(value - step * mult));
    } else if (e.key === "Home") {
      e.preventDefault();
      onChange(min);
    } else if (e.key === "End") {
      e.preventDefault();
      onChange(max);
    }
  };

  const handleReset = () => {
    if (defaultValue !== undefined) onChange(defaultValue);
  };

  const pct = max > min ? ((value - min) / (max - min)) * 100 : 0;
  const display = formatValue ? formatValue(value) : String(value);
  const isModified = defaultValue !== undefined && Math.abs(value - defaultValue) > 1e-6;

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-t2 font-medium text-foreground/90">{label}</span>
        <V2Tooltip
          label={isModified ? "點一下還原預設" : "雙擊滑桿可還原預設"}
          disabled={defaultValue === undefined}
          side="top"
        >
          <button
            type="button"
            onDoubleClick={handleReset}
            onClick={isModified ? handleReset : undefined}
            className="v2-num text-t1 px-1.5 py-0.5 rounded transition-colors cursor-pointer"
            style={{
              color: isModified ? "var(--v2-accent)" : "var(--v2-muted)",
              background: isModified ? "var(--v2-accent-soft)" : "transparent",
            }}
          >
            {display}
          </button>
        </V2Tooltip>
      </div>

      <div
        ref={railRef}
        role="slider"
        tabIndex={0}
        aria-label={label}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={value}
        aria-valuetext={display}
        data-dragging={dragging ? "true" : "false"}
        className="v2-slider-track"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onDoubleClick={handleReset}
        onKeyDown={onKeyDown}
      >
        <div
          className="v2-slider-rail"
          style={trackBackground ? { background: trackBackground, height: "5px" } : undefined}
        >
          {!trackBackground && <div className="v2-slider-fill" style={{ width: `${pct}%` }} />}
          {ticks?.map((t) => {
            const tp = max > min ? ((t - min) / (max - min)) * 100 : 0;
            return <span key={t} className="v2-slider-tick" style={{ left: `${tp}%` }} />;
          })}
          <div className="v2-slider-thumb" style={{ left: `${pct}%` }} />
        </div>
      </div>

      {hint && <p className="text-t1 text-muted-foreground leading-snug">{hint}</p>}
    </div>
  );
}
