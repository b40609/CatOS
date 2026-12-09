import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { Check, Info, RotateCcw, X } from "lucide-react";
import {
  BOT_APPEARANCE_STORAGE_NOTICE,
  BOT_COLOR_PALETTE,
  getDefaultBotProfile,
  useV2BotRosterStore,
  type BotIconKey,
  type V2TraderBot,
} from "@/v2/store/v2BotRosterStore";
import { STRATEGY_SHORT_NAME } from "@/lib/portfolio-dashboard";
import { usePresence } from "@/v2/hooks/usePresence";
import { BOT_ICON_KEYS, BOT_ICON_MAP, BotAvatarBadge } from "./BotAvatarBadge";
import { V2IconButton, V2Tooltip } from "./V2Tooltip";

interface StrategyOption {
  id: string;
  label: string;
  state?: string;
}

interface BotEditorModalProps {
  /** 要編輯顯示外觀的 Bot（以 strategyId 綁定後端真實策略） */
  editingBot: V2TraderBot | null;
  availableStrategies?: StrategyOption[];
  onClose: () => void;
}

/**
 * 編輯 Bot 顯示外觀彈窗（僅調整名稱、角色說明、圖示與識別色，存於本機 localStorage，不影響後端執行）
 * - 遵守 omnikit-mobile-web：表單彈窗禁止點暗幕誤關、按鈕寫具體動作、輸入框手機 >= 16px
 * - 支援 Esc 關閉、平滑進出場動畫與一鍵還原預設外觀
 */
export function BotEditorModalContent({
  editingBot,
  availableStrategies = [],
  onClose,
}: BotEditorModalProps) {
  const upsertBotAppearance = useV2BotRosterStore((s) => s.upsertBotAppearance);
  const resetBotAppearance = useV2BotRosterStore((s) => s.resetBotAppearance);
  const updateBot = useV2BotRosterStore((s) => s.updateBot);
  const createBot = useV2BotRosterStore((s) => s.createBot);

  const strategyId = editingBot?.strategyId ?? "";
  const [name, setName] = useState(editingBot?.name ?? "");
  const [role, setRole] = useState(editingBot?.role ?? "");
  const [icon, setIcon] = useState<BotIconKey>(editingBot?.icon ?? "cpu");
  const [color, setColor] = useState(editingBot?.color ?? BOT_COLOR_PALETTE[0].hex);
  const [visible, setVisible] = useState(true);

  const { state } = usePresence(visible, 150);
  const matchedStrategy = availableStrategies.find((s) => s.id === strategyId);
  const strategyLabel = strategyId
    ? STRATEGY_SHORT_NAME[strategyId] ?? matchedStrategy?.label ?? strategyId
    : "";
  const hasPresetOrCustom = Boolean(strategyId && (getDefaultBotProfile(strategyId) || editingBot?.id));

  const requestClose = () => {
    setVisible(false);
    window.setTimeout(onClose, 150);
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        requestClose();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleSubmit = () => {
    const nextName = name.trim() || editingBot?.name || strategyLabel || "Bot";
    const nextRole = role.trim() || editingBot?.role || "策略執行 Bot";
    if (strategyId) {
      upsertBotAppearance(strategyId, {
        name: nextName,
        role: nextRole,
        icon,
        color,
      });
    } else if (editingBot?.id) {
      updateBot(editingBot.id, {
        name: nextName,
        role: nextRole,
        icon,
        color,
      });
    } else {
      createBot({
        name: nextName,
        role: nextRole,
        icon,
        color,
        strategyId: null,
      });
    }
    toast.success(`已更新 Bot「${nextName}」顯示外觀`);
    requestClose();
  };

  const handleReset = () => {
    if (!strategyId) return;
    resetBotAppearance(strategyId);
    toast.success("已還原此 Bot 預設外觀");
    requestClose();
  };

  return (
    <div
      className="fixed inset-0 z-[96] flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`編輯 Bot 外觀 ${editingBot?.name || strategyLabel || ""}`.trim()}
    >
      {/* 禁止點暗幕誤關表單 */}
      <div data-state={state} className="v2-backdrop absolute inset-0 bg-black/68 backdrop-blur-[3px]" />

      <div
        data-state={state}
        className="v2-modal-surface relative z-10 flex w-full max-w-[440px] max-h-[88dvh] flex-col overflow-hidden rounded-xl"
        style={{
          background: "var(--v2-popover)",
          border: "1px solid var(--v2-border-strong)",
          boxShadow: "0 24px 64px rgba(0, 0, 0, 0.85)",
        }}
      >
        {/* 頂部 */}
        <div
          className="flex shrink-0 items-center justify-between px-5 py-3.5"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
        >
          <div className="flex items-center gap-3 min-w-0">
            <BotAvatarBadge icon={icon} color={color} size="lg" />
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-foreground truncate">編輯 Bot 外觀</h2>
              <p className="text-t1 text-muted-foreground truncate">
                {strategyId ? `${strategyLabel} · ${strategyId}` : name.trim() || "本機顯示設定"}
              </p>
            </div>
          </div>

          <V2IconButton
            size="sm"
            tooltip="關閉"
            shortcut="Esc"
            onClick={requestClose}
            className="v2-icon-hover"
          >
            <X className="size-4" />
          </V2IconButton>
        </div>

        {/* 表單捲動內容 */}
        <div className="v2-scroll flex-1 min-h-0 overflow-y-auto overscroll-contain px-5 py-4 space-y-4">
          <div
            data-testid="bot-editor-local-notice"
            className="flex items-start gap-2 rounded-lg px-3 py-2 text-t1 text-muted-foreground leading-relaxed"
            style={{
              background: "rgba(255, 255, 255, 0.03)",
              border: "1px solid var(--v2-border)",
            }}
          >
            <Info className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
            <span>{BOT_APPEARANCE_STORAGE_NOTICE}</span>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="bot-editor-name" className="text-t2 font-medium text-foreground/90">
              Bot 名稱
            </label>
            <input
              id="bot-editor-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例：Atlas · 趨勢官"
              maxLength={28}
              className="w-full rounded-lg px-3 py-2 text-base sm:text-t3 text-foreground placeholder:text-muted-foreground/60 focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)]"
              style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="bot-editor-role" className="text-t2 font-medium text-foreground/90">
              角色說明
            </label>
            <input
              id="bot-editor-role"
              type="text"
              value={role}
              onChange={(e) => setRole(e.target.value)}
              placeholder="例：BTC 單幣多尺度趨勢交易員"
              maxLength={48}
              className="w-full rounded-lg px-3 py-2 text-base sm:text-t3 text-foreground placeholder:text-muted-foreground/60 focus:outline-none focus-visible:ring-1 focus-visible:ring-[var(--v2-accent)]"
              style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
            />
          </div>

          <div className="space-y-2">
            <span className="block text-t2 font-medium text-foreground/90">圖示</span>
            <div className="grid grid-cols-6 gap-1.5">
              {BOT_ICON_KEYS.map((k) => {
                const Meta = BOT_ICON_MAP[k];
                const Icon = Meta.icon;
                const on = icon === k;
                return (
                  <V2Tooltip key={k} label={Meta.label} side="top">
                    <button
                      type="button"
                      aria-label={Meta.label}
                      aria-pressed={on}
                      onClick={() => setIcon(k)}
                      className="grid h-10 place-items-center rounded-lg transition-colors cursor-pointer"
                      style={{
                        border: on ? `1px solid ${color}` : "1px solid var(--v2-border)",
                        background: on ? `${color}20` : "var(--v2-surface)",
                        color: on ? color : "var(--v2-muted)",
                      }}
                    >
                      <Icon className="size-4" strokeWidth={1.9} />
                    </button>
                  </V2Tooltip>
                );
              })}
            </div>
          </div>

          <div className="space-y-2">
            <span className="block text-t2 font-medium text-foreground/90">識別色</span>
            <div className="grid grid-cols-8 gap-1.5">
              {BOT_COLOR_PALETTE.map((c) => {
                const on = color.toUpperCase() === c.hex.toUpperCase();
                return (
                  <V2Tooltip key={c.hex} label={c.name} side="top">
                    <button
                      type="button"
                      aria-label={c.name}
                      aria-pressed={on}
                      onClick={() => setColor(c.hex)}
                      className="grid h-8 place-items-center rounded-lg cursor-pointer"
                      style={{
                        border: on ? `1.5px solid ${c.hex}` : "1px solid var(--v2-border)",
                        background: on ? `${c.hex}24` : "var(--v2-surface)",
                      }}
                    >
                      <span className="size-4 rounded-full grid place-items-center" style={{ background: c.hex }}>
                        {on && <Check className="size-2.5 text-black" strokeWidth={3} />}
                      </span>
                    </button>
                  </V2Tooltip>
                );
              })}
            </div>
          </div>
        </div>

        {/* 底部動作列 */}
        <div
          className="flex shrink-0 items-center justify-between gap-2 px-5 py-3"
          style={{ borderTop: "1px solid var(--v2-border)", background: "var(--v2-sidebar)" }}
        >
          <div>
            {hasPresetOrCustom && (
              <V2Tooltip label="恢復原廠預設名稱、圖示與顏色" side="top">
                <button
                  type="button"
                  onClick={handleReset}
                  className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-t2 text-muted-foreground hover:text-foreground hover:bg-white/[0.06] cursor-pointer transition-colors"
                >
                  <RotateCcw className="size-3.5" />
                  <span>還原預設</span>
                </button>
              </V2Tooltip>
            )}
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={requestClose}
              className="rounded-lg px-3 py-1.5 text-t2 text-muted-foreground hover:text-foreground cursor-pointer transition-colors"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              取消
            </button>
            <button
              type="button"
              onClick={handleSubmit}
              className="rounded-lg px-4 py-1.5 text-t2 font-semibold cursor-pointer"
              style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
            >
              儲存 Bot 外觀
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export function BotEditorModal(props: BotEditorModalProps) {
  if (typeof document === "undefined") {
    return <BotEditorModalContent {...props} />;
  }
  return createPortal(<BotEditorModalContent {...props} />, document.body);
}
