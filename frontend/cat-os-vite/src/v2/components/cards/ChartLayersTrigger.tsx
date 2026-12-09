import { lazy, Suspense, useState } from "react";
import { Layers } from "lucide-react";
import type { StrategyInstance } from "@/adapters/strategy-instances-adapter";
import type { OverlaySymbolItem } from "@/v2/lib/overlay-palette";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

export interface ChartLayerFlags {
  showRiskLines: boolean;
  showDrawdown: boolean;
  showHwm: boolean;
  showFills: boolean;
  showAlpha: boolean;
  logScale: boolean;
}

export interface ChartLayersTriggerProps {
  overlays: OverlaySymbolItem[];
  onToggleOverlay: (instId: string, base: string) => void;
  instances: StrategyInstance[];
  strategyOverlays: string[];
  focusedStrategyId: string | null;
  onToggleStrategyOverlay: (sid: string) => void;
  onFocusStrategy: (sid: string | null) => void;
  flags: ChartLayerFlags;
  onUpdateFlags: (patch: Partial<ChartLayerFlags>) => void;
  onResetAll: () => void;
  activeCount: number;
  isPortfolio?: boolean;
}

let popoverPreloadPromise: Promise<typeof import("./ChartLayersPopover")> | null = null;
function preloadChartLayersPopover() {
  if (!popoverPreloadPromise) {
    popoverPreloadPromise = import("./ChartLayersPopover");
  }
  return popoverPreloadPromise;
}

const LazyChartLayersPopover = lazy(() =>
  preloadChartLayersPopover().then((m) => ({ default: m.ChartLayersPopover })),
);

/**
 * 帳戶權益卡「圖層設定」輕量觸發外殼：
 * - 首屏僅渲染 26x26 觸發鈕，將 37 KB 之搜尋＋四分頁浮層拆離首屏 main bundle
 * - 滑鼠移入或鍵盤聚焦即預載 chunk，首次點擊無縫展開完整 ChartLayersPopover
 */
export function ChartLayersTrigger(props: ChartLayersTriggerProps) {
  const [activated, setActivated] = useState(false);
  const { activeCount } = props;

  const triggerButton = (
    <div className="inline-flex items-center" data-no-drag>
      <V2Tooltip
        label={activeCount > 0 ? `圖層設定（已啟用 ${activeCount}）` : "圖層設定"}
        desc="疊加市場幣種、Bot 曲線、風控線與回撤副圖"
        side="bottom"
      >
        <button
          type="button"
          onPointerEnter={() => {
            void preloadChartLayersPopover();
          }}
          onFocus={() => {
            void preloadChartLayersPopover();
          }}
          onClick={() => setActivated(true)}
          aria-expanded={false}
          aria-haspopup="dialog"
          aria-label="開啟圖表圖層與疊加選單"
          className="grid size-[26px] shrink-0 place-items-center rounded-[9px] transition-colors hover:bg-white/[0.06] hover:text-foreground focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] cursor-pointer"
          style={{
            border:
              activeCount > 0
                ? "1px solid rgba(255, 255, 255, 0.09)"
                : "1px solid rgba(255, 255, 255, 0.055)",
            background:
              activeCount > 0 ? "rgba(255, 255, 255, 0.035)" : "rgba(255, 255, 255, 0.028)",
            color: activeCount > 0 ? "var(--v2-accent)" : "var(--v2-muted)",
          }}
        >
          <Layers className="size-3.5" />
        </button>
      </V2Tooltip>
    </div>
  );

  if (!activated) return triggerButton;

  return (
    <Suspense fallback={triggerButton}>
      <LazyChartLayersPopover {...props} defaultOpen />
    </Suspense>
  );
}
