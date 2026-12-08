import { create } from "zustand";
import type { LayoutNode } from "@/lib/layout-tree/types";
import type { CardId } from "@/state/layoutStore";

/** 多卡工作區顯示策略（已移除 3B Dockview，並存 3A 一屏分頁與 3C 舒展捲動） */
export type MultiCardMode = "3A" | "3C";

/** 一鍵快捷場景（含 short175 供自動化壓測，custom 代表已切換至預設佈局或自訂排版） */
export type WorkspaceScenePreset = "4cards" | "7cards" | "short175" | "custom";

const STORAGE_KEY = "catos_v2_workspace_mode_v1";

function readQueryOverrides(): { multiCardMode?: MultiCardMode; scene?: WorkspaceScenePreset } {
  if (typeof window === "undefined") return {};
  try {
    const sp = new URLSearchParams(window.location.search);
    const out: { multiCardMode?: MultiCardMode; scene?: WorkspaceScenePreset } = {};
    const multi = sp.get("multi");
    if (multi === "3A" || multi === "3C") out.multiCardMode = multi;
    const scene = sp.get("scene");
    if (scene === "4cards" || scene === "7cards" || scene === "short175") out.scene = scene;
    return out;
  } catch {
    return {};
  }
}

function loadInitialMode(): MultiCardMode {
  const query = readQueryOverrides();
  if (query.multiCardMode) return query.multiCardMode;
  if (typeof window !== "undefined") {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw === "3A" || raw === "3C") return raw;
    } catch {
      // 忽略異常儲存
    }
  }
  return "3A";
}

function persistMode(mode: MultiCardMode) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // 靜默容錯
  }
}

/** 乾淨 4 卡標準總覽（上 62:38，下 58:42） */
export function buildV2Standard4Tree(): LayoutNode {
  return {
    id: "v2-split-root",
    type: "split",
    direction: "col",
    ratio: 0.46,
    first: {
      id: "v2-split-top",
      type: "split",
      direction: "row",
      ratio: 0.62,
      first: { id: "v2-leaf-equity", type: "leaf", cardId: "equity" },
      second: { id: "v2-leaf-allocation", type: "leaf", cardId: "allocation" },
    },
    second: {
      id: "v2-split-bottom",
      type: "split",
      direction: "row",
      ratio: 0.58,
      first: { id: "v2-leaf-bots", type: "leaf", cardId: "bots" },
      second: { id: "v2-leaf-audit", type: "leaf", cardId: "activity_deck" },
    },
  };
}

/** 175px 矮卡壓測：把上排壓到約 175px，驗證 2A 自適應零削頭零截斷 */
export function buildV2Short175Tree(): LayoutNode {
  return {
    id: "v2-split-root",
    type: "split",
    direction: "col",
    ratio: 0.18,
    first: {
      id: "v2-split-top",
      type: "split",
      direction: "row",
      ratio: 0.6,
      first: { id: "v2-leaf-equity", type: "leaf", cardId: "equity" },
      second: { id: "v2-leaf-allocation", type: "leaf", cardId: "allocation" },
    },
    second: {
      id: "v2-split-bottom",
      type: "split",
      direction: "row",
      ratio: 0.58,
      first: { id: "v2-leaf-bots", type: "leaf", cardId: "bots" },
      second: { id: "v2-leaf-audit", type: "leaf", cardId: "activity_deck" },
    },
  };
}

/** 3A 一屏分頁：7 卡核心 4 格＋同格頁籤堆疊 */
export function buildV2SevenCardTabbedTree(): LayoutNode {
  return {
    id: "v2-split-root",
    type: "split",
    direction: "col",
    ratio: 0.46,
    first: {
      id: "v2-split-top",
      type: "split",
      direction: "row",
      ratio: 0.62,
      first: { id: "v2-leaf-equity", type: "leaf", cardId: "equity" },
      second: {
        id: "v2-leaf-allocation",
        type: "leaf",
        cardId: "allocation",
        tabs: ["allocation", "strategy_intents"],
        activeTab: "allocation",
      },
    },
    second: {
      id: "v2-split-bottom",
      type: "split",
      direction: "row",
      ratio: 0.58,
      first: {
        id: "v2-leaf-bots",
        type: "leaf",
        cardId: "bots",
        tabs: ["bots", "pipeline"],
        activeTab: "bots",
      },
      second: {
        id: "v2-leaf-audit",
        type: "leaf",
        cardId: "activity_deck",
        tabs: ["activity_deck", "market_watch"],
        activeTab: "activity_deck",
      },
    },
  };
}

/** 3C 舒展捲動：7 卡全展開安全高度垂直捲動畫布（首屏核心 4 卡＋往下平滑捲動看下方 3 卡） */
export function buildV2SevenCardScrollTree(): LayoutNode {
  return {
    id: "v2-scroll-outer",
    type: "split",
    direction: "col",
    ratio: 0.72,
    first: {
      id: "v2-split-root",
      type: "split",
      direction: "col",
      ratio: 0.48,
      first: {
        id: "v2-split-top",
        type: "split",
        direction: "row",
        ratio: 0.62,
        first: { id: "v2-leaf-equity", type: "leaf", cardId: "equity" },
        second: { id: "v2-leaf-allocation", type: "leaf", cardId: "allocation" },
      },
      second: {
        id: "v2-split-bottom",
        type: "split",
        direction: "row",
        ratio: 0.58,
        first: { id: "v2-leaf-bots", type: "leaf", cardId: "bots" },
        second: { id: "v2-leaf-audit", type: "leaf", cardId: "activity_deck" },
      },
    },
    second: {
      id: "v2-scroll-extra-row",
      type: "split",
      direction: "row",
      ratio: 0.36,
      first: { id: "v2-leaf-pipeline", type: "leaf", cardId: "pipeline" },
      second: {
        id: "v2-scroll-extra-right",
        type: "split",
        direction: "row",
        ratio: 0.52,
        first: { id: "v2-leaf-market-watch", type: "leaf", cardId: "market_watch" },
        second: { id: "v2-leaf-risk-guard", type: "leaf", cardId: "strategy_intents" },
      },
    },
  };
}

/** 3A 一屏分頁安全底線最小高度 */
export const MIN_HEIGHTS_3A: Partial<Record<CardId, number>> = {
  equity: 240,
  allocation: 220,
  bots: 240,
  pipeline: 220,
  activity_deck: 260,
  market_watch: 220,
  strategy_intents: 220,
  positions: 240,
  fills: 220,
  incidents: 220,
  bot_inspector: 240,
};

/** 3C 舒展捲動畫布最小高度（4 卡貼滿首屏無捲軸；7 卡時總高 ~1350px 往下平滑捲動） */
export const MIN_HEIGHTS_3C: Partial<Record<CardId, number>> = {
  equity: 450,
  allocation: 450,
  bots: 450,
  pipeline: 390,
  activity_deck: 500,
  market_watch: 390,
  strategy_intents: 390,
  positions: 440,
  fills: 380,
  incidents: 380,
  bot_inspector: 420,
};

/** 175px 矮卡測試模式最小高度覆寫 */
export const MIN_HEIGHTS_SHORT_TEST: Partial<Record<CardId, number>> = {
  equity: 150,
  allocation: 150,
  bots: 165,
  pipeline: 165,
  activity_deck: 200,
  market_watch: 160,
  strategy_intents: 160,
};

interface V2LayoutLabState {
  multiCardMode: MultiCardMode;
  activeScene: WorkspaceScenePreset;
  sceneTick: number;
  setMultiCardMode: (v: MultiCardMode) => void;
  triggerScene: (scene: WorkspaceScenePreset) => void;
  clearActiveScene: () => void;
}

const initialQuery = readQueryOverrides();

export const useV2LayoutLabStore = create<V2LayoutLabState>((set) => ({
  multiCardMode: loadInitialMode(),
  activeScene: initialQuery.scene ?? "4cards",
  sceneTick: initialQuery.scene ? 1 : 0,

  setMultiCardMode: (multiCardMode) => {
    persistMode(multiCardMode);
    set({ multiCardMode });
  },

  triggerScene: (activeScene) => {
    set((s) => ({ activeScene, sceneTick: s.sceneTick + 1 }));
  },

  clearActiveScene: () => {
    set((s) => (s.activeScene === "custom" ? s : { activeScene: "custom" }));
  },
}));
