import { Lock, ShieldAlert, ShieldCheck } from "lucide-react";
import { Link } from "@/lib/router";
import { useInstances, useNow, untilText } from "@/state/instancesStore";
import { usePersonalOs } from "@/state/personalOsStore";
import { cn } from "@/lib/utils";

/**
 * 26px 底部作業系統狀態列（仿 VS Code / Bloomberg Status Bar）
 * - 安靜常駐系統脈搏：排程倒數、運行策略數、Kill-Switch、實盤硬鎖與目前桌面模式
 * - 可於 CatOS 控制中心隨時開關
 */
export function OsStatusBar({ leftOffset }: { leftOffset: number }) {
  const showStatusBar = usePersonalOs((s) => s.showStatusBar);
  const overviewLayout = usePersonalOs((s) => s.overviewLayout);
  const { data } = useInstances(20000);
  const now = useNow(30000);

  if (!showStatusBar) return null;

  const running = data ? data.instances.filter((i) => i.state === "running").length : 0;
  const total = data ? data.instances.length : 0;
  const sched = data?.scheduler;
  const ks = Boolean(data?.kill_switch_engaged);
  const latched = Boolean(data?.disaster_latched);

  return (
    <footer
      style={{ left: leftOffset }}
      aria-label="CatOS Status Bar"
      className="fixed right-0 bottom-0 z-30 hidden md:flex h-[26px] items-center justify-between border-t border-border bg-sidebar/95 px-3 font-mono text-t1 text-muted-foreground backdrop-blur select-none transition-[left] duration-200"
    >
      <div className="flex items-center gap-3 min-w-0 truncate">
        <Link to="/account" className="inline-flex items-center gap-1.5 text-foreground/90 hover:text-primary transition-colors">
          <span className={cn("size-1.5 rounded-xs", sched?.thread_alive ? "bg-ok" : "bg-warn")} />
          <span>OKX DEMO</span>
        </Link>

        <span className="text-border">|</span>

        <Link to="/account" className="hover:text-foreground transition-colors truncate">
          {sched
            ? sched.thread_alive
              ? `排程 ${sched.daily_run_time_taipei}（${untilText(sched.next_run_at, now)}）`
              : "排程待命"
            : "連線本機帳本中…"}
        </Link>

        <span className="text-border">|</span>

        <Link to="/strategies" className="hover:text-foreground transition-colors">
          策略運行 {data ? `${running}/${total}` : "—"}
        </Link>
      </div>

      <div className="flex items-center gap-3 shrink-0">
        <Link
          to="/risk"
          className={cn(
            "inline-flex items-center gap-1 transition-colors",
            ks || latched ? "text-bad font-semibold" : "text-ok hover:text-ok/80",
          )}
        >
          {ks || latched ? <ShieldAlert className="size-3" /> : <ShieldCheck className="size-3" />}
          <span>{ks ? "KILL-SWITCH 已觸發" : latched ? "日損鎖定中" : "風控正常"}</span>
        </Link>

        <span className="text-border">|</span>

        <Link to="/live" className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground transition-colors">
          <Lock className="size-3" />
          <span>實盤硬鎖</span>
        </Link>

        <span className="text-border">|</span>

        <button
          type="button"
          onClick={() => window.dispatchEvent(new CustomEvent("catos-open-control-center"))}
          className="text-muted-foreground hover:text-primary transition-colors cursor-pointer"
          title="開啟 CatOS 控制中心切換桌面排版"
        >
          桌面：{overviewLayout === "workspace" ? "多窗工作台" : "流式聚焦"}
        </button>
      </div>
    </footer>
  );
}
