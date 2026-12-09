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
 * V2 本機檢視分組名冊（僅存於瀏覽器 localStorage，不建立或控制任何後端真實交易 Bot）。
 * 用於在總覽畫面自訂檢視分組名稱、圖示、顏色與關聯既有後端策略實例。
 */
export const LOCAL_VIEW_GROUP_STORAGE_NOTICE =
  "本機檢視分組（僅儲存於瀏覽器，不建立真實交易 Bot）";

export interface V2TraderBot {
  id: string;
  name: string;
  role: string;
  icon: BotIconKey;
  color: string;
  /** 關聯檢視的既有後端策略 ID（null 代表目前僅本機標籤、未關聯策略） */
  strategyId: string | null;
  isDefault?: boolean;
  createdAt: string;
}

export const BOT_COLOR_PALETTE = [
  { name: "香檳金", hex: "#C8A96E" },
  { name: "冰湖藍", hex: "#6EA8E5" },
  { name: "星雲紫", hex: "#9E8CE8" },
  { name: "蘇黎世翠", hex: "#35B37E" },
  { name: "琥珀銅", hex: "#DF9452" },
  { name: "青晶", hex: "#4CC3D1" },
  { name: "玫瑰紅", hex: "#DC6A7D" },
  { name: "鉑晶銀", hex: "#B9C2CF" },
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
    color: "#9E8CE8",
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

function loadInitialBots(): V2TraderBot[] {
  if (typeof window === "undefined") return DEFAULT_TRADER_BOTS.map((b) => ({ ...b }));
  try {
    const raw = localStorage.getItem(STORAGE_BOTS_KEY);
    if (!raw) return DEFAULT_TRADER_BOTS.map((b) => ({ ...b }));
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed) || parsed.length === 0) {
      return DEFAULT_TRADER_BOTS.map((b) => ({ ...b }));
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
  } catch {}
}

interface V2BotRosterStore {
  bots: V2TraderBot[];
  createBot: (input: Omit<V2TraderBot, "id" | "createdAt">) => V2TraderBot;
  updateBot: (id: string, patch: Partial<Omit<V2TraderBot, "id">>) => void;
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
      name: input.name.trim() || `檢視分組 #${get().bots.length + 1}`,
      role: input.role.trim() || "本機檢視分組",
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
