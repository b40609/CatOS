import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import {
  ArrowUpRight,
  Loader2,
  MoreHorizontal,
  Pause,
  Pencil,
  Play,
  Square,
} from "lucide-react";
import { instancesApi, type StrategyInstance } from "@/adapters/strategy-instances-adapter";
import { invalidateInstancesCache } from "@/state/instancesStore";
import { prefetchRoute } from "@/lib/route-prefetch";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

export interface BotRowActionMenuPanelProps {
  strategyId: string;
  botName: string;
  instance: StrategyInstance | null;
  disabled?: boolean;
  disabledReason?: string;
  busy?: string | null;
  onOpenDetail?: () => void;
  onEditAppearance: () => void;
  onPause?: () => void;
  onResume?: () => void;
  onRequestEnable?: () => void;
  onRequestStop?: () => void;
  onClose?: () => void;
}

/**
 * 單列 Bot「⋯」選單內容面板（拆出供 Portal 與單元測試共用）
 * - 一般操作置頂（查看詳情、編輯外觀）
 * - 交易控制隔線置中，危險動作（停止／平倉）再隔線置底並進入二次確認彈窗
 * - 實盤示範模式（disabled=true）下所有交易控制鍵一律 disabled 唯讀
 */
export function BotRowActionMenuPanel({
  strategyId,
  botName,
  instance,
  disabled = false,
  disabledReason = "OKX 實盤硬鎖示範模式（唯讀，不送出委託）",
  busy = null,
  onOpenDetail,
  onEditAppearance,
  onPause,
  onResume,
  onRequestEnable,
  onRequestStop,
  onClose,
}: BotRowActionMenuPanelProps) {
  const keepHeld = Boolean(
    instance &&
      instance.state === "stopped" &&
      instance.stop_mode === "keep" &&
      Object.keys(instance.last_qty ?? {}).length > 0
  );
  const canStopOrFlatten = Boolean(instance && (instance.state !== "stopped" || keepHeld));
  const isLocked = disabled || Boolean(busy);

  const itemCls =
    "flex min-h-[34px] w-full items-center gap-2.5 px-3 py-1.5 text-left text-t2 text-foreground transition-colors hover:bg-white/[0.07] focus:outline-none focus-visible:bg-white/[0.09] disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer";

  return (
    <div data-testid={`bot-row-menu-${strategyId}`} className="py-1">
      <div className="px-3 py-1.5 text-t1 font-medium text-muted-foreground border-b border-white/[0.06] truncate">
        {botName}
      </div>

      {/* 一般操作區 */}
      <div className="py-0.5">
        {onOpenDetail && (
          <button
            type="button"
            role="menuitem"
            aria-label={`開啟 ${botName} 詳情`}
            onMouseEnter={() => prefetchRoute(`/strategy/${strategyId}`)}
            onFocus={() => prefetchRoute(`/strategy/${strategyId}`)}
            onClick={() => {
              onOpenDetail();
              onClose?.();
            }}
            className={itemCls}
          >
            <ArrowUpRight className="size-3.5 shrink-0 text-muted-foreground" />
            <span>查看 Bot 詳情</span>
          </button>
        )}

        <button
          type="button"
          role="menuitem"
          aria-label={`編輯 Bot 外觀 ${botName}`}
          onClick={() => {
            onEditAppearance();
            onClose?.();
          }}
          className={itemCls}
        >
          <Pencil className="size-3.5 shrink-0 text-muted-foreground" />
          <span>編輯 Bot 外觀</span>
        </button>
      </div>

      {/* 執行控制區 */}
      {instance && (
        <>
          <div className="my-1 border-t border-white/[0.06]" />
          {disabled && (
            <div className="px-3 py-1 text-t1 text-muted-foreground/85">{disabledReason}</div>
          )}

          {instance.state === "stopped" && (
            <button
              type="button"
              role="menuitem"
              disabled={isLocked}
              aria-label="啟用 Bot"
              title={disabled ? disabledReason : "啟用並開始每日自動調倉"}
              onClick={() => {
                if (isLocked) return;
                onRequestEnable?.();
                onClose?.();
              }}
              className={itemCls}
            >
              <Play className="size-3.5 shrink-0" style={{ color: "var(--ok)" }} />
              <span>啟用 Bot</span>
            </button>
          )}

          {instance.state === "running" && (
            <button
              type="button"
              role="menuitem"
              disabled={isLocked}
              aria-label="暫停 Bot"
              title={disabled ? disabledReason : "暫停自動調倉（部位留著不動）"}
              onClick={() => {
                if (isLocked) return;
                onPause?.();
              }}
              className={itemCls}
            >
              {busy === "pause" ? (
                <Loader2 className="size-3.5 shrink-0 animate-spin text-muted-foreground" />
              ) : (
                <Pause className="size-3.5 shrink-0 text-muted-foreground" />
              )}
              <span>暫停自動調倉</span>
            </button>
          )}

          {instance.state === "paused" && (
            <button
              type="button"
              role="menuitem"
              disabled={isLocked}
              aria-label="繼續 Bot"
              title={disabled ? disabledReason : "繼續每日自動調倉"}
              onClick={() => {
                if (isLocked) return;
                onResume?.();
              }}
              className={itemCls}
            >
              {busy === "resume" ? (
                <Loader2 className="size-3.5 shrink-0 animate-spin" style={{ color: "var(--ok)" }} />
              ) : (
                <Play className="size-3.5 shrink-0" style={{ color: "var(--ok)" }} />
              )}
              <span>繼續自動調倉</span>
            </button>
          )}

          {canStopOrFlatten && (
            <>
              <div className="my-1 border-t border-white/[0.06]" />
              <button
                type="button"
                role="menuitem"
                disabled={isLocked}
                aria-label={keepHeld ? "平掉留著的部位" : "停止 Bot"}
                title={disabled ? disabledReason : keepHeld ? "平掉留著的部位" : "停止 Bot（可選平倉或保留部位）"}
                onClick={() => {
                  if (isLocked) return;
                  onRequestStop?.();
                  onClose?.();
                }}
                className="flex min-h-[34px] w-full items-center gap-2.5 px-3 py-1.5 text-left text-t2 transition-colors hover:bg-bad/10 focus:outline-none focus-visible:bg-bad/12 disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer"
                style={{ color: "var(--bad)" }}
              >
                <Square className="size-3 shrink-0" />
                <span>{keepHeld ? "平掉留著的部位" : "平倉或停止 Bot…"}</span>
              </button>
            </>
          )}
        </>
      )}
    </div>
  );
}

interface BotRowActionMenuProps {
  strategyId: string;
  botName: string;
  instance: StrategyInstance | null;
  disabled?: boolean;
  disabledReason?: string;
  onChanged?: () => void;
  onOpenDetail?: () => void;
  onEditAppearance: () => void;
  onRequestEnable?: (inst: StrategyInstance) => void;
  onRequestStop?: (inst: StrategyInstance) => void;
}

export function BotRowActionMenu({
  strategyId,
  botName,
  instance,
  disabled = false,
  disabledReason = "OKX 實盤硬鎖示範模式（唯讀，不送出委託）",
  onChanged,
  onOpenDetail,
  onEditAppearance,
  onRequestEnable,
  onRequestStop,
}: BotRowActionMenuProps) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [pos, setPos] = useState<{ top: number; left: number; minWidth: number } | null>(null);

  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const presence = usePresence(open, 140);

  useLayoutEffect(() => {
    if (!open) {
      setPos(null);
      return;
    }
    const trigger = triggerRef.current;
    if (!trigger) return;

    const place = () => {
      const rect = trigger.getBoundingClientRect();
      const menuEl = menuRef.current;
      const menuW = Math.max(menuEl?.offsetWidth ?? 192, 188);
      const menuH = menuEl?.offsetHeight ?? 210;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const gap = 6;
      const margin = 8;

      let left = rect.right - menuW;
      left = Math.max(margin, Math.min(left, vw - menuW - margin));

      const spaceBelow = vh - rect.bottom - margin;
      const spaceAbove = rect.top - margin;
      let top = rect.bottom + gap;
      if (spaceBelow < menuH && spaceAbove > spaceBelow) {
        top = Math.max(margin, rect.top - menuH - gap);
      } else {
        top = Math.min(top, Math.max(margin, vh - menuH - margin));
      }

      setPos({ top, left, minWidth: 188 });
    };

    place();
    const raf = window.requestAnimationFrame(place);
    return () => window.cancelAnimationFrame(raf);
  }, [open, instance?.state]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      const t = e.target as Node | null;
      if (t && (triggerRef.current?.contains(t) || menuRef.current?.contains(t))) return;
      setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    const onScrollOrResize = (e: Event) => {
      const target = e.target as Node | null;
      if (target && menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("scroll", onScrollOrResize, true);
    window.addEventListener("resize", onScrollOrResize);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("scroll", onScrollOrResize, true);
      window.removeEventListener("resize", onScrollOrResize);
    };
  }, [open]);

  const runDirectAction = async (
    key: "pause" | "resume",
    fn: () => Promise<{ ok: boolean; error?: string }>,
    okText: string
  ) => {
    if (disabled || !instance) return;
    setBusy(key);
    try {
      const res = await fn();
      invalidateInstancesCache();
      if (res.ok) toast.success(okText);
      else toast.error(res.error ? `已改狀態，但這次調倉沒成功：${res.error}` : "已改狀態，但這次調倉沒成功");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
      setOpen(false);
      onChanged?.();
    }
  };

  return (
    <div
      data-testid={`instance-actions-${strategyId}`}
      className="relative flex shrink-0 items-center"
      onClick={(e) => e.stopPropagation()}
    >
      <V2Tooltip label={`操作 ${botName}`} disabled={open} side="top">
        <button
          ref={triggerRef}
          type="button"
          aria-label={`操作 ${botName}`}
          aria-haspopup="menu"
          aria-expanded={open}
          data-testid={`bot-row-menu-trigger-${strategyId}`}
          onClick={() => setOpen((v) => !v)}
          className="touch-hit grid size-7 place-items-center rounded-lg text-muted-foreground hover:text-foreground hover:bg-white/[0.08] focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)] transition-colors cursor-pointer"
          style={
            open
              ? {
                  background: "rgba(255, 255, 255, 0.09)",
                  color: "var(--v2-fg)",
                }
              : undefined
          }
        >
          {busy ? <Loader2 className="size-3.5 animate-spin" /> : <MoreHorizontal className="size-4" />}
        </button>
      </V2Tooltip>

      {presence.mounted &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            aria-label={`${botName} 操作選單`}
            data-state={presence.state}
            data-no-drag
            className="v2-popover-surface fixed z-[130] max-h-[70dvh] overflow-y-auto overscroll-contain rounded-xl"
            style={{
              top: pos ? `${pos.top}px` : "-9999px",
              left: pos ? `${pos.left}px` : "-9999px",
              minWidth: `${pos?.minWidth ?? 188}px`,
              visibility: pos ? "visible" : "hidden",
              background: "var(--v2-popover)",
              border: "1px solid var(--v2-border-strong)",
              boxShadow: "0 16px 40px rgba(0, 0, 0, 0.85)",
            }}
          >
            <BotRowActionMenuPanel
              strategyId={strategyId}
              botName={botName}
              instance={instance}
              disabled={disabled}
              disabledReason={disabledReason}
              busy={busy}
              onOpenDetail={onOpenDetail}
              onEditAppearance={onEditAppearance}
              onPause={
                instance
                  ? () =>
                      void runDirectAction(
                        "pause",
                        () => instancesApi.pause(instance.strategy_id),
                        "已暫停：部位留著、不再調倉"
                      )
                  : undefined
              }
              onResume={
                instance
                  ? () =>
                      void runDirectAction(
                        "resume",
                        () => instancesApi.resume(instance.strategy_id),
                        "已繼續運行並完成一次調倉"
                      )
                  : undefined
              }
              onRequestEnable={instance && onRequestEnable ? () => onRequestEnable(instance) : undefined}
              onRequestStop={instance && onRequestStop ? () => onRequestStop(instance) : undefined}
              onClose={() => setOpen(false)}
            />
          </div>,
          document.body
        )}
    </div>
  );
}
