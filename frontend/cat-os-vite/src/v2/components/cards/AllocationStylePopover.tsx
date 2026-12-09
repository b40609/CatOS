import { lazy, Suspense, useCallback, useRef, useState } from "react";
import { SlidersHorizontal } from "lucide-react";
import {
  describeActiveView,
  isDefaultAllocationStyle,
  type AllocationDimension,
  type AllocationStyleConfig,
  type AllocationViewMode,
} from "@/v2/lib/allocation-style";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

const LazyAllocationStylePanel = lazy(() => import("./AllocationStylePanel"));

interface AllocationStylePopoverProps {
  dim: AllocationDimension;
  styleCfg: AllocationStyleConfig;
  onSelectView: (dim: AllocationDimension, view: AllocationViewMode) => void;
  onUpdateStyle: (patch: Partial<AllocationStyleConfig>) => void;
  onReset: () => void;
  isZh?: boolean;
  /** 窄卡模式：自動收斂為 26×26 純圖示鈕避免擠壓標題 */
  compact?: boolean;
}

/**
 * 曝險與配置視圖與雙環樣式觸發器（彈出面板按需 lazy 載入，零首屏 JS 負擔）
 */
export function AllocationStylePopover({
  dim,
  styleCfg,
  onSelectView,
  onUpdateStyle,
  onReset,
  isZh = true,
  compact = false,
}: AllocationStylePopoverProps) {
  const [open, setOpen] = useState(false);
  const [everOpened, setEverOpened] = useState(false);
  const btnRef = useRef<HTMLButtonElement>(null);

  const activeName = describeActiveView(styleCfg, dim);
  const customized = !isDefaultAllocationStyle(styleCfg);

  const handleToggle = useCallback(() => {
    setEverOpened(true);
    setOpen((v) => !v);
  }, []);

  const handleClose = useCallback(() => setOpen(false), []);

  return (
    <>
      <V2Tooltip
        label={isZh ? "切換圖表視圖與雙環結構" : "Switch Chart View & Ring Style"}
        desc={activeName}
        side="bottom"
        disabled={open}
      >
        <button
          ref={btnRef}
          type="button"
          data-no-drag
          data-testid="v2-allocation-style-trigger"
          aria-label={isZh ? "切換圖表視圖與雙環結構" : "Allocation view options"}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={handleToggle}
          className={`touch-hit inline-flex h-[26px] items-center justify-center gap-1 rounded-[9px] text-t1 font-medium transition-colors cursor-pointer shrink-0 focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] ${
            compact ? "w-[26px] px-0" : "px-2"
          }`}
          style={{
            background: open
              ? "rgba(255, 255, 255, 0.1)"
              : customized
              ? "var(--v2-accent-soft)"
              : "rgba(255, 255, 255, 0.032)",
            border: `1px solid ${
              open
                ? "var(--v2-border-strong)"
                : customized
                ? "var(--v2-accent-ring)"
                : "var(--v2-border)"
            }`,
            color: open || customized ? "var(--v2-accent)" : "var(--v2-muted)",
          }}
        >
          <SlidersHorizontal className="size-3.5 shrink-0" />
          {!compact && <span className="hidden sm:inline">{isZh ? "視圖" : "View"}</span>}
        </button>
      </V2Tooltip>

      {everOpened && (
        <Suspense fallback={null}>
          <LazyAllocationStylePanel
            open={open}
            anchorRef={btnRef}
            dim={dim}
            styleCfg={styleCfg}
            customized={customized}
            onSelectView={onSelectView}
            onUpdateStyle={onUpdateStyle}
            onReset={onReset}
            onClose={handleClose}
          />
        </Suspense>
      )}
    </>
  );
}
