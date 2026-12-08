import { isPrimaryMousePress } from "@/lib/router";
import { cn } from "@/lib/utils";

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
 * 系統總覽卡片右上角統一分段控制器（對標 Sentrix 實機 1H/4H/12H/24H 分段膠囊）
 * - 深黑圓角軌道 + 選中態柔亮浮層塊，無襯線清晰排版配 tabular-nums
 */
export function CardHeaderTabs<T extends string>({
  items,
  value,
  onChange,
  className,
}: CardHeaderTabsProps<T>) {
  return (
    <div
      className={cn(
        "flex items-center gap-[2px] rounded-[9px] border border-white/[0.055] bg-white/[0.028] p-[2px] shrink-0 whitespace-nowrap select-none",
        className
      )}
    >
      {items.map((item) => {
        const isActive = item.id === value;
        const text = item.count !== undefined ? `${item.label} ${item.count}` : item.label;

        return (
          <button
            key={item.id}
            type="button"
            onPointerDown={(e) => {
              if (item.id !== value && isPrimaryMousePress(e)) {
                onChange(item.id);
              }
            }}
            onClick={() => {
              if (item.id !== value) onChange(item.id);
            }}
            className={cn(
              "px-2.5 py-1 rounded-[7px] text-t1 leading-none transition-colors cursor-pointer whitespace-nowrap shrink-0 tabular-nums outline-none focus-visible:ring-1 focus-visible:ring-primary/60",
              isActive
                ? "bg-white/[0.095] text-foreground font-semibold shadow-[inset_0_1px_0_rgba(255,255,255,0.07)]"
                : item.tone === "critical"
                ? "text-rose-400 hover:text-rose-300 hover:bg-white/[0.05] font-semibold"
                : item.tone === "alert"
                ? "text-amber-400 hover:text-amber-300 hover:bg-white/[0.05] font-medium"
                : "text-muted-foreground hover:text-foreground hover:bg-white/[0.05]"
            )}
          >
            {text}
          </button>
        );
      })}
    </div>
  );
}
