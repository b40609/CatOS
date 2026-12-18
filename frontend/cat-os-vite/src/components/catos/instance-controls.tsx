/**
 * 輕量策略實例操作與狀態元件（零 Recharts、零首屏 Radix Dialog 依賴）。
 * 由總覽頁 PortfolioBotsPositionsCard 與 instance-widgets.tsx 共用，
 * 啟用／停止對話框於點擊按鈕時按需動態載入 instance-dialogs.tsx。
 */
import { lazy, Suspense, useState, type ReactNode } from "react";
import { Loader2, Pause, Play, Square } from "lucide-react";
import { toast } from "sonner";
import {
  instanceActionFeedback,
  instanceStatus,
  instancesApi,
  type InstanceActionResult,
  type StrategyInstance,
} from "@/adapters/strategy-instances-adapter";
import { invalidateInstancesCache } from "@/state/instancesStore";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { cn } from "@/lib/utils";

const loadDialogs = () => import("./instance-dialogs");
const LazyStopDialog = lazy(() => loadDialogs().then((m) => ({ default: m.StopDialog })));
const LazyEnableDialog = lazy(() => loadDialogs().then((m) => ({ default: m.EnableDialog })));

const TONE_CLASS = {
  ok: "bg-ok/12 text-ok border-ok/30",
  warn: "bg-warn/12 text-warn border-warn/30",
  bad: "bg-bad/12 text-bad border-bad/35",
  muted: "bg-white/[0.04] text-muted-foreground border-white/[0.1]",
  info: "bg-primary/12 text-primary border-primary/30",
} as const;

export function Pill({ tone, children, dot }: { tone: keyof typeof TONE_CLASS; children: ReactNode; dot?: boolean }) {
  return (
    <span className={cn("inline-flex h-5 items-center gap-1.5 whitespace-nowrap rounded border px-1.5 font-mono text-t1 font-medium", TONE_CLASS[tone])}>
      {dot && <span className="size-1.5 rounded-xs bg-current" />}
      {children}
    </span>
  );
}

export function StatusPill({ instance }: { instance: StrategyInstance }) {
  const s = instanceStatus(instance);
  return (
    <Pill tone={s.tone} dot={s.tone === "ok"}>
      {s.label}
    </Pill>
  );
}

export function InstanceActions({
  instance,
  onChanged,
  size = "sm",
  usedPct,
  iconOnly = true,
  disabled = false,
  disabledReason = "示範模式唯讀，不送出指令",
}: {
  instance: StrategyInstance;
  onChanged: () => void;
  size?: "sm" | "md";
  usedPct?: string;
  iconOnly?: boolean;
  disabled?: boolean;
  disabledReason?: string;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [stopOpen, setStopOpen] = useState(false);
  const [enableOpen, setEnableOpen] = useState(false);
  const run = async (key: string, fn: () => Promise<InstanceActionResult>, okText: string) => {
    if (disabled) return;
    setBusy(key);
    try {
      const res = await fn();
      invalidateInstancesCache();
      const fb = instanceActionFeedback(res, okText, res.error ? `已改狀態，但這次調倉沒成功：${res.error}` : "已改狀態，但這次調倉沒成功");
      if (fb.kind === "warning") toast.warning(fb.text);
      else if (fb.kind === "success") toast.success(fb.text);
      else toast.error(fb.text);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
      onChanged();
    }
  };
  const btn = iconOnly
    ? size === "md"
      ? "touch-hit size-8 justify-center"
      : "touch-hit size-7 justify-center"
    : size === "md"
      ? "touch-hit h-8 px-3 text-t3"
      : "touch-hit h-7 px-2.5 text-t2";
  const keepHeld = instance.state === "stopped" && instance.stop_mode === "keep" && Object.keys(instance.last_qty ?? {}).length > 0;
  const isLocked = disabled || !!busy;
  return (
    <div
      data-testid={`instance-actions-${instance.strategy_id}`}
      className="flex shrink-0 flex-nowrap items-center gap-1.5 [@media(pointer:coarse)]:gap-2.5"
      onClick={(e) => e.stopPropagation()}
    >
      {instance.state === "stopped" && (
        <V2Tooltip label={disabled ? disabledReason : "啟用並開始每日自動調倉"} side="top">
          <button
            type="button"
            disabled={isLocked}
            aria-label="啟用策略"
            onPointerEnter={() => { if (!disabled) void loadDialogs(); }}
            onClick={() => { if (!disabled) setEnableOpen(true); }}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-primary/60 bg-primary/15 font-semibold text-primary hover:bg-primary/25 active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-45 transition-[background-color,border-color,transform] duration-150",
              btn,
            )}
          >
            <Play className="size-3.5" />
            {!iconOnly && <span>啟用</span>}
          </button>
        </V2Tooltip>
      )}
      {instance.state === "running" && (
        <V2Tooltip label={disabled ? disabledReason : "暫停自動調倉（部位留著不動）"} side="top">
          <button
            type="button"
            disabled={isLocked}
            aria-label="暫停策略"
            onClick={() => run("pause", () => instancesApi.pause(instance.strategy_id), "已暫停：部位留著、不再調倉")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-border bg-background/80 font-medium text-foreground/90 hover:border-warn/60 hover:text-warn active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-45 transition-[background-color,border-color,color,transform] duration-150",
              btn,
            )}
          >
            {busy === "pause" ? <Loader2 className="size-3.5 animate-spin" /> : <Pause className="size-3.5" />}
            {!iconOnly && <span>暫停</span>}
          </button>
        </V2Tooltip>
      )}
      {instance.state === "paused" && (
        <V2Tooltip label={disabled ? disabledReason : "繼續每日自動調倉"} side="top">
          <button
            type="button"
            disabled={isLocked}
            aria-label="繼續策略"
            onClick={() => run("resume", () => instancesApi.resume(instance.strategy_id), "已繼續運行並完成一次調倉")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-primary/60 bg-primary/15 font-semibold text-primary hover:bg-primary/25 active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-45 transition-[background-color,border-color,transform] duration-150",
              btn,
            )}
          >
            {busy === "resume" ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
            {!iconOnly && <span>繼續</span>}
          </button>
        </V2Tooltip>
      )}
      {(instance.state !== "stopped" || keepHeld) && (
        <V2Tooltip label={disabled ? disabledReason : keepHeld ? "平掉留著的部位" : "停止策略（可選平倉或保留部位）"} side="top">
          <button
            type="button"
            disabled={isLocked}
            aria-label={keepHeld ? "平掉留著的部位" : "停止策略"}
            onPointerEnter={() => { if (!disabled) void loadDialogs(); }}
            onClick={() => { if (!disabled) setStopOpen(true); }}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-bad/40 bg-bad/10 font-medium text-bad hover:bg-bad/20 active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-45 transition-[background-color,border-color,transform] duration-150",
              btn,
            )}
          >
            <Square className="size-3" />
            {!iconOnly && <span>{keepHeld ? "平掉留著的部位" : "停止"}</span>}
          </button>
        </V2Tooltip>
      )}
      {!disabled && stopOpen && (
        <Suspense fallback={null}>
          <LazyStopDialog instance={instance} open={stopOpen} onOpenChange={setStopOpen} onDone={onChanged} />
        </Suspense>
      )}
      {!disabled && enableOpen && (
        <Suspense fallback={null}>
          <LazyEnableDialog instance={instance} open={enableOpen} onOpenChange={setEnableOpen} onDone={onChanged} usedPct={usedPct} />
        </Suspense>
      )}
    </div>
  );
}
