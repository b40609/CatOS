import type { ReactNode } from "react";
import { AppShellBypassProvider } from "@/lib/app-shell-bypass";
import { cn } from "@/lib/utils";

export { AppShellBypassProvider };

/**
 * 舊版子頁外殼相容層：CatOS v2 統一由 V2Shell 提供側邊欄與頂欄，
 * 保留 AppShell 透傳元件以維持既有專業子頁零改動掛載。
 */
export function AppShell({
  children,
}: {
  children: ReactNode;
  dashboardTools?: ReactNode;
}) {
  return <>{children}</>;
}

export function PageHead({
  title,
  desc,
  right,
}: {
  title: string;
  /** 保留向後相容簽章；v2 Swiss Noir 簡潔頁首不渲染舊式偽終端大寫眉標 */
  code?: string;
  desc?: string;
  dateText?: string;
  onExport?: () => void;
  isExported?: boolean;
  right?: ReactNode;
}) {
  return (
    <header
      data-testid="catos-page-head"
      className="mb-4 flex flex-wrap items-center justify-between gap-3 pb-3"
      style={{ borderBottom: "1px solid var(--v2-border)" }}
    >
      <div className="min-w-0">
        <h1 className="text-t5 font-semibold tracking-tight text-foreground truncate">
          {title}
        </h1>
        {desc && (
          <p className="mt-0.5 text-t2 text-muted-foreground leading-snug">
            {desc}
          </p>
        )}
      </div>
      {right && <div className="flex flex-wrap items-center gap-2 shrink-0">{right}</div>}
    </header>
  );
}

export function Panel({
  title,
  meta,
  className,
  children,
}: {
  title: ReactNode;
  meta?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={cn("panel flex min-w-0 flex-col overflow-hidden", className)}>
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5 shrink-0">
        <div className="flex items-center gap-2">
          <h2 className="text-t4 font-semibold text-foreground tracking-tight">{title}</h2>
        </div>
        {meta}
      </header>
      <div className="min-w-0 flex-1 p-3.5 flex flex-col overflow-hidden">{children}</div>
    </section>
  );
}
