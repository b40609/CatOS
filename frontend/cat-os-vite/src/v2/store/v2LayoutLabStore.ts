import { create } from "zustand";
import type { LayoutNode } from "@/lib/layout-tree/types";
import type { CardId } from "@/state/layoutStore";

/** 軸 1：外框留白與面板接縫風格（1A 1px 貼邊 / 1B 6px 精工中隙 / 1C 10px 曜石大圓角） */
export type SeamAxisVersion = "1A" | "1B" | "1C";

/** 軸 2：卡片隨寬高縮放引擎 */
export type ScaleAxisVersion = "2A" | "2B";

/** 軸 3：多卡片（6–7 張全開）工作區架構 */
export type MultiCardAxisVersion = "3A" | "3B" | "3C";

/** 一鍵壓測場景 */
export type LabScenePreset = "4cards" | "7cards" | "short175";

const STORAGE_KEY = "catos_v2_layout_lab_v2";

interface PersistedLab {
  seamAxis: SeamAxisVersion;
  scaleAxis: ScaleAxisVersion;
  multiCardAxis: MultiCardAxisVersion;
}

const DEFAULT_LAB: PersistedLab = {
  seamAxis: "1C",
  scaleAxis: "2A",
  multiCardAxis: "3A",
};

function normalizeSeam(v: string | null | undefined): SeamAxisVersion | undefined {
  if (v === "1A" || v === "1B" || v === "1C") return v;
  if (v === "legacy") return "1C";
  return undefined;
}

function readQueryOverrides(): Partial<PersistedLab> & { scene?: LabScenePreset } {
  if (typeof window === "undefined") return {};
  try {
    const sp = new URLSearchParams(window.location.search);
    const out: Partial<PersistedLab> & { scene?: LabScenePreset } = {};
    const seam = normalizeSeam(sp.get("seam"));
    if (seam) out.seamAxis = seam;
    const scale = sp.get("scale");
    if (scale === "2A" || scale === "2B") out.scaleAxis = scale;
    const multi = sp.get("multi");
    if (multi === "3A" || multi === "3B" || multi === "3C") out.multiCardAxis = multi;
    const scene = sp.get("scene");
    if (scene === "4cards" || scene === "7cards" || scene === "short175") out.scene = scene;
    return out;
  } catch {
    return {};
  }
}

function loadInitialLab(): PersistedLab {
  const query = readQueryOverrides();
  let base: PersistedLab = { ...DEFAULT_LAB };
  if (typeof window !== "undefined") {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const p = JSON.parse(raw) as Partial<PersistedLab>;
        const seam = normalizeSeam(p.seamAxis);
        if (seam) base.seamAxis = seam;
        if (p.scaleAxis === "2A" || p.scaleAxis === "2B") {
          base.scaleAxis = p.scaleAxis;
        }
        if (p.multiCardAxis === "3A" || p.multiCardAxis === "3B" || p.multiCardAxis === "3C") {
          base.multiCardAxis = p.multiCardAxis;
        }
      }
    } catch {
      // 忽略異常儲存內容
    }
  }
  return {
    seamAxis: query.seamAxis ?? base.seamAxis,
    scaleAxis: query.scaleAxis ?? base.scaleAxis,
    multiCardAxis: query.multiCardAxis ?? base.multiCardAxis,
  };
}

function persistLab(data: PersistedLab) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch {
    // 靜默容錯
  }
}

/** 乾淨 4 卡標準總覽（上 64:36，下 58:42） */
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

/** 175px 矮卡壓測：把上排壓到約 175px（~0.18 比例），驗證圓餅與帳戶權益零削頭零截斷 */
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

/** 3A 專屬：7 卡核心 4 格＋同格頁籤堆疊（全 7 卡一屏滿高可讀，一鍵切頁籤或拖曳拆分） */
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
      first: {
        id: "v2-leaf-equity",
        type: "leaf",
        cardId: "equity",
      },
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

/** 3C 專屬：7 卡全展開安全高度垂直捲動畫布（無頁籤，首屏核心 4 卡佔 72%＋往下平滑捲動看下方 3 卡） */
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

/** 3A 合理安全底線最小高度（配合 Tab Stack，平時 4 格滿屏、極端多層才捲動） */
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

/** 3C 安全高度垂直捲動畫布（4 卡貼滿首屏無捲軸；7 卡時總高 ~1360px，首屏完整 4 卡＋往下平滑捲動看下方 3 卡） */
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

/** 175px 矮卡測試模式最小高度覆寫（允許將上排壓縮至 175px 做二維縮放壓測） */
export const MIN_HEIGHTS_SHORT_TEST: Partial<Record<CardId, number>> = {
  equity: 150,
  allocation: 150,
  bots: 165,
  pipeline: 165,
  activity_deck: 200,
  market_watch: 160,
  strategy_intents: 160,
};

interface V2LayoutLabState extends PersistedLab {
  activeScene: LabScenePreset;
  /** 每次觸發一鍵場景時遞增，驅動 3A / 3B / 3C 同步套用 */
  sceneTick: number;
  setSeamAxis: (v: SeamAxisVersion) => void;
  setScaleAxis: (v: ScaleAxisVersion) => void;
  setMultiCardAxis: (v: MultiCardAxisVersion) => void;
  triggerScene: (scene: LabScenePreset) => void;
  resetDefaults: () => void;
}

const initialLab = loadInitialLab();
const initialQueryScene = readQueryOverrides().scene ?? "4cards";

export const useV2LayoutLabStore = create<V2LayoutLabState>((set, get) => ({
  ...initialLab,
  activeScene: initialQueryScene,
  sceneTick: readQueryOverrides().scene ? 1 : 0,

  setSeamAxis: (seamAxis) => {
    set({ seamAxis });
    const s = get();
    persistLab({ seamAxis, scaleAxis: s.scaleAxis, multiCardAxis: s.multiCardAxis });
  },

  setScaleAxis: (scaleAxis) => {
    set({ scaleAxis });
    const s = get();
    persistLab({ seamAxis: s.seamAxis, scaleAxis, multiCardAxis: s.multiCardAxis });
  },

  setMultiCardAxis: (multiCardAxis) => {
    set({ multiCardAxis });
    const s = get();
    persistLab({ seamAxis: s.seamAxis, scaleAxis: s.scaleAxis, multiCardAxis });
  },

  triggerScene: (activeScene) => {
    set((s) => ({ activeScene, sceneTick: s.sceneTick + 1 }));
  },

  resetDefaults: () => {
    persistLab(DEFAULT_LAB);
    set((s) => ({
      ...DEFAULT_LAB,
      activeScene: "4cards",
      sceneTick: s.sceneTick + 1,
    }));
  },
}));
