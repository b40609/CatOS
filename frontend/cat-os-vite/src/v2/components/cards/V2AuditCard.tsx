import { UnifiedIncidentActivityCard } from "@/components/catos/unified-incident-activity-card";

/**
 * 需求 6：截圖原封不動保留之元件
 * 直接掛載既有 UnifiedIncidentActivityCard（搭配 incident-feed.css），不修改其時間軸、標籤與展開結構。
 */
export function V2AuditCard() {
  return (
    <div className="v2-audit-preserve">
      <UnifiedIncidentActivityCard className="border-0 bg-transparent shadow-none" />
    </div>
  );
}
