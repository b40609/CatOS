import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, ChevronRight, RotateCcw, X } from "lucide-react";
import {
  ALLOCATION_DUAL_OPTIONS,
  ALLOCATION_VIEW_META,
  DIMENSION_ALLOWED_VIEWS,
  describeActiveView,
  getViewForDimension,
  type AllocationDimension,
  type AllocationIdleMode,
  type AllocationListStyle,
  type AllocationStyleConfig,
  type AllocationSummaryBand,
  type AllocationViewMode,
} from "@/v2/lib/allocation-style";
import { usePresence } from "@/v2/hooks/usePresence";

export interface AllocationStylePanelProps {
  open: boolean;
  anchorRef: RefObject<HTMLButtonElement | null>;
  dim: AllocationDimension;
  styleCfg: AllocationStyleConfig;
  customized: boolean;
  onSelectView: (dim: AllocationDimension, view: AllocationViewMode) => void;
  onUpdateStyle: (patch: Partial<AllocationStyleConfig>) => void;
  onReset: () => void;
  onClose: () => void;
}

const DIM_LABEL: Record<AllocationDimension, string> = {
  coin: "幣種",
  bot: "Bot",
  direction: "多空",
  matrix: "矩陣",
};

const LIST_OPTIONS: ReadonlyArray<{ id: AllocationListStyle; label: string }> = [
  { id: "hairline", label: "髮絲底軌" },
  { id: "clean", label: "純淨無條" },
  { id: "micro", label: "迷你微條" },
];

const IDLE_OPTIONS: ReadonlyArray<{ id: AllocationIdleMode; label: string }> = [
  { id: "tray", label: "收至待機列" },
  { id: "inline", label: "同列標示" },
];

const BAND_OPTIONS: ReadonlyArray<{ id: AllocationSummaryBand; label: string }> = [
  { id: "footer", label: "卡片下" },
  { id: "top", label: "卡片上" },
  { id: "none", label: "隱藏" },
];

export default function AllocationStylePanel({
  open,
  anchorRef,
  dim,
  styleCfg,
  customized,
  onSelectView,
  onUpdateStyle,
  onReset,
  onClose,
}: AllocationStylePanelProps) {
  const { mounted, state: popState } = usePresence(open, 140);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [pos, setPos] = useState<{ top?: number; bottom?: number; left: number; width: number; isMobileSheet: boolean } | null>(null);
  const popRef = useRef<HTMLDivElement>(null);

  const allowedViews = DIMENSION_ALLOWED_VIEWS[dim];
  const activeView = getViewForDimension(styleCfg, dim);
  const activeName = describeActiveView(styleCfg, dim);
  const showDualPicker = activeView === "dual" && dim !== "direction";

  const useSafeLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;
  useSafeLayoutEffect(() => {
    if (!open) return;
    const updatePos = () => {
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      // 手機寬度統一改為貼底安全浮層，絕不因捲動區座標落差而飛往左上角 (0, 0) 遮蓋頂欄
      if (vw < 768) {
        setPos({
          bottom: 68,
          left: 10,
          width: vw - 20,
          isMobileSheet: true,
        });
        return;
      }
      const el = anchorRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const w = Math.min(324, vw - 20);
      const estH = showAdvanced ? 460 : showDualPicker ? 420 : 340;
      let left = rect.right - w;
      if (left < 10) left = 10;
      if (left + w > vw - 10) left = Math.max(10, vw - w - 10);
      let top = rect.bottom + 8;
      if (top + estH > vh - 12 && rect.top - estH - 8 >= 12) {
        top = rect.top - estH - 8;
      } else if (top + estH > vh - 12) {
        top = Math.max(12, vh - estH - 12);
      }
      setPos({ top, left, width: w, isMobileSheet: false });
    };
    updatePos();
    window.addEventListener("resize", updatePos);
    window.addEventListener("scroll", updatePos, true);
    return () => {
      window.removeEventListener("resize", updatePos);
      window.removeEventListener("scroll", updatePos, true);
    };
  }, [open, anchorRef, showAdvanced, showDualPicker]);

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

  if (!mounted || !pos || typeof document === "undefined") return null;

  return createPortal(
    <div
      ref={popRef}
      role="dialog"
      aria-label="曝險卡片視圖設定"
      data-testid="v2-allocation-style-popover"
      data-state={popState}
      data-no-drag
      className="v2-popover-surface fixed z-[130] flex max-h-[76dvh] flex-col overflow-hidden rounded-xl"
      style={{
        top: pos.isMobileSheet ? undefined : pos.top,
        bottom: pos.isMobileSheet ? `calc(${pos.bottom ?? 68}px + var(--safe-bottom))` : undefined,
        left: pos.left,
        width: pos.width,
        background: "var(--v2-popover)",
        border: "1px solid var(--v2-border-strong)",
        boxShadow: "0 18px 48px rgba(0, 0, 0, 0.85)",
        backdropFilter: "blur(24px)",
        WebkitBackdropFilter: "blur(24px)",
      }}
    >
      {/* 頂部標頭 */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-3.5 py-2.5"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-baseline gap-2 min-w-0">
          <span className="text-t2 font-semibold text-foreground shrink-0">
            {DIM_LABEL[dim]}視圖
          </span>
          <span className="text-t1 truncate" style={{ color: "var(--v2-accent)" }}>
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
            aria-label="關閉視圖選單"
            onClick={onClose}
            className="grid size-6 place-items-center rounded-md text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground cursor-pointer"
          >
            <X className="size-3.5" />
          </button>
        </div>
      </div>

      <div className="v2-scroll flex-1 overflow-y-auto px-3 py-2.5 space-y-2.5">
        {/* 1. 當前分頁語意視圖清單 */}
        <div>
          <div className="px-1 pb-1 text-t1 font-medium text-muted-foreground">
            圖表視圖（各分頁獨立記憶）
          </div>
          <div className="space-y-0.5">
            {allowedViews.map((viewId) => {
              const meta = ALLOCATION_VIEW_META[viewId];
              const selected = activeView === viewId;
              const label =
                viewId === "bullet" && dim === "bot" ? "額度子彈列" : meta.label;
              const desc =
                viewId === "bullet" && dim === "bot"
                  ? "靶線＝100% 策略核定額度（配比 × 槓桿）"
                  : viewId === "treemap" && dim === "bot"
                  ? "大格為 Bot，內部依實際持倉幣種巢狀切分"
                  : meta.desc;
              return (
                <button
                  key={viewId}
                  type="button"
                  data-testid={`v2-allocation-view-${viewId}`}
                  aria-pressed={selected}
                  onClick={() => onSelectView(dim, viewId)}
                  className="flex w-full items-start justify-between gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-white/[0.04] cursor-pointer"
                  style={{
                    background: selected ? "rgba(255, 255, 255, 0.07)" : "transparent",
                  }}
                >
                  <div className="min-w-0 flex-1">
                    <div className="text-t2 font-semibold text-foreground">{label}</div>
                    <div className="mt-0.5 text-t1 leading-snug text-muted-foreground">
                      {desc}
                    </div>
                  </div>
                  <span className="mt-0.5 grid size-4 shrink-0 place-items-center">
                    {selected && (
                      <Check className="size-3.5" style={{ color: "var(--v2-accent)" }} />
                    )}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* 2. 摘要建築列位置（直接暴露於頂層，便於即時切換比較「卡片下」與「卡片上」） */}
        <div
          className="pt-2.5 space-y-1.5"
          style={{ borderTop: "1px solid var(--v2-border)" }}
        >
          <StyleAxisRow
            label="摘要位置"
            testIdPrefix="v2-allocation-band"
            options={BAND_OPTIONS}
            value={styleCfg.summaryBand}
            onChange={(summaryBand) => onUpdateStyle({ summaryBand })}
          />
          <div className="px-1 text-t1 leading-snug text-muted-foreground/85">
            卡片下：大主圖＋貼底 3 欄建築底座；卡片上：頂部 3 欄＋底線封口
          </div>
        </div>

        {/* 3. 雙環結構（僅於選中雙環視圖時展開） */}
        {showDualPicker && (
          <div
            className="pt-2.5 space-y-1"
            style={{ borderTop: "1px solid var(--v2-border)" }}
          >
            <div className="px-1 pb-0.5 text-t1 font-medium text-muted-foreground">
              雙環結構（Unovis / AG Charts / ECharts 實證）
            </div>
            {ALLOCATION_DUAL_OPTIONS.map((opt) => {
              const selected = styleCfg.dualVariant === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  data-testid={`v2-allocation-dual-${opt.id}`}
                  aria-pressed={selected}
                  onClick={() => onUpdateStyle({ dualVariant: opt.id })}
                  className="flex w-full items-start justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-white/[0.04] cursor-pointer"
                  style={{
                    background: selected ? "rgba(255, 255, 255, 0.065)" : "transparent",
                  }}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline gap-1.5">
                      <span
                        className="v2-num text-t1 font-semibold"
                        style={{ color: "var(--v2-accent)" }}
                      >
                        {opt.code}
                      </span>
                      <span className="text-t2 font-semibold text-foreground">{opt.label}</span>
                    </div>
                    <div className="mt-0.5 text-t1 leading-snug text-muted-foreground">
                      {opt.desc}
                    </div>
                  </div>
                  <span className="mt-0.5 grid size-4 shrink-0 place-items-center">
                    {selected && (
                      <Check className="size-3.5" style={{ color: "var(--v2-accent)" }} />
                    )}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {/* 4. 進階骨架微調（預設收合：髮絲底軌＋無持倉收至待機列） */}
        <div
          className="pt-2"
          style={{ borderTop: "1px solid var(--v2-border)" }}
        >
          <button
            type="button"
            data-testid="v2-allocation-advanced-toggle"
            aria-expanded={showAdvanced}
            onClick={() => setShowAdvanced((v) => !v)}
            className="flex w-full items-center justify-between rounded-md px-1 py-1 text-t1 font-medium text-muted-foreground transition-colors hover:text-foreground cursor-pointer"
          >
            <span>細項微調（髮絲底軌 · 待機列）</span>
            {showAdvanced ? (
              <ChevronDown className="size-3.5 shrink-0" />
            ) : (
              <ChevronRight className="size-3.5 shrink-0" />
            )}
          </button>

          {showAdvanced && (
            <div className="mt-2 space-y-2">
              <StyleAxisRow
                label="雙環列表軌"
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
            </div>
          )}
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
