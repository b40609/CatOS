import { create } from "zustand";

export type V2EnvMode = "local" | "demo" | "live";

/**
 * 設定中心主分頁（環境與系統總管為主，外觀個人化收斂為單一分頁）：
 * - connection：本機服務、資料源與 OKX 模擬盤環境就緒度
 * - risk：四大策略組合 vs 單幣 Bot 風控基準對照（唯讀總覽＋導向調整頁）
 * - ops：排程器、SoakGuard 日結守護、單幣 Guardian、情報掃描器與推播通道
 * - mcp：AI Agent stdio MCP 設定片段、strategies/ 目錄與核准鏈狀態
 * - appearance：外觀與顯示（內含色彩／材質／字體／外觀場景子頁籤＋浮動預覽窗）
 */
export type V2SettingsTab = "connection" | "risk" | "ops" | "mcp" | "appearance";

export type V2AppearanceSubTab = "color" | "surface" | "type" | "profiles";

export type V2StrategyTab = "catalog" | "demo" | "local";
export type V2StrategyTabInput = V2StrategyTab | "portfolio";

/**
 * 頂欄通知鈴鐺紅底數字徽章觸發範圍（預設僅對致命告警顯示數字）：
 * - critical：僅致命故障／鎖定（Kill-Switch、日損鎖定、斷線、未保護／逾時、日結鏈異常）顯示紅底數字；一般警告以琥珀微點提示
 * - alerts：全部系統告警（致命＋一般警告）均顯示紅底數字
 * - all：系統告警＋情報引擎開啟中市場異動卡數，全部計入紅底數字
 */
export type V2NotificationBadgeScope = "critical" | "alerts" | "all";

export function resolveStrategyTab(input?: V2StrategyTabInput | string | null): V2StrategyTab | null {
  if (!input) return null;
  if (input === "demo" || input === "local") return input;
  return "catalog";
}

/** 向下相容舊呼叫端傳入之分頁鍵值 */
export type V2SettingsTabInput = V2SettingsTab | V2AppearanceSubTab | "system";

export function resolveSettingsTarget(input?: V2SettingsTabInput): {
  tab: V2SettingsTab;
  appearanceSubTab?: V2AppearanceSubTab;
} {
  if (!input || input === "system" || input === "connection") {
    return { tab: "connection" };
  }
  if (input === "risk" || input === "ops" || input === "mcp" || input === "appearance") {
    return { tab: input };
  }
  return { tab: "appearance", appearanceSubTab: input };
}

export const V2_SIDEBAR_DEFAULT_WIDTH = 216;
export const V2_SIDEBAR_MIN_WIDTH = 184;
export const V2_SIDEBAR_MAX_WIDTH = 340;
export const V2_SIDEBAR_FOLDED_WIDTH = 58;
export const V2_SIDEBAR_COLLAPSE_THRESHOLD = 136;

const STORAGE_ENV = "catos_v2_env_mode_v1";
const STORAGE_SIDEBAR = "catos_v2_sidebar_v1";
const STORAGE_NOTIF_BADGE_SCOPE = "catos_v2_notif_badge_scope_v1";

function loadNotificationBadgeScope(): V2NotificationBadgeScope {
  if (typeof window === "undefined") return "critical";
  try {
    const raw = localStorage.getItem(STORAGE_NOTIF_BADGE_SCOPE);
    if (raw === "critical" || raw === "alerts" || raw === "all") return raw;
  } catch {}
  return "critical";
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

interface V2WorkspaceStore {
  envMode: V2EnvMode;
  setEnvMode: (mode: V2EnvMode) => void;

  /** 跨卡片策略焦點聯動（點擊策略卡或圓餅切片時高亮） */
  focusedStrategyId: string | null;
  setFocusedStrategyId: (id: string | null) => void;

  /** 全站統一隱私遮蔽（一鍵同步隱藏權益、曝險、策略與事件日誌之敏感金額） */
  privacyMasked: boolean;
  setPrivacyMasked: (masked: boolean) => void;
  togglePrivacyMasked: () => void;

  /** 跨頁導航至策略中心時的指定分頁（消費後即清空；舊 "portfolio" 自動收斂回 "catalog"） */
  pendingStrategyTab: V2StrategyTab | null;
  setPendingStrategyTab: (tab: V2StrategyTabInput | null) => void;

  /** 側邊欄 */
  sidebarCollapsed: boolean;
  sidebarWidth: number;
  openGroups: Record<string, boolean>;
  setSidebarCollapsed: (v: boolean) => void;
  toggleSidebarCollapsed: () => void;
  setSidebarWidth: (w: number) => void;
  resetSidebarWidth: () => void;
  toggleGroup: (key: string) => void;

  /** 總覽版面編輯抽屜（卡片排版完全由 layoutStore 單一管理） */
  editMode: boolean;
  setEditMode: (v: boolean) => void;

  /** 浮層單一互斥管理（外觀浮動預覽窗 / 統一設定中心 / 通知中心 / 版面 / 命令面板） */
  personalizationOpen: boolean;
  setPersonalizationOpen: (open: boolean) => void;
  settingsModalOpen: boolean;
  settingsTab: V2SettingsTab;
  appearanceSubTab: V2AppearanceSubTab;
  openSettingsModal: (tab?: V2SettingsTabInput) => void;
  setSettingsModalOpen: (open: boolean) => void;
  setSettingsTab: (tab: V2SettingsTab) => void;
  setAppearanceSubTab: (sub: V2AppearanceSubTab) => void;
  notificationsOpen: boolean;
  setNotificationsOpen: (open: boolean) => void;
  notificationBadgeScope: V2NotificationBadgeScope;
  setNotificationBadgeScope: (scope: V2NotificationBadgeScope) => void;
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

  privacyMasked: false,
  setPrivacyMasked: (privacyMasked) => set({ privacyMasked }),
  togglePrivacyMasked: () => set((s) => ({ privacyMasked: !s.privacyMasked })),

  pendingStrategyTab: null,
  setPendingStrategyTab: (pendingStrategyTab) =>
    set({ pendingStrategyTab: resolveStrategyTab(pendingStrategyTab) }),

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
  settingsTab: "connection",
  appearanceSubTab: "surface",
  openSettingsModal: (tabInput) =>
    set((s) => {
      const resolved = resolveSettingsTarget(tabInput);
      return {
        settingsModalOpen: true,
        settingsTab: tabInput ? resolved.tab : s.settingsTab,
        appearanceSubTab: resolved.appearanceSubTab ?? s.appearanceSubTab,
        personalizationOpen: false,
        notificationsOpen: false,
        editMode: false,
        commandPaletteOpen: false,
      };
    }),
  setSettingsModalOpen: (open) =>
    set((s) => ({
      settingsModalOpen: open,
      personalizationOpen: open ? false : s.personalizationOpen,
      notificationsOpen: open ? false : s.notificationsOpen,
      editMode: open ? false : s.editMode,
      commandPaletteOpen: open ? false : s.commandPaletteOpen,
    })),
  setSettingsTab: (settingsTab) => set({ settingsTab }),
  setAppearanceSubTab: (appearanceSubTab) => set({ appearanceSubTab }),

  notificationsOpen: false,
  setNotificationsOpen: (open) =>
    set((s) => ({
      notificationsOpen: open,
      personalizationOpen: open ? false : s.personalizationOpen,
      editMode: open ? false : s.editMode,
      settingsModalOpen: open ? false : s.settingsModalOpen,
      commandPaletteOpen: open ? false : s.commandPaletteOpen,
    })),

  notificationBadgeScope: loadNotificationBadgeScope(),
  setNotificationBadgeScope: (scope) => {
    set({ notificationBadgeScope: scope });
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem(STORAGE_NOTIF_BADGE_SCOPE, scope);
      } catch {}
    }
  },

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
