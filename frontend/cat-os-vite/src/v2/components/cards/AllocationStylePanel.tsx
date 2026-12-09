import { useEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { Check, RotateCcw, X } from "lucide-react";
import {
  ALLOCATION_STYLE_PRESETS,
  describeAllocationStyle,
  matchAllocationPreset,
  type AllocationIdleMode,
  type AllocationListStyle,
  type AllocationPresetId,
  type AllocationRingStyle,
  type AllocationStyleConfig,
  type AllocationSummaryBand,
} from "@/v2/lib/allocation-style";
import { usePresence } from "@/v2/hooks/usePresence";

export interface AllocationStylePanelProps {
  open: boolean;
  anchorRef: RefObject<HTMLButtonElement | null>;
  styleCfg: AllocationStyleConfig;
  customized: boolean;
  onApplyPreset: (id: AllocationPresetId) => void;
  onUpdateStyle: (patch: Partial<AllocationStyleConfig>) => void;
  onReset: () => void;
  onClose: () => void;
}

const RING_OPTIONS: ReadonlyArray<{ id: AllocationRingStyle; label: string }> = [
  { id: "chrono", label: "精密錶盤" },
  { id: "dual", label: "雙環同心" },
  { id: "clean", label: "極簡純環" },
];

const LIST_OPTIONS: ReadonlyArray<{ id: AllocationListStyle; label: string }> = [
  { id: "clean", label: "純淨無條" },
  { id: "micro", label: "迷你微條" },
  { id: "hairline", label: "髮絲底軌" },
];

const IDLE_OPTIONS: ReadonlyArray<{ id: AllocationIdleMode; label: string }> = [
  { id: "inline", label: "同列標示" },
  { id: "tray", label: "收至待機列" },
];

const BAND_OPTIONS: ReadonlyArray<{ id: AllocationSummaryBand; label: string }> = [
  { id: "none", label: "圓心切換" },
  { id: "top", label: "頂部 KPI" },
  { id: "footer", label: "底部足列" },
];

export default function AllocationStylePanel({
  open,
  anchorRef,
  styleCfg,
  customized,
  onApplyPreset,
  onUpdateStyle,
  onReset,
  onClose,
}: AllocationStylePanelProps) {
  const { mounted, state: popState } = usePresence(open, 140);
  const [pos, setPos] = useState<{ top: number; left: number; width: number }>({
    top: 0,
    left: 0,
    width: 332,
  });
  const popRef = useRef<HTMLDivElement>(null);

  const activePreset = matchAllocationPreset(styleCfg);
  const activeName = describeAllocationStyle(styleCfg);

  useEffect(() => {
    if (!open) return;
    const updatePos = () => {
      const el = anchorRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const w = Math.min(340, vw - 20);
      const estH = 448;
      let left = rect.right - w;
      if (left < 10) left = 10;
      if (left + w > vw - 10) left = Math.max(10, vw - w - 10);
      let top = rect.bottom + 8;
      if (top + estH > vh - 12 && rect.top - estH - 8 >= 12) {
        top = rect.top - estH - 8;
      } else if (top + estH > vh - 12) {
        top = Math.max(12, vh - estH - 12);
      }
      setPos({ top, left, width: w });
    };
    updatePos();
    window.addEventListener("resize", updatePos);
    window.addEventListener("scroll", updatePos, true);
    return () => {
      window.removeEventListener("resize", updatePos);
      window.removeEventListener("scroll", updatePos, true);
    };
  }, [open, anchorRef]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (popRef.current?.contains(target) || anchorRef.current?.contains(target)) return;
      onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open, anchorRef, onClose]);

  if (!mounted || typeof document === "undefined") return null;

  return createPortal(
    <div
      ref={popRef}
      role="dialog"
      aria-label="甜甜圈樣式設定"
      data-testid="v2-allocation-style-popover"
      data-state={popState}
      data-no-drag
      className="v2-popover-surface fixed z-[130] flex max-h-[82dvh] flex-col overflow-hidden rounded-xl"
      style={{
        top: pos.top,
        left: pos.left,
        width: pos.width,
        background: "var(--v2-popover)",
        border: "1px solid var(--v2-border-strong)",
        boxShadow: "0 18px 48px rgba(0, 0, 0, 0.82)",
        backdropFilter: "blur(24px)",
        WebkitBackdropFilter: "blur(24px)",
      }}
    >
      {/* 頂部標頭 */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-3.5 py-2.5"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-t2 font-semibold text-foreground truncate">甜甜圈樣式</span>
          <span
            className="rounded px-1.5 py-0.5 text-t1 font-medium truncate"
            style={{
              background: "var(--v2-accent-soft)",
              color: "var(--v2-accent)",
            }}
          >
            {activeName}
          </span>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {customized && (
            <button
              type="button"
              data-testid="v2-allocation-style-reset"
              onClick={onReset}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-t1 text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground cursor-pointer"
            >
              <RotateCcw className="size-3" />
              <span>重設</span>
            </button>
          )}
          <button
            type="button"
            aria-label="關閉樣式選單"
            onClick={onClose}
            className="grid size-6 place-items-center rounded-md text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground cursor-pointer"
          >
            <X className="size-3.5" />
          </button>
        </div>
      </div>

      <div className="v2-scroll flex-1 overflow-y-auto px-3 py-2.5 space-y-3">
        {/* 預設與精選混搭 */}
        <div>
          <div className="px-1 pb-1.5 text-t1 font-medium text-muted-foreground">
            快速切換（3 主方案 ＋ 2 混搭推薦）
          </div>
          <div className="space-y-0.5">
            {ALLOCATION_STYLE_PRESETS.map((preset) => {
              const selected = activePreset === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  data-testid={`v2-allocation-preset-${preset.id}`}
                  aria-pressed={selected}
                  onClick={() => onApplyPreset(preset.id)}
                  className="flex w-full items-start justify-between gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer"
                  style={{
                    background: selected ? "rgba(255, 255, 255, 0.075)" : "transparent",
                  }}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="text-t2 font-semibold text-foreground truncate">
                        {preset.name}
                      </span>
                      <span
                        className="rounded px-1.5 py-0.5 text-t1 leading-none shrink-0"
                        style={{
                          background:
                            preset.badge === "混搭"
                              ? "var(--v2-accent-soft)"
                              : "rgba(255, 255, 255, 0.06)",
                          color:
                            preset.badge === "混搭"
                              ? "var(--v2-accent)"
                              : "var(--v2-muted)",
                        }}
                      >
                        {preset.badge}
                      </span>
                    </div>
                    <div className="mt-0.5 text-t1 leading-snug text-muted-foreground">
                      {preset.desc}
                    </div>
                  </div>
                  <span className="mt-0.5 grid size-4 shrink-0 place-items-center">
                    {selected && <Check className="size-3.5" style={{ color: "var(--v2-accent)" }} />}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* 自由混搭 4 軸控制 */}
        <div
          className="pt-2.5 space-y-2.5"
          style={{ borderTop: "1px solid var(--v2-border)" }}
        >
          <div className="px-1 text-t1 font-medium text-muted-foreground">
            自由混搭（可獨立組合）
          </div>

          <StyleAxisRow
            label="圓環外觀"
            testIdPrefix="v2-allocation-ring"
            options={RING_OPTIONS}
            value={styleCfg.ringStyle}
            onChange={(ringStyle) => onUpdateStyle({ ringStyle })}
          />
          <StyleAxisRow
            label="右側比例條"
            testIdPrefix="v2-allocation-list"
            options={LIST_OPTIONS}
            value={styleCfg.listStyle}
            onChange={(listStyle) => onUpdateStyle({ listStyle })}
          />
          <StyleAxisRow
            label="無持倉策略"
            testIdPrefix="v2-allocation-idle"
            options={IDLE_OPTIONS}
            value={styleCfg.idleMode}
            onChange={(idleMode) => onUpdateStyle({ idleMode })}
          />
          <StyleAxisRow
            label="風險總覽帶"
            testIdPrefix="v2-allocation-band"
            options={BAND_OPTIONS}
            value={styleCfg.summaryBand}
            onChange={(summaryBand) => onUpdateStyle({ summaryBand })}
          />
        </div>
      </div>
    </div>,
    document.body
  );
}

function StyleAxisRow<T extends string>({
  label,
  testIdPrefix,
  options,
  value,
  onChange,
}: {
  label: string;
  testIdPrefix: string;
  options: ReadonlyArray<{ id: T; label: string }>;
  value: T;
  onChange: (next: T) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-2 px-1">
      <span className="text-t1 text-muted-foreground shrink-0">{label}</span>
      <div className="v2-seg" role="group" aria-label={label}>
        {options.map((opt) => {
          const on = value === opt.id;
          return (
            <button
              key={opt.id}
              type="button"
              data-testid={`${testIdPrefix}-${opt.id}`}
              aria-pressed={on}
              data-active={on}
              onClick={() => onChange(opt.id)}
              className="v2-seg-btn"
            >
              {opt.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}
