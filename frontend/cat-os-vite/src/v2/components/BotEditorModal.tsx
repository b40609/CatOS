import { useState } from "react";
import { createPortal } from "react-dom";
import { Check, Trash2, X } from "lucide-react";
import {
  BOT_COLOR_PALETTE,
  useV2BotRosterStore,
  type BotIconKey,
  type V2TraderBot,
} from "@/v2/store/v2BotRosterStore";
import { STRATEGY_SHORT_NAME } from "@/lib/portfolio-dashboard";
import { BOT_ICON_KEYS, BOT_ICON_MAP, BotAvatarBadge } from "./BotAvatarBadge";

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
 * 新增／編輯 Bot 交易員彈窗（對標 NOFX TraderConfigModal）
 * - 可自訂名稱、角色備忘、12 款精工幾何圖示、8 色金融色標
 * - 將策略指派給該 Bot 執行（或先設為待命閒置）
 * - 遵守 omnikit-mobile-web：表單彈窗禁止點暗幕誤關、按鈕寫具體動作
 */
export function BotEditorModal({
  editingBot,
  availableStrategies,
  onClose,
}: BotEditorModalProps) {
  const bots = useV2BotRosterStore((s) => s.bots);
  const createBot = useV2BotRosterStore((s) => s.createBot);
  const updateBot = useV2BotRosterStore((s) => s.updateBot);
  const deleteBot = useV2BotRosterStore((s) => s.deleteBot);

  const [name, setName] = useState(editingBot?.name ?? "");
  const [role, setRole] = useState(editingBot?.role ?? "");
  const [icon, setIcon] = useState<BotIconKey>(editingBot?.icon ?? "cpu");
  const [color, setColor] = useState(editingBot?.color ?? BOT_COLOR_PALETTE[0].hex);
  const [strategyId, setStrategyId] = useState<string>(editingBot?.strategyId ?? "");

  const isNew = !editingBot || !editingBot.id;

  const handleSubmit = () => {
    const sid = strategyId || null;
    if (isNew) {
      createBot({
        name: name.trim() || `Agent #${bots.length + 1}`,
        role: role.trim() || "自主策略交易員",
        icon,
        color,
        strategyId: sid,
      });
    } else {
      updateBot(editingBot.id, {
        name: name.trim() || editingBot.name,
        role: role.trim() || editingBot.role,
        icon,
        color,
        strategyId: sid,
      });
    }
    onClose();
  };

  const handleDelete = () => {
    if (!editingBot) return;
    deleteBot(editingBot.id);
    onClose();
  };

  return createPortal(
    <div
      className="fixed inset-0 z-[95] flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label={isNew ? "新增交易員 Bot" : `編輯 ${editingBot.name}`}
    >
      {/* 禁止點暗幕誤關表單 */}
      <div className="absolute inset-0 bg-black/70 backdrop-blur-[3px]" />

      <div
        className="relative z-10 flex w-full max-w-[460px] max-h-[88dvh] flex-col overflow-hidden rounded-xl"
        style={{
          background: "var(--v2-popover)",
          border: "1px solid var(--v2-border-strong)",
          boxShadow: "0 24px 64px rgba(0, 0, 0, 0.85)",
        }}
      >
        {/* 頂部 */}
        <div
          className="flex shrink-0 items-center justify-between px-5 py-4"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
        >
          <div className="flex items-center gap-3 min-w-0">
            <BotAvatarBadge icon={icon} color={color} size="lg" statusDot={strategyId ? "running" : "idle"} />
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-foreground truncate">
                {isNew ? "聘用新 Bot 交易員" : "編輯 Bot 交易員"}
              </h2>
              <p className="text-t1 text-muted-foreground truncate">
                {name.trim() || "自訂名稱、專屬圖示並指派策略執行"}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="關閉編輯視窗"
            className="grid size-8 place-items-center rounded-md text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <X className="size-4" />
          </button>
        </div>

        {/* 表單捲動內容 */}
        <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
          <div className="space-y-1.5">
            <label className="text-t2 font-medium text-foreground/90">交易員名稱</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例：Atlas · 趨勢官、Alpha 狙擊手…"
              maxLength={28}
              className="w-full rounded-md px-3 py-2 text-t3 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
              style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
            />
          </div>

          <div className="space-y-1.5">
            <label className="text-t2 font-medium text-foreground/90">角色定位 / 備忘</label>
            <input
              type="text"
              value={role}
              onChange={(e) => setRole(e.target.value)}
              placeholder="例：專責 BTC 主動能與波段防守"
              maxLength={48}
              className="w-full rounded-md px-3 py-2 text-t3 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
              style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
            />
          </div>

          {/* 專屬圖示選擇 */}
          <div className="space-y-2">
            <label className="text-t2 font-medium text-foreground/90">專屬圖示</label>
            <div className="grid grid-cols-6 gap-1.5">
              {BOT_ICON_KEYS.map((k) => {
                const Meta = BOT_ICON_MAP[k];
                const Icon = Meta.icon;
                const on = icon === k;
                return (
                  <button
                    key={k}
                    type="button"
                    title={Meta.label}
                    onClick={() => setIcon(k)}
                    className="grid h-10 place-items-center rounded-md transition-colors cursor-pointer"
                    style={{
                      border: on ? `1px solid ${color}` : "1px solid var(--v2-border)",
                      background: on ? `${color}20` : "var(--v2-surface)",
                      color: on ? color : "var(--v2-muted)",
                    }}
                  >
                    <Icon className="size-4" strokeWidth={1.9} />
                  </button>
                );
              })}
            </div>
          </div>

          {/* 專屬色標 */}
          <div className="space-y-2">
            <label className="text-t2 font-medium text-foreground/90">識別色標（同步於權益圖與圓餅圖）</label>
            <div className="grid grid-cols-8 gap-1.5">
              {BOT_COLOR_PALETTE.map((c) => {
                const on = color.toUpperCase() === c.hex.toUpperCase();
                return (
                  <button
                    key={c.hex}
                    type="button"
                    title={c.name}
                    onClick={() => setColor(c.hex)}
                    className="grid h-8 place-items-center rounded-md cursor-pointer"
                    style={{
                      border: on ? `1.5px solid ${c.hex}` : "1px solid var(--v2-border)",
                      background: on ? `${c.hex}24` : "var(--v2-surface)",
                    }}
                  >
                    <span className="size-4 rounded-full grid place-items-center" style={{ background: c.hex }}>
                      {on && <Check className="size-2.5 text-black" strokeWidth={3} />}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 策略分配 */}
          <div className="space-y-2">
            <label className="text-t2 font-medium text-foreground/90">指派執行策略</label>
            <div className="space-y-1.5">
              <button
                type="button"
                onClick={() => setStrategyId("")}
                className="flex w-full items-center justify-between rounded-md px-3 py-2 text-left text-t2 cursor-pointer"
                style={{
                  border: strategyId === "" ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                  background: strategyId === "" ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                }}
              >
                <span className="text-foreground">暫不指派（待命閒置）</span>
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
                    className="flex w-full items-center justify-between gap-2 rounded-md px-3 py-2 text-left text-t2 cursor-pointer"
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
                        {holder ? `目前由「${holder.name}」執行（指派後自動轉交）` : `策略代號 ${st.id}`}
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
          className="flex shrink-0 items-center justify-between gap-2 px-5 py-3.5"
          style={{ borderTop: "1px solid var(--v2-border)", background: "var(--v2-sidebar)" }}
        >
          <div>
            {!isNew && (
              <button
                type="button"
                onClick={handleDelete}
                className="inline-flex items-center gap-1 rounded-md px-2.5 py-1.5 text-t2 text-down hover:bg-down/10 cursor-pointer"
              >
                <Trash2 className="size-3.5" />
                <span>移除交易員</span>
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-md px-3 py-1.5 text-t2 text-muted-foreground hover:text-foreground cursor-pointer"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              取消
            </button>
            <button
              type="button"
              onClick={handleSubmit}
              className="rounded-md px-4 py-1.5 text-t2 font-semibold cursor-pointer"
              style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
            >
              {isNew ? "建立交易員" : "儲存變更"}
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}
