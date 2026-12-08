import { useState, useRef, useEffect } from "react";
import { createPortal } from "react-dom";
import { Link } from "@tanstack/react-router";
import { Bell, ChevronRight, ShieldAlert, X } from "lucide-react";
import { useIsMobile } from "@/hooks/use-mobile";
import { useCatStore } from "@/state/catStore";
import { formatClock } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

/**
 * 頂列通知與事件鈴鐺浮層（1:1 對標 Sentrix 右上無框線鈴鐺 icon）
 * - 直接讀取真實事件流、Kill-Switch 與服務狀態，絕無假通知
 */
export function NotificationsPopover() {
  const [isOpen, setIsOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const sheetRef = useRef<HTMLDivElement>(null);
  const isMobile = useIsMobile();
  const events = useCatStore((s) => s.events);
  const killSwitch = useCatStore((s) => s.killSwitch);
  const connStatus = useCatStore((s) => s.connection.status);
  const { language } = useI18n();
  const isZh = language === "zh-TW";

  useEffect(() => {
    if (!isOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        wrapRef.current &&
        !wrapRef.current.contains(target) &&
        (!sheetRef.current || !sheetRef.current.contains(target))
      ) {
        setIsOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setIsOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [isOpen]);

  const hasAlert =
    Boolean(killSwitch?.engaged) ||
    connStatus === "error" ||
    connStatus === "unavailable";

  // 未展開浮層時跳過 events.filter 與 120 行 JSX 建置，保持頂欄零成本
  const recentEvents = isOpen
    ? events
        .filter(
          (ev) =>
            ev.kind === "fill" ||
            ev.kind === "day_basis" ||
            ev.kind === "final_account" ||
            ev.kind === "run_state" ||
            ev.kind === "anomaly" ||
            ev.kind === "kill_switch"
        )
        .slice(-6)
        .reverse()
    : [];

  const panelBody = isOpen ? (
    <div
      ref={sheetRef}
      role="dialog"
      aria-label={isZh ? "近期系統事件" : "Recent events"}
      className={cn(
        isMobile
          ? "relative z-10 w-full max-h-[80dvh] overflow-y-auto overscroll-contain rounded-t-2xl border-t border-white/[0.12] bg-popover px-4 pt-2.5 pb-[max(1.5rem,env(safe-area-inset-bottom))] shadow-2xl space-y-3"
          : "absolute right-0 top-10 z-50 w-[320px] max-w-[calc(100vw-24px)] rounded-md border border-border bg-popover p-3 shadow-[0_20px_56px_rgba(0,0,0,0.86)] catos-pop-enter space-y-2.5",
      )}
    >
      {isMobile && <div className="mx-auto mb-0.5 h-1 w-9 rounded-full bg-white/20" aria-hidden="true" />}
      <div className="flex items-center justify-between px-1">
        <div className="flex items-center gap-2">
          <span className="text-t4 font-semibold text-foreground">
            {isZh ? "通知與事件" : "Activity"}
          </span>
          <span className="text-t1 text-muted-foreground tabular-nums">
            {recentEvents.length} {isZh ? "筆近期紀錄" : "recent"}
          </span>
        </div>
        {isMobile && (
          <button
            type="button"
            onClick={() => setIsOpen(false)}
            aria-label={isZh ? "關閉通知" : "Close notifications"}
            className="touch-hit grid size-8 place-items-center rounded-full bg-white/[0.07] text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <X className="size-4" />
          </button>
        )}
      </div>

      {killSwitch?.engaged && (
        <Link
          to="/risk"
          onClick={() => setIsOpen(false)}
          className="flex items-center gap-2.5 rounded-xl border border-rose-500/35 bg-rose-500/12 px-3 py-2 text-t2 text-rose-200 hover:bg-rose-500/18 transition-colors"
        >
          <ShieldAlert className="size-4 shrink-0 text-rose-400" />
          <div className="min-w-0 flex-1">
            <div className="font-semibold">Kill-Switch 已觸發</div>
            <div className="truncate text-t1 text-rose-300/80">
              {killSwitch.engaged_record?.reason || killSwitch.error || "前往風控中心檢視"}
            </div>
          </div>
          <ChevronRight className="size-3.5 shrink-0" />
        </Link>
      )}

      {recentEvents.length === 0 ? (
        <div className="rounded-xl bg-white/[0.03] px-3 py-5 text-center text-t2 text-muted-foreground">
          {isZh ? "目前無近期成交或風控通知" : "No recent alerts or fills"}
        </div>
      ) : (
        <ul className="space-y-1 max-h-[260px] overflow-y-auto custom-scrollbar">
          {recentEvents.map((ev) => (
            <li
              key={`${ev.seq}-${ev.kind}`}
              className="flex items-start justify-between gap-2 rounded-xl px-2.5 py-2 hover:bg-white/[0.04] transition-colors"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span
                    className={cn(
                      "size-1.5 rounded-full shrink-0",
                      ev.kind === "fill"
                        ? "bg-emerald-400"
                        : ev.kind === "anomaly" || ev.kind === "kill_switch"
                        ? "bg-rose-400"
                        : ev.kind === "day_basis" || ev.kind === "final_account"
                        ? "bg-amber-400"
                        : "bg-sky-400"
                    )}
                  />
                  <span className="truncate text-t2 font-medium text-foreground">
                    {ev.kind === "fill"
                      ? "成交通知"
                      : ev.kind === "day_basis"
                      ? "日基準建立"
                      : ev.kind === "final_account"
                      ? "帳務結算"
                      : ev.kind === "run_state"
                      ? "實例狀態變更"
                      : ev.kind === "kill_switch"
                      ? "Kill-Switch 事件"
                      : "系統異常"}
                  </span>
                </div>
                <div className="mt-0.5 truncate text-t1 text-muted-foreground">
                  {ev.bot_id || "local-sim"} · seq {ev.seq}
                </div>
              </div>
              <span className="shrink-0 text-t1 text-muted-foreground num">
                {formatClock(ev.wall_time_ms ?? ev.synthetic_time_ms, false)}
              </span>
            </li>
          ))}
        </ul>
      )}

      <div className="border-t border-white/[0.07] pt-2 flex items-center justify-between gap-2">
        <Link
          to="/logs"
          onClick={() => setIsOpen(false)}
          className="flex h-10 md:h-8 flex-1 items-center justify-center gap-1 rounded-lg text-t2 font-medium text-muted-foreground hover:bg-white/[0.06] hover:text-foreground transition-colors"
        >
          <span>{isZh ? "查看全部日誌" : "View logs"}</span>
          <ChevronRight className="size-3.5" />
        </Link>
        <Link
          to="/risk"
          onClick={() => setIsOpen(false)}
          className="flex h-10 md:h-8 flex-1 items-center justify-center gap-1 rounded-lg text-t2 font-medium text-muted-foreground hover:bg-white/[0.06] hover:text-foreground transition-colors"
        >
          <span>{isZh ? "風控中心" : "Risk center"}</span>
          <ChevronRight className="size-3.5" />
        </Link>
      </div>
    </div>
  ) : null;

  return (
    <div ref={wrapRef} className="relative inline-flex items-center select-none">
      <button
        type="button"
        onClick={() => setIsOpen((v) => !v)}
        aria-expanded={isOpen}
        aria-label={isZh ? "系統通知與事件" : "Notifications"}
        title={isZh ? "系統通知與事件" : "Notifications"}
        className={cn(
          "touch-hit relative grid size-8 place-items-center rounded-md border transition-colors cursor-pointer outline-none focus-visible:ring-1 focus-visible:ring-primary/60",
          isOpen
            ? "border-primary/50 bg-primary/15 text-primary"
            : "border-transparent text-foreground/80 hover:border-border hover:bg-white/[0.06] hover:text-foreground"
        )}
      >
        <Bell className="size-4" strokeWidth={1.75} />
        {hasAlert && (
          <span className="absolute right-1.5 top-1.5 size-1.5 rounded-xs bg-bad ring-2 ring-background" />
        )}
      </button>

      {isOpen &&
        (isMobile && typeof document !== "undefined"
          ? createPortal(
              <div className="fixed inset-0 z-50 flex flex-col justify-end">
                <div
                  onClick={() => setIsOpen(false)}
                  className="fixed inset-0 bg-black/65 backdrop-blur-xs"
                />
                {panelBody}
              </div>,
              document.body,
            )
          : panelBody)}
    </div>
  );
}
