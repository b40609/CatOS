import type { ReactNode } from "react";
import { Link } from "@/lib/router";
import { cn } from "@/lib/utils";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { TabCount } from "@/v2/components/TabCount";

export interface CatSubTabItem<T extends string = string> {
  id: T;
  label: string;
  count?: number;
  status?: "live" | "local" | "planned";
  to?: string;
}

interface CatSubTabsProps<T extends string = string> {
  items: readonly CatSubTabItem<T>[];
  value: T;
  onChange?: (id: T) => void;
  className?: string;
}

/**
 * CatOS 專屬微圓角切換軌（承襲 7777 CardHeaderTabs 語彙）
 * - 深黑軌道 + 1px 髮絲外框 + rounded-md 微圓角
 * - 選中項採暖主色淡底 + 主色細框 + 亮主色字，絕不使用 Sentrix 圓藥丸
 */
export function CatSubTabs<T extends string>({
  items,
  value,
  onChange,
  className,
}: CatSubTabsProps<T>) {
  return (
    <div
      role="tablist"
      className={cn(
        "inline-flex max-w-full flex-wrap items-center gap-0.5 rounded-md border border-border bg-background/80 p-0.5 select-none",
        className,
      )}
    >
      {items.map((item) => {
        const isActive = item.id === value;
        const statusDot =
          item.status === "live" || item.status === "local" ? (
            <V2Tooltip label={item.status === "live" ? "即時連線" : "本機真實數據"} side="bottom">
              <span className="size-1.5 shrink-0 rounded-xs bg-ok" />
            </V2Tooltip>
          ) : item.status === "planned" ? (
            <V2Tooltip label="二期資料源規劃" side="bottom">
              <span className="size-1.5 shrink-0 rounded-xs border border-muted-foreground/60" />
            </V2Tooltip>
          ) : null;

        const cls = cn(
          "inline-flex items-center gap-1.5 rounded-[7px] px-2.5 py-1 text-t2 font-sans leading-snug transition-colors cursor-pointer whitespace-nowrap shrink-0 outline-none focus-visible:ring-1 focus-visible:ring-primary/60",
          isActive
            ? "bg-white/[0.095] text-foreground font-semibold shadow-[inset_0_1px_0_rgba(255,255,255,0.07)]"
            : item.status === "planned"
              ? "text-muted-foreground/75 hover:bg-white/[0.045] hover:text-foreground font-medium"
              : "text-muted-foreground hover:bg-white/[0.045] hover:text-foreground font-medium",
        );

        const content = (
          <>
            {statusDot}
            <span>{item.label}</span>
            <TabCount value={item.count} active={isActive} />
          </>
        );

        if (item.to) {
          return (
            <Link key={item.id} to={item.to} role="tab" aria-selected={isActive} className={cls}>
              {content}
            </Link>
          );
        }

        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={isActive}
            onClick={() => onChange?.(item.id)}
            className={cls}
          >
            {content}
          </button>
        );
      })}
    </div>
  );
}

interface CatModuleHeaderProps {
  eyebrow: string;
  title: string;
  desc?: string;
  badge?: ReactNode;
  actions?: ReactNode;
  tabs?: ReactNode;
}

/** 7777 精銳終端模組頁首（小圓角 6px + 1px 髮絲線 + 頁內微圓角分頁軌） */
export function CatModuleHeader({ eyebrow, title, desc, badge, actions, tabs }: CatModuleHeaderProps) {
  return (
    <section className="rounded-md border border-border bg-surface px-4 py-3 space-y-2.5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-base font-semibold tracking-tight text-foreground">{title}</h1>
            <span className="rounded border border-border bg-background/70 px-1.5 py-0.5 font-mono text-t1 uppercase tracking-wider text-muted-foreground">
              {eyebrow}
            </span>
            {badge}
          </div>
          {desc && <p className="text-t2 text-muted-foreground">{desc}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2 shrink-0">{actions}</div>}
      </div>
      {tabs && <div className="pt-0.5">{tabs}</div>}
    </section>
  );
}

interface PlannedModulePanelProps {
  code: string;
  title: string;
  summary: string;
  dataSources: string[];
  capabilities: string[];
  extraNote?: string;
}

/** 二期資料源規劃空態面板（嚴守誠實原則：明確標示尚未接資料源，不偽造假數據） */
export function PlannedModulePanel({
  code,
  title,
  summary,
  dataSources,
  capabilities,
  extraNote,
}: PlannedModulePanelProps) {
  return (
    <section className="rounded-md border border-border bg-surface overflow-hidden">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border/80 px-4 py-2.5">
        <div className="flex items-center gap-2">
          <span className="font-mono text-t1 uppercase tracking-wider text-muted-foreground">{code}</span>
          <span className="text-t4 font-semibold text-foreground">{title}</span>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded border border-border bg-background/70 px-2 py-0.5 font-mono text-t1 text-muted-foreground">
          <span className="size-1.5 rounded-xs border border-muted-foreground/70" />
          二期資料源規劃中 · 未啟用外網採集
        </span>
      </header>
      <div className="p-4 space-y-4">
        <p className="text-t3 leading-relaxed text-foreground/85">{summary}</p>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="rounded-md border border-border/70 bg-background/50 p-3 space-y-2">
            <div className="font-mono text-t1 font-semibold uppercase tracking-wider text-primary">
              規劃能力與介面模組
            </div>
            <ul className="space-y-1.5 text-t2 text-foreground/85">
              {capabilities.map((cap) => (
                <li key={cap} className="flex items-start gap-2">
                  <span className="mt-1.5 size-1 shrink-0 rounded-xs bg-primary/80" />
                  <span>{cap}</span>
                </li>
              ))}
            </ul>
          </div>
          <div className="rounded-md border border-border/70 bg-background/50 p-3 space-y-2">
            <div className="font-mono text-t1 font-semibold uppercase tracking-wider text-muted-foreground">
              二期待授權接入來源
            </div>
            <ul className="space-y-1.5 font-mono text-t2 text-muted-foreground">
              {dataSources.map((src) => (
                <li key={src} className="flex items-start gap-2">
                  <span className="mt-1.5 size-1 shrink-0 rounded-xs bg-muted-foreground/70" />
                  <span>{src}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
        {extraNote && (
          <div className="rounded-md border border-primary/25 bg-primary/5 px-3 py-2 text-t2 text-foreground/85">
            {extraNote}
          </div>
        )}
      </div>
    </section>
  );
}
