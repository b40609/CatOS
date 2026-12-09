import { isPrimaryMousePress } from "@/lib/router";
import { cn } from "@/lib/utils";
import { TabCount } from "@/v2/components/TabCount";

export interface CardHeaderTabItem<T extends string = string> {
  id: T;
  label: string;
  count?: number;
  tone?: "default" | "alert" | "critical";
}

interface CardHeaderTabsProps<T extends string = string> {
  items: readonly CardHeaderTabItem<T>[];
  value: T;
  onChange: (id: T) => void;
  className?: string;
}

/**
 * 系統總覽與各卡片右上角統一分段控制器（與 .v2-seg / .v2-seg-btn 100% 同源）：
 * - 深黑圓角軌道 + 選中態微亮浮塊，中文標籤採無襯線、計數數字獨立套用 TabCount（方案 1 靜音降階等寬數字）
 */
export function CardHeaderTabs<T extends string>({
  items,
  value,
  onChange,
  className,
}: CardHeaderTabsProps<T>) {
  return (
    <div
      role="tablist"
      className={cn(
        "v2-seg shrink-0 whitespace-nowrap select-none",
        className
      )}
    >
      {items.map((item) => {
        const isActive = item.id === value;
        const countTone =
          item.tone === "critical" ? "critical" : item.tone === "alert" ? "warn" : "default";

        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={isActive}
            data-active={isActive}
            onPointerDown={(e) => {
              if (item.id !== value && isPrimaryMousePress(e)) {
                onChange(item.id);
              }
            }}
            onClick={() => {
              if (item.id !== value) onChange(item.id);
            }}
            className="v2-seg-btn shrink-0"
          >
            <span>{item.label}</span>
            <TabCount value={item.count} active={isActive} tone={countTone} />
          </button>
        );
      })}
    </div>
  );
}
