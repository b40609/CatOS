import { create } from "zustand";

export type V2EnvMode = "local" | "demo" | "live";

/**
 * 外觀與設定的 4 種呼叫模式（使用者可即時切換試用比較）：
 * - A: 右上無暗幕快調 Popover（控制中心）＋ 統一置中雙欄設定窗 (Ctrl+,)
 * - B: 可拖曳無暗幕浮動工具窗（Figma / Blender 檢視器風格）
 * - C: 統一置中雙欄設定視窗（拖動滑桿時自動透視預覽）
 * - D: 整合進 /settings 獨立全頁設定（取消浮層）
 */
export type V2AppearanceMode = "A" | "B" | "C" | "D";

export type V2SettingsTab = "color" | "surface" | "type" | "profiles" | "system";

export type V2CardId =
  | "equity"
  | "allocation"
  | "strategies"
  | "audit"
  | "market_pulse"
  | "risk_guard";

export interface V2CardLayoutItem {
  id: V2CardId;
  visible: boolean;
  /** 12 欄系統的寬度（4..12） */
  colSpan: number;
  /** 卡片高度（px, 300..760） */
  height: number;
}

export interface V2SavedLayout {
  id: string;
  name: string;
  updatedAt: string;
  items: V2CardLayoutItem[];
}

export interface V2CardMeta {
  id: V2CardId;
  titleZh: string;
  titleEn: string;
  descZh: string;
  defaultColSpan: number;
  defaultHeight: number;
  minColSpan: number;
}

export const V2_CARD_REGISTRY: Record<V2CardId, V2CardMeta> = {
  equity: {
    id: "equity",
    titleZh: "帳戶權益",
    titleEn: "Account Equity",
    descZh: "權益曲線、週期切換、商品走勢疊加、可視化風控線與多策略聚焦",
    defaultColSpan: 8,
    defaultHeight: 430,
    minColSpan: 4,
  },
  allocation: {
    id: "allocation",
    titleZh: "資金配置總覽",
    titleEn: "Capital Allocation",
    descZh: "資金配置比例尺與多維度互動式圓餅圖",
    defaultColSpan: 4,
    defaultHeight: 430,
    minColSpan: 4,
  },
  strategies: {
    id: "strategies",
    titleZh: "Bot策略持倉",
    titleEn: "Bot Strategies & Positions",
    descZh: "多 Bot 交易員名冊、策略指派、跨 Bot 持倉拆帳與委託單明細",
    defaultColSpan: 7,
    defaultHeight: 430,
    minColSpan: 4,
  },
  audit: {
    id: "audit",
    titleZh: "系統事件日誌",
    titleEn: "System Event Log",
    descZh: "待處理異常時間軸（DEV / GATE / IDEA）與近期成交流水",
    defaultColSpan: 5,
    defaultHeight: 430,
    minColSpan: 4,
  },
  market_pulse: {
    id: "market_pulse",
    titleZh: "合約行情費率",
    titleEn: "Perp Market & Funding",
    descZh: "OKX 公開永續合約即時漲跌與資金費率一覽",
    defaultColSpan: 6,
    defaultHeight: 360,
    minColSpan: 4,
  },
  risk_guard: {
    id: "risk_guard",
    titleZh: "帳戶風控系統",
    titleEn: "Account Risk System",
    descZh: "日損門檻、槓桿使用率、實盤硬鎖與緊急停止狀態",
    defaultColSpan: 6,
    defaultHeight: 360,
    minColSpan: 4,
  },
};

export const DEFAULT_LAYOUT_ITEMS: V2CardLayoutItem[] = [
  { id: "equity", visible: true, colSpan: 8, height: 430 },
  { id: "allocation", visible: true, colSpan: 4, height: 430 },
  { id: "strategies", visible: true, colSpan: 7, height: 430 },
  { id: "audit", visible: true, colSpan: 5, height: 430 },
  { id: "market_pulse", visible: false, colSpan: 6, height: 360 },
  { id: "risk_guard", visible: false, colSpan: 6, height: 360 },
];

export const V2_SIDEBAR_DEFAULT_WIDTH = 216;
export const V2_SIDEBAR_MIN_WIDTH = 184;
export const V2_SIDEBAR_MAX_WIDTH = 340;
export const V2_SIDEBAR_FOLDED_WIDTH = 58;
export const V2_SIDEBAR_COLLAPSE_THRESHOLD = 136;

const STORAGE_ENV = "catos_v2_env_mode_v1";
const STORAGE_SIDEBAR = "catos_v2_sidebar_v1";
const STORAGE_LAYOUT = "catos_v2_layout_v1";
const STORAGE_SAVED_LAYOUTS = "catos_v2_saved_layouts_v1";
const STORAGE_APPEARANCE_MODE = "catos_v2_appearance_mode_v1";

function loadAppearanceMode(): V2AppearanceMode {
  if (typeof window === "undefined") return "A";
  const v = localStorage.getItem(STORAGE_APPEARANCE_MODE);
  if (v === "A" || v === "B" || v === "C" || v === "D") return v;
  return "A";
}

interface SidebarPersist {
  collapsed: boolean;
  width: number;
  openGroups: Record<string, boolean>;
}

const DEFAULT_OPEN_GROUPS: Record<string, boolean> = {
  execution: true,
  research: true,
  market: true,
  intel: false,
};

function loadEnv(): V2EnvMode {
  if (typeof window === "undefined") return "demo";
  const v = localStorage.getItem(STORAGE_ENV);
  if (v === "local" || v === "demo" || v === "live") return v;
  return "demo";
}

function loadSidebar(): SidebarPersist {
  const fallback: SidebarPersist = {
    collapsed: false,
    width: V2_SIDEBAR_DEFAULT_WIDTH,
    openGroups: { ...DEFAULT_OPEN_GROUPS },
  };
  if (typeof window === "undefined") return fallback;
  try {
    const raw = localStorage.getItem(STORAGE_SIDEBAR);
    if (!raw) return fallback;
    const p = JSON.parse(raw) as Partial<SidebarPersist>;
    const w =
      typeof p.width === "number" && p.width >= V2_SIDEBAR_MIN_WIDTH && p.width <= V2_SIDEBAR_MAX_WIDTH
        ? p.width
        : V2_SIDEBAR_DEFAULT_WIDTH;
    return {
      collapsed: Boolean(p.collapsed),
      width: w,
      openGroups: { ...DEFAULT_OPEN_GROUPS, ...(p.openGroups ?? {}) },
    };
  } catch {
    return fallback;
  }
}

function normalizeItems(raw: unknown): V2CardLayoutItem[] {
  if (!Array.isArray(raw)) return DEFAULT_LAYOUT_ITEMS.map((x) => ({ ...x }));
  const seen = new Set<V2CardId>();
  const out: V2CardLayoutItem[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const rec = item as Partial<V2CardLayoutItem>;
    if (!rec.id || !(rec.id in V2_CARD_REGISTRY) || seen.has(rec.id)) continue;
    seen.add(rec.id);
    const meta = V2_CARD_REGISTRY[rec.id];
    out.push({
      id: rec.id,
      visible: typeof rec.visible === "boolean" ? rec.visible : true,
      colSpan: Math.max(meta.minColSpan, Math.min(12, Math.round(Number(rec.colSpan) || meta.defaultColSpan))),
      height: Math.max(300, Math.min(760, Math.round(Number(rec.height) || meta.defaultHeight))),
    });
  }
  for (const def of DEFAULT_LAYOUT_ITEMS) {
    if (!seen.has(def.id)) out.push({ ...def, visible: false });
  }
  return out;
}

function loadLayout(): V2CardLayoutItem[] {
  if (typeof window === "undefined") return DEFAULT_LAYOUT_ITEMS.map((x) => ({ ...x }));
  try {
    const raw = localStorage.getItem(STORAGE_LAYOUT);
    return raw ? normalizeItems(JSON.parse(raw)) : DEFAULT_LAYOUT_ITEMS.map((x) => ({ ...x }));
  } catch {
    return DEFAULT_LAYOUT_ITEMS.map((x) => ({ ...x }));
  }
}

function loadSavedLayouts(): V2SavedLayout[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(STORAGE_SAVED_LAYOUTS);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.map((x) => ({
      id: String(x.id ?? `layout-${Date.now()}`),
      name: String(x.name ?? "自訂排版"),
      updatedAt: String(x.updatedAt ?? ""),
      items: normalizeItems(x.items),
    }));
  } catch {
    return [];
  }
}

interface V2WorkspaceStore {
  envMode: V2EnvMode;
  setEnvMode: (mode: V2EnvMode) => void;

  /** 跨卡片策略焦點聯動（點擊策略卡或圓餅切片時高亮） */
  focusedStrategyId: string | null;
  setFocusedStrategyId: (id: string | null) => void;

  /** 側邊欄 */
  sidebarCollapsed: boolean;
  sidebarWidth: number;
  openGroups: Record<string, boolean>;
  setSidebarCollapsed: (v: boolean) => void;
  toggleSidebarCollapsed: () => void;
  setSidebarWidth: (w: number) => void;
  resetSidebarWidth: () => void;
  toggleGroup: (key: string) => void;

  /** Dashboard 自訂排版 */
  editMode: boolean;
  setEditMode: (v: boolean) => void;
  layoutItems: V2CardLayoutItem[];
  savedLayouts: V2SavedLayout[];
  activeLayoutId: string | null;
  toggleCardVisible: (id: V2CardId) => void;
  updateCardSize: (id: V2CardId, patch: { colSpan?: number; height?: number }) => void;
  swapOrMoveCards: (fromId: V2CardId, toId: V2CardId) => void;
  resetLayoutDefault: () => void;
  saveLayoutPreset: (name: string) => V2SavedLayout;
  applySavedLayout: (id: string) => void;
  deleteSavedLayout: (id: string) => void;
  exportLayoutSnapshot: () => string;
  importLayoutSnapshot: (snapshot: string) => void;

  /** 浮層與設定呼叫模式（全站單一互斥管理） */
  appearanceMode: V2AppearanceMode;
  setAppearanceMode: (mode: V2AppearanceMode) => void;
  personalizationOpen: boolean;
  setPersonalizationOpen: (open: boolean) => void;
  settingsModalOpen: boolean;
  settingsTab: V2SettingsTab;
  openSettingsModal: (tab?: V2SettingsTab) => void;
  setSettingsModalOpen: (open: boolean) => void;
  setSettingsTab: (tab: V2SettingsTab) => void;
  notificationsOpen: boolean;
  setNotificationsOpen: (open: boolean) => void;
  commandPaletteOpen: boolean;
  setCommandPaletteOpen: (open: boolean) => void;
  closeAllOverlays: () => void;
}

const initSidebar = loadSidebar();

function saveSidebarState(s: SidebarPersist) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_SIDEBAR, JSON.stringify(s));
  } catch {}
}

function saveLayoutItems(items: V2CardLayoutItem[]) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_LAYOUT, JSON.stringify(items));
  } catch {}
}

function saveLayoutsList(list: V2SavedLayout[]) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_SAVED_LAYOUTS, JSON.stringify(list));
  } catch {}
}

export const useV2WorkspaceStore = create<V2WorkspaceStore>((set, get) => ({
  envMode: loadEnv(),
  setEnvMode: (mode) => {
    set({ envMode: mode, focusedStrategyId: null });
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem(STORAGE_ENV, mode);
      } catch {}
    }
  },

  focusedStrategyId: null,
  setFocusedStrategyId: (id) => set({ focusedStrategyId: id }),

  sidebarCollapsed: initSidebar.collapsed,
  sidebarWidth: initSidebar.width,
  openGroups: initSidebar.openGroups,

  setSidebarCollapsed: (collapsed) => {
    set({ sidebarCollapsed: collapsed });
    const s = get();
    saveSidebarState({ collapsed, width: s.sidebarWidth, openGroups: s.openGroups });
  },

  toggleSidebarCollapsed: () => {
    const next = !get().sidebarCollapsed;
    get().setSidebarCollapsed(next);
  },

  setSidebarWidth: (width) => {
    const clamped = Math.max(V2_SIDEBAR_MIN_WIDTH, Math.min(V2_SIDEBAR_MAX_WIDTH, Math.round(width)));
    set({ sidebarWidth: clamped });
    const s = get();
    saveSidebarState({ collapsed: s.sidebarCollapsed, width: clamped, openGroups: s.openGroups });
  },

  resetSidebarWidth: () => {
    set({ sidebarWidth: V2_SIDEBAR_DEFAULT_WIDTH, sidebarCollapsed: false });
    const s = get();
    saveSidebarState({ collapsed: false, width: V2_SIDEBAR_DEFAULT_WIDTH, openGroups: s.openGroups });
  },

  toggleGroup: (key) => {
    const nextGroups = { ...get().openGroups, [key]: !get().openGroups[key] };
    set({ openGroups: nextGroups });
    const s = get();
    saveSidebarState({ collapsed: s.sidebarCollapsed, width: s.sidebarWidth, openGroups: nextGroups });
  },

  editMode: false,
  setEditMode: (editMode) =>
    set((s) => ({
      editMode,
      personalizationOpen: editMode ? false : s.personalizationOpen,
      notificationsOpen: editMode ? false : s.notificationsOpen,
      settingsModalOpen: editMode ? false : s.settingsModalOpen,
      commandPaletteOpen: editMode ? false : s.commandPaletteOpen,
    })),
  layoutItems: loadLayout(),
  savedLayouts: loadSavedLayouts(),
  activeLayoutId: null,

  toggleCardVisible: (id) => {
    const next = get().layoutItems.map((it) => (it.id === id ? { ...it, visible: !it.visible } : it));
    saveLayoutItems(next);
    set({ layoutItems: next, activeLayoutId: null });
  },

  updateCardSize: (id, patch) => {
    const meta = V2_CARD_REGISTRY[id];
    const next = get().layoutItems.map((it) => {
      if (it.id !== id) return it;
      return {
        ...it,
        colSpan:
          patch.colSpan !== undefined
            ? Math.max(meta.minColSpan, Math.min(12, Math.round(patch.colSpan)))
            : it.colSpan,
        height:
          patch.height !== undefined
            ? Math.max(300, Math.min(760, Math.round(patch.height)))
            : it.height,
      };
    });
    saveLayoutItems(next);
    set({ layoutItems: next, activeLayoutId: null });
  },

  swapOrMoveCards: (fromId, toId) => {
    if (fromId === toId) return;
    const list = [...get().layoutItems];
    const fromIdx = list.findIndex((x) => x.id === fromId);
    const toIdx = list.findIndex((x) => x.id === toId);
    if (fromIdx < 0 || toIdx < 0) return;
    // 互換位置（保留各自卡片設定或直覺互換格位）
    const temp = list[fromIdx];
    list[fromIdx] = list[toIdx];
    list[toIdx] = temp;
    saveLayoutItems(list);
    set({ layoutItems: list, activeLayoutId: null });
  },

  resetLayoutDefault: () => {
    const next = DEFAULT_LAYOUT_ITEMS.map((x) => ({ ...x }));
    saveLayoutItems(next);
    set({ layoutItems: next, activeLayoutId: null });
  },

  saveLayoutPreset: (name) => {
    const trimmed = name.trim() || `自訂排版 ${get().savedLayouts.length + 1}`;
    const item: V2SavedLayout = {
      id: `layout-${Date.now()}`,
      name: trimmed,
      updatedAt: new Date().toISOString().slice(0, 16).replace("T", " "),
      items: get().layoutItems.map((x) => ({ ...x })),
    };
    const nextList = [item, ...get().savedLayouts];
    saveLayoutsList(nextList);
    set({ savedLayouts: nextList, activeLayoutId: item.id });
    return item;
  },

  applySavedLayout: (id) => {
    const found = get().savedLayouts.find((x) => x.id === id);
    if (!found) return;
    const next = found.items.map((x) => ({ ...x }));
    saveLayoutItems(next);
    set({ layoutItems: next, activeLayoutId: id });
  },

  deleteSavedLayout: (id) => {
    const nextList = get().savedLayouts.filter((x) => x.id !== id);
    saveLayoutsList(nextList);
    set((s) => ({
      savedLayouts: nextList,
      activeLayoutId: s.activeLayoutId === id ? null : s.activeLayoutId,
    }));
  },

  exportLayoutSnapshot: () => JSON.stringify(get().layoutItems),

  importLayoutSnapshot: (snapshot) => {
    try {
      const next = normalizeItems(JSON.parse(snapshot));
      saveLayoutItems(next);
      set({ layoutItems: next, activeLayoutId: null });
    } catch {}
  },

  appearanceMode: loadAppearanceMode(),
  setAppearanceMode: (appearanceMode) => {
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem(STORAGE_APPEARANCE_MODE, appearanceMode);
      } catch {}
    }
    set({ appearanceMode });
  },

  personalizationOpen: false,
  setPersonalizationOpen: (open) =>
    set((s) => ({
      personalizationOpen: open,
      notificationsOpen: open ? false : s.notificationsOpen,
      editMode: open ? false : s.editMode,
      settingsModalOpen: open ? false : s.settingsModalOpen,
      commandPaletteOpen: open ? false : s.commandPaletteOpen,
    })),

  settingsModalOpen: false,
  settingsTab: "surface",
  openSettingsModal: (tab) =>
    set((s) => ({
      settingsModalOpen: true,
      settingsTab: tab ?? s.settingsTab,
      personalizationOpen: false,
      notificationsOpen: false,
      editMode: false,
      commandPaletteOpen: false,
    })),
  setSettingsModalOpen: (open) =>
    set((s) => ({
      settingsModalOpen: open,
      personalizationOpen: open ? false : s.personalizationOpen,
      notificationsOpen: open ? false : s.notificationsOpen,
      editMode: open ? false : s.editMode,
      commandPaletteOpen: open ? false : s.commandPaletteOpen,
    })),
  setSettingsTab: (settingsTab) => set({ settingsTab }),

  notificationsOpen: false,
  setNotificationsOpen: (open) =>
    set((s) => ({
      notificationsOpen: open,
      personalizationOpen: open ? false : s.personalizationOpen,
      editMode: open ? false : s.editMode,
      settingsModalOpen: open ? false : s.settingsModalOpen,
      commandPaletteOpen: open ? false : s.commandPaletteOpen,
    })),

  commandPaletteOpen: false,
  setCommandPaletteOpen: (open) =>
    set((s) => ({
      commandPaletteOpen: open,
      personalizationOpen: open ? false : s.personalizationOpen,
      notificationsOpen: open ? false : s.notificationsOpen,
      editMode: open ? false : s.editMode,
      settingsModalOpen: open ? false : s.settingsModalOpen,
    })),

  closeAllOverlays: () =>
    set({
      commandPaletteOpen: false,
      personalizationOpen: false,
      settingsModalOpen: false,
      notificationsOpen: false,
      editMode: false,
    }),
}));
