import { create } from "zustand";

export type BotIconKey =
  | "shield"
  | "compass"
  | "radar"
  | "zap"
  | "gem"
  | "crown"
  | "flame"
  | "target"
  | "cpu"
  | "orbit"
  | "anchor"
  | "scale";

/**
 * V2 Bot 顯示外觀名冊（僅存於瀏覽器 localStorage，用於自訂每台真實 Bot 的名稱、角色、圖示與識別色，不影響後端策略執行）。
 */
export const BOT_APPEARANCE_STORAGE_NOTICE =
  "顯示名稱、角色、圖示與顏色儲存於本機瀏覽器，不影響後端策略與下單";

/** 向後相容別名 */
export const LOCAL_VIEW_GROUP_STORAGE_NOTICE = BOT_APPEARANCE_STORAGE_NOTICE;

export interface V2TraderBot {
  id: string;
  name: string;
  role: string;
  icon: BotIconKey;
  color: string;
  /** 對應的後端策略 ID */
  strategyId: string | null;
  isDefault?: boolean;
  createdAt: string;
}

export function getDefaultBotProfile(strategyId: string): V2TraderBot | undefined {
  return DEFAULT_TRADER_BOTS.find((b) => b.strategyId === strategyId);
}

/** 依後端策略 ID 解析該台 Bot 的顯示外觀（優先讀使用者自訂，其次原廠預設，最後回退後端原名） */
export function resolveBotDisplayProfile(
  strategyId: string,
  bots: V2TraderBot[],
  fallback: { label: string; role?: string; color?: string }
): V2TraderBot {
  const custom = bots.find((b) => b.strategyId === strategyId);
  if (custom) return custom;
  const preset = getDefaultBotProfile(strategyId);
  if (preset) return preset;
  return {
    id: "",
    name: fallback.label,
    role: fallback.role?.trim() || "策略執行 Bot",
    icon: "cpu",
    color: fallback.color || BOT_COLOR_PALETTE[0].hex,
    strategyId,
    createdAt: "",
  };
}

export const BOT_COLOR_PALETTE = [
  { name: "香檳金", hex: "#C8A96E" },
  { name: "冰湖藍", hex: "#6EA8E5" },
  { name: "琥珀金", hex: "#DF9452" },
  { name: "蘇黎世翠", hex: "#35B37E" },
  { name: "青晶", hex: "#4CC3D1" },
  { name: "鉑晶銀", hex: "#B9C2CF" },
  { name: "玫瑰紅", hex: "#DC6A7D" },
  { name: "霧鋼藍", hex: "#8B9BB4" },
] as const;

export const DEFAULT_TRADER_BOTS: V2TraderBot[] = [
  {
    id: "bot-atlas",
    name: "Atlas · 趨勢官",
    role: "BTC 單幣多尺度趨勢交易員",
    icon: "compass",
    color: "#C8A96E",
    strategyId: "core_tsmom_1d",
    isDefault: true,
    createdAt: "2026-12-08",
  },
  {
    id: "bot-orion",
    name: "Orion · 突破手",
    role: "九幣唐奇安通道突破交易員",
    icon: "radar",
    color: "#6EA8E5",
    strategyId: "donchian_ens_9",
    isDefault: true,
    createdAt: "2026-12-08",
  },
  {
    id: "bot-polaris",
    name: "Polaris · 輪動官",
    role: "十幣強弱跨截面動能交易員",
    icon: "orbit",
    color: "#DF9452",
    strategyId: "xsmom_14d_stagger7",
    isDefault: true,
    createdAt: "2026-12-08",
  },
  {
    id: "bot-vault",
    name: "Vault · 收租管家",
    role: "現貨對沖永續資金費套利員",
    icon: "shield",
    color: "#35B37E",
    strategyId: "carry_3_spot_swap",
    isDefault: true,
    createdAt: "2026-12-08",
  },
];

const STORAGE_BOTS_KEY = "catos_v2_trader_bots_v1";
const STORAGE_BOTS_AMBER_MIGRATED_KEY = "catos_v2_bots_polaris_amber_v1";

function loadInitialBots(): V2TraderBot[] {
  if (typeof window === "undefined") return DEFAULT_TRADER_BOTS.map((b) => ({ ...b }));
  try {
    const raw = localStorage.getItem(STORAGE_BOTS_KEY);
    const migrated = localStorage.getItem(STORAGE_BOTS_AMBER_MIGRATED_KEY) === "1";
    if (!raw) {
      if (!migrated) localStorage.setItem(STORAGE_BOTS_AMBER_MIGRATED_KEY, "1");
      return DEFAULT_TRADER_BOTS.map((b) => ({ ...b }));
    }
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed) || parsed.length === 0) {
      if (!migrated) localStorage.setItem(STORAGE_BOTS_AMBER_MIGRATED_KEY, "1");
      return DEFAULT_TRADER_BOTS.map((b) => ({ ...b }));
    }
    // 一次性預設升級：僅將尚未被使用者自訂過之原廠 Polaris 舊紫色 (#9E8CE8) 平滑升級為琥珀金 (#DF9452)
    if (!migrated) {
      let changed = false;
      const upgraded = parsed.map((b: V2TraderBot) => {
        if (
          b &&
          (b.id === "bot-polaris" || (b.isDefault && b.strategyId === "xsmom_14d_stagger7")) &&
          typeof b.color === "string" &&
          b.color.toUpperCase() === "#9E8CE8"
        ) {
          changed = true;
          return { ...b, color: "#DF9452" };
        }
        return b;
      });
      if (changed) {
        localStorage.setItem(STORAGE_BOTS_KEY, JSON.stringify(upgraded));
      }
      localStorage.setItem(STORAGE_BOTS_AMBER_MIGRATED_KEY, "1");
      return upgraded;
    }
    return parsed;
  } catch {
    return DEFAULT_TRADER_BOTS.map((b) => ({ ...b }));
  }
}

function persistBots(list: V2TraderBot[]) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_BOTS_KEY, JSON.stringify(list));
    localStorage.setItem(STORAGE_BOTS_AMBER_MIGRATED_KEY, "1");
  } catch {}
}

interface V2BotRosterStore {
  bots: V2TraderBot[];
  createBot: (input: Omit<V2TraderBot, "id" | "createdAt">) => V2TraderBot;
  updateBot: (id: string, patch: Partial<Omit<V2TraderBot, "id">>) => void;
  upsertBotAppearance: (
    strategyId: string,
    patch: { name: string; role: string; icon: BotIconKey; color: string }
  ) => V2TraderBot;
  resetBotAppearance: (strategyId: string) => void;
  assignStrategy: (botId: string, strategyId: string | null) => void;
  deleteBot: (id: string) => void;
  restoreBot: (bot: V2TraderBot) => void;
  resetDefaults: () => void;
  getBotByStrategy: (strategyId: string) => V2TraderBot | undefined;
}

export const useV2BotRosterStore = create<V2BotRosterStore>((set, get) => ({
  bots: loadInitialBots(),

  createBot: (input) => {
    const bot: V2TraderBot = {
      ...input,
      id: `bot-${Date.now().toString(36)}`,
      name: input.name.trim() || `Bot #${get().bots.length + 1}`,
      role: input.role.trim() || "策略執行 Bot",
      createdAt: new Date().toISOString().slice(0, 10),
    };
    // 若指派了已被其他 Bot 佔用的策略，自動將原佔用者轉為待命（避免策略重複分身混淆）
    const next = [
      bot,
      ...get().bots.map((b) =>
        bot.strategyId && b.strategyId === bot.strategyId ? { ...b, strategyId: null } : b
      ),
    ];
    persistBots(next);
    set({ bots: next });
    return bot;
  },

  updateBot: (id, patch) => {
    const nextStrat = patch.strategyId;
    const next = get().bots.map((b) => {
      if (b.id === id) {
        return {
          ...b,
          ...patch,
          name: patch.name !== undefined ? patch.name.trim() || b.name : b.name,
        };
      }
      if (nextStrat && b.strategyId === nextStrat) {
        return { ...b, strategyId: null };
      }
      return b;
    });
    persistBots(next);
    set({ bots: next });
  },

  upsertBotAppearance: (strategyId, patch) => {
    const existing = get().bots.find((b) => b.strategyId === strategyId);
    if (existing) {
      const updated: V2TraderBot = {
        ...existing,
        name: patch.name.trim() || existing.name,
        role: patch.role.trim() || existing.role,
        icon: patch.icon,
        color: patch.color,
      };
      const next = get().bots.map((b) => (b.id === existing.id ? updated : b));
      persistBots(next);
      set({ bots: next });
      return updated;
    }
    const created: V2TraderBot = {
      id: `bot-${Date.now().toString(36)}`,
      name: patch.name.trim() || strategyId,
      role: patch.role.trim() || "策略執行 Bot",
      icon: patch.icon,
      color: patch.color,
      strategyId,
      createdAt: new Date().toISOString().slice(0, 10),
    };
    const next = [...get().bots, created];
    persistBots(next);
    set({ bots: next });
    return created;
  },

  resetBotAppearance: (strategyId) => {
    const preset = getDefaultBotProfile(strategyId);
    const current = get().bots;
    let next: V2TraderBot[];
    if (preset) {
      const hasExisting = current.some((b) => b.strategyId === strategyId || b.id === preset.id);
      next = hasExisting
        ? current.map((b) => (b.strategyId === strategyId || b.id === preset.id ? { ...preset } : b))
        : [...current, { ...preset }];
    } else {
      next = current.filter((b) => b.strategyId !== strategyId);
    }
    persistBots(next);
    set({ bots: next });
  },

  assignStrategy: (botId, strategyId) => {
    get().updateBot(botId, { strategyId });
  },

  deleteBot: (id) => {
    const next = get().bots.filter((b) => b.id !== id);
    persistBots(next);
    set({ bots: next });
  },

  restoreBot: (bot) => {
    const exists = get().bots.some((b) => b.id === bot.id);
    if (exists) return;
    const next = [bot, ...get().bots];
    persistBots(next);
    set({ bots: next });
  },

  resetDefaults: () => {
    const next = DEFAULT_TRADER_BOTS.map((b) => ({ ...b }));
    persistBots(next);
    set({ bots: next });
  },

  getBotByStrategy: (strategyId) => get().bots.find((b) => b.strategyId === strategyId),
}));
