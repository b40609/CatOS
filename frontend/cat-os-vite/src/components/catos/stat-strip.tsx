import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

export interface StatItem {
  label: ReactNode;
  value: ReactNode;
  sub?: ReactNode;
  /** 數值顏色（例如 text-up / text-down / text-warn） */
  tone?: string;
  title?: string;
}

const DESKTOP_COLS: Record<number, string> = {
  2: "md:grid-cols-2",
  3: "md:grid-cols-3",
  4: "md:grid-cols-4",
  5: "md:grid-cols-5",
  6: "md:grid-cols-3 xl:grid-cols-6",
  8: "md:grid-cols-4",
};

/**
 * 一張面板內的關鍵數據列（取代「N 張獨立 KPI 小卡」）：
 * 以 1px 髮絲線分格，桌機一列排完、手機兩欄；項目數為奇數時手機最後一格跨兩欄，避免留下空格。
 */
export function StatStrip({
  items,
  footer,
  head,
  meta,
  className,
}: {
  items: StatItem[];
  footer?: ReactNode;
  /** 可選標題列（樣式同 Panel 標題列），讓數據列本身就是一張完整面板，不必再包一層卡 */
  head?: ReactNode;
  meta?: ReactNode;
  className?: string;
}) {
  const odd = items.length % 2 === 1;
  return (
    <section className={cn("panel overflow-hidden", className)}>
      {head && (
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5">
          <h2 className="text-t4 font-semibold text-foreground tracking-tight">{head}</h2>
          {meta}
        </header>
      )}
      <div className={cn("grid grid-cols-2 gap-px bg-white/[0.06]", DESKTOP_COLS[items.length] ?? "md:grid-cols-4")}>
        {items.map((it, i) => (
          <V2Tooltip key={i} label={it.title ?? ""} disabled={!it.title} side="top">
            <div
              className={cn("min-w-0 bg-surface px-4 py-3", odd && i === items.length - 1 && "col-span-2 md:col-span-1")}
            >
              <div className="text-t2 font-sans text-muted-foreground">{it.label}</div>
              <div className={cn("mt-1 font-mono text-lg font-semibold tracking-tight tabular-nums break-words", it.tone ?? "text-foreground")}>
                {it.value}
              </div>
              {it.sub && <div className="mt-0.5 text-t1 font-mono text-muted-foreground/80 break-words">{it.sub}</div>}
            </div>
          </V2Tooltip>
        ))}
      </div>
      {footer && <div className="border-t border-white/[0.06] px-4 py-2 text-t2 font-sans text-muted-foreground">{footer}</div>}
    </section>
  );
}
