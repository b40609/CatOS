import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface V2CardHeaderProps {
  /** 卡片主標題（統一呈現為 <h3> text-t4，且最小寬度 4.5em 防止極窄拖曳時蒸發） */
  title: ReactNode;
  /** 可選副標或狀態微標（緊湊窄卡時可由呼叫端控制隱藏） */
  subtitle?: ReactNode;
  /** 主標左側或副標後方的額外輕量元素（例如返回全帳戶鈕、斷線徽章） */
  leftExtra?: ReactNode;
  /** 右側控制區（統一放 .v2-seg 分段軌道與 h-[26px] rounded-[9px] 工具鈕，自動加 data-no-drag） */
  right?: ReactNode;
  /** 高度緊湊態（由卡片高度判定，切換為 h-[36px] px-4） */
  compact?: boolean;
  /** 單純純標題標頭（無右側控制項時設 true，於 3A 多頁籤折疊時整列隱藏不留空行） */
  solo?: boolean;
  /** 當進入聚焦模式不應在 3A 頁籤內隱藏標題時設 true */
  keepTitleInTabs?: boolean;
  className?: string;
}

/**
 * CatOS v2 全站總覽卡片統一標頭原語（2026-12-09 憲法定案 Q1=A）：
 * - 單行固定高 h-[44px]（緊湊 h-[36px]），嚴禁折成兩行造成並排卡片標頭錯位
 * - 標頭無硬底線，標準內距 px-5（緊湊 px-4），與卡片主體同軸對齊
 * - 主標統一 <h3> text-t4 (13.5px) font-semibold tracking-tight，保留 min-w-[4.5em] 防止窄卡蒸發
 */
export function V2CardHeader({
  title,
  subtitle,
  leftExtra,
  right,
  compact = false,
  solo = false,
  keepTitleInTabs = false,
  className,
}: V2CardHeaderProps) {
  return (
    <div
      data-card-header-solo={solo ? "true" : undefined}
      data-card-subbar={solo ? undefined : "true"}
      className={cn(
        "flex shrink-0 flex-nowrap items-center justify-between gap-2 cursor-grab active:cursor-grabbing select-none overflow-hidden",
        compact ? "h-[36px] px-4" : "h-[44px] px-5",
        className,
      )}
    >
      <div className="flex items-center gap-2 min-w-0 flex-1 overflow-hidden">
        <h3
          data-card-title-text={keepTitleInTabs ? undefined : "true"}
          className="text-t4 font-semibold text-foreground tracking-tight truncate min-w-[4.5em] leading-none"
        >
          {title}
        </h3>
        {subtitle && (
          <div className="min-w-0 truncate shrink text-t1 text-muted-foreground leading-none">
            {subtitle}
          </div>
        )}
        {leftExtra}
      </div>

      {right && (
        <div className="flex items-center gap-1.5 shrink-0" data-no-drag>
          {right}
        </div>
      )}
    </div>
  );
}
