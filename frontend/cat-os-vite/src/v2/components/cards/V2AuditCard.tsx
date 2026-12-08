import { lazy, Suspense } from "react";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { PortfolioActivityCard } from "@/components/catos/portfolio-activity-card";

// 僅於本機模擬（無 PortfolioDashboard）時按需載入 local-sim 事件卡，避免將舊事件流水與訊號適配器打包進首屏
const LazyUnifiedIncidentActivityCard = lazy(() =>
  import("@/components/catos/unified-incident-activity-card").then((m) => ({
    default: m.UnifiedIncidentActivityCard,
  })),
);

/**
 * 需求 6：系統事件日誌卡片
 * - 總覽（PortfolioDashboardProvider 內）直連四大策略時間軸帳本 PortfolioActivityCard（零載入舊 local-sim 分支）
 * - 本機模擬模式按需懶載入既有 UnifiedIncidentActivityCard，維持完全一致之時間軸與展開結構
 */
export function V2AuditCard() {
  const pf = usePortfolioDashboard();
  return (
    <div className="v2-audit-preserve">
      {pf ? (
        <PortfolioActivityCard pf={pf} className="border-0 bg-transparent shadow-none" />
      ) : (
        <Suspense fallback={null}>
          <LazyUnifiedIncidentActivityCard className="border-0 bg-transparent shadow-none" />
        </Suspense>
      )}
    </div>
  );
}
