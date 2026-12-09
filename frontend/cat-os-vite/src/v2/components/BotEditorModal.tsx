import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { Check, Info, Trash2, X } from "lucide-react";
import {
  BOT_COLOR_PALETTE,
  LOCAL_VIEW_GROUP_STORAGE_NOTICE,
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
  /** 傳 null 表示新建 Bot，傳入既有 Bot 表示編輯 */
  editingBot: V2TraderBot | null;
  availableStrategies: StrategyOption[];
  onClose: () => void;
}

/**
 * 新增／編輯「本機檢視分組」彈窗（僅寫入瀏覽器 localStorage，不建立真實後端交易 Bot）
 * - 遵守 omnikit-mobile-web：表單彈窗禁止點暗幕誤關、按鈕寫具體動作
 * - 補齊 Esc 鍵關閉、平滑進出場動畫、V2Tooltip 與移除後 Undo Toast
 */
export function BotEditorModalContent({
  editingBot,
  availableStrategies,
  onClose,
}: BotEditorModalProps) {
  const bots = useV2BotRosterStore((s) => s.bots);
  const createBot = useV2BotRosterStore((s) => s.createBot);
  const updateBot = useV2BotRosterStore((s) => s.updateBot);
  const deleteBot = useV2BotRosterStore((s) => s.deleteBot);
  const restoreBot = useV2BotRosterStore((s) => s.restoreBot);

  const [name, setName] = useState(editingBot?.name ?? "");
  const [role, setRole] = useState(editingBot?.role ?? "");
  const [icon, setIcon] = useState<BotIconKey>(editingBot?.icon ?? "cpu");
  const [color, setColor] = useState(editingBot?.color ?? BOT_COLOR_PALETTE[0].hex);
  const [strategyId, setStrategyId] = useState<string>(editingBot?.strategyId ?? "");
  const [visible, setVisible] = useState(true);

  const { state } = usePresence(visible, 150);
  const isNew = !editingBot || !editingBot.id;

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
    const sid = strategyId || null;
    if (isNew) {
      const created = createBot({
        name: name.trim() || `檢視分組 #${bots.length + 1}`,
        role: role.trim() || "本機檢視分組",
        icon,
        color,
        strategyId: sid,
      });
      toast.success(`已建立本機檢視分組「${created.name}」（僅儲存於瀏覽器，不建立真實交易 Bot）`);
    } else {
      updateBot(editingBot.id, {
        name: name.trim() || editingBot.name,
        role: role.trim() || editingBot.role,
        icon,
        color,
        strategyId: sid,
      });
      toast.success("已更新本機檢視分組設定（僅儲存於瀏覽器）");
    }
    requestClose();
  };

  const handleDelete = () => {
    if (!editingBot) return;
    const removed = { ...editingBot };
    deleteBot(editingBot.id);
    toast(`已移除本機檢視分組「${removed.name}」（不影響後端策略）`, {
      action: {
        label: "復原",
        onClick: () => restoreBot(removed),
      },
    });
    requestClose();
  };

  return (
    <div
      className="fixed inset-0 z-[96] flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label={isNew ? "新增本機檢視分組" : `編輯本機檢視分組 ${editingBot.name}`}
    >
      {/* 禁止點暗幕誤關表單 */}
      <div data-state={state} className="v2-backdrop absolute inset-0 bg-black/68 backdrop-blur-[3px]" />

      <div
        data-state={state}
        className="v2-modal-surface relative z-10 flex w-full max-w-[460px] max-h-[88dvh] flex-col overflow-hidden rounded-xl"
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
            <BotAvatarBadge icon={icon} color={color} size="lg" statusDot={strategyId ? "running" : "idle"} />
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-foreground truncate">
                {isNew ? "新增本機檢視分組" : "編輯本機檢視分組"}
              </h2>
              <p className="text-t1 text-muted-foreground truncate">
                {name.trim() ? `${name.trim()} · 僅儲存於瀏覽器` : LOCAL_VIEW_GROUP_STORAGE_NOTICE}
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
        <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
          <div
            data-testid="bot-editor-local-notice"
            className="flex items-start gap-2 rounded-lg px-3 py-2 text-t1 text-muted-foreground leading-relaxed"
            style={{
              background: "var(--v2-accent-soft)",
              border: "1px solid var(--v2-accent-ring)",
            }}
          >
            <Info className="mt-0.5 size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
            <span>
              <strong className="font-medium text-foreground">{LOCAL_VIEW_GROUP_STORAGE_NOTICE}</strong>
              。此設定僅用於自訂總覽顯示名稱、圖示與歸類檢視既有後端策略；實際啟停策略請至「策略中心」。
            </span>
          </div>

          <div className="space-y-1.5">
            <label className="text-t2 font-medium text-foreground/90">分組名稱</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例：Atlas · 趨勢官"
              maxLength={28}
              className="w-full rounded-lg px-3 py-2 text-base sm:text-t3 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
              style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
            />
          </div>

          <div className="space-y-1.5">
            <label className="text-t2 font-medium text-foreground/90">備忘</label>
            <input
              type="text"
              value={role}
              onChange={(e) => setRole(e.target.value)}
              placeholder="例：BTC 主動能觀察分組（本機備註）"
              maxLength={48}
              className="w-full rounded-lg px-3 py-2 text-base sm:text-t3 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
              style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
            />
          </div>

          <div className="space-y-2">
            <label className="text-t2 font-medium text-foreground/90">圖示</label>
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
            <label className="text-t2 font-medium text-foreground/90">識別色</label>
            <div className="grid grid-cols-8 gap-1.5">
              {BOT_COLOR_PALETTE.map((c) => {
                const on = color.toUpperCase() === c.hex.toUpperCase();
                return (
                  <V2Tooltip key={c.hex} label={c.name} side="top">
                    <button
                      type="button"
                      aria-label={c.name}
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

          <div className="space-y-2">
            <label className="text-t2 font-medium text-foreground/90">關聯檢視策略（僅影響畫面歸類）</label>
            <div className="space-y-1.5">
              <button
                type="button"
                onClick={() => setStrategyId("")}
                className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-t2 cursor-pointer transition-colors"
                style={{
                  border: strategyId === "" ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                  background: strategyId === "" ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                }}
              >
                <span className="text-foreground">暫不關聯策略（僅本機標籤）</span>
                {strategyId === "" && <Check className="size-3.5" style={{ color: "var(--v2-accent)" }} />}
              </button>

              {availableStrategies.map((st) => {
                const on = strategyId === st.id;
                const holder = bots.find((b) => b.strategyId === st.id && b.id !== editingBot?.id);
                return (
                  <button
                    key={st.id}
                    type="button"
                    onClick={() => setStrategyId(st.id)}
                    className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left text-t2 cursor-pointer transition-colors"
                    style={{
                      border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                      background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                    }}
                  >
                    <div className="min-w-0">
                      <div className="font-medium text-foreground truncate">
                        {STRATEGY_SHORT_NAME[st.id] ?? st.label}
                      </div>
                      <div className="text-t1 text-muted-foreground">
                        {holder ? `目前由分組「${holder.name}」檢視` : st.id}
                      </div>
                    </div>
                    {on && <Check className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />}
                  </button>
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
            {!isNew && (
              <V2Tooltip label="移除此本機檢視分組（可復原，不影響後端策略）" side="top">
                <button
                  type="button"
                  onClick={handleDelete}
                  className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-t2 text-down hover:bg-down/10 cursor-pointer transition-colors"
                >
                  <Trash2 className="size-3.5" />
                  <span>移除分組</span>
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
              {isNew ? "建立本機分組" : "儲存分組設定"}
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
