import { create } from "zustand";

export const MIN_SIDEBAR_WIDTH = 216;
export const MAX_SIDEBAR_WIDTH = 360;
export const DEFAULT_SIDEBAR_WIDTH = 256;
export const FOLDED_SIDEBAR_WIDTH = 72;
export const COLLAPSE_THRESHOLD = 148;
export const EXPAND_THRESHOLD = 160;

const STORAGE_KEY_SIDEBAR_COLLAPSED = "catos_sidebar_collapsed_v2";
const STORAGE_KEY_SIDEBAR_WIDTH = "catos_sidebar_width_v2";
const STORAGE_KEY_OPEN_GROUPS = "catos_sidebar_open_groups_v1";

const DEFAULT_OPEN_GROUPS: Record<string, boolean> = {
  execution: true,
  research: true,
  market: true,
  pro: true,
  strategy: true,
  system: false,
};

interface SidebarState {
  collapsed: boolean;
  sidebarWidth: number;
  openGroups: Record<string, boolean>;
  setCollapsed: (collapsed: boolean | ((prev: boolean) => boolean)) => void;
  toggleCollapsed: () => void;
  setSidebarWidth: (width: number, persist?: boolean) => void;
  resetSidebarWidth: () => void;
  toggleGroup: (groupKey: string) => void;
  ensureGroupOpen: (groupKey: string) => void;
}

function loadInitial(): {
  collapsed: boolean;
  sidebarWidth: number;
  openGroups: Record<string, boolean>;
} {
  let collapsed = false;
  let sidebarWidth = DEFAULT_SIDEBAR_WIDTH;
  let openGroups: Record<string, boolean> = { ...DEFAULT_OPEN_GROUPS };

  if (typeof window !== "undefined") {
    try {
      const savedCollapsed = localStorage.getItem(STORAGE_KEY_SIDEBAR_COLLAPSED);
      if (savedCollapsed !== null) {
        collapsed = savedCollapsed === "true";
      }
      const savedWidth = localStorage.getItem(STORAGE_KEY_SIDEBAR_WIDTH);
      if (savedWidth) {
        const n = parseInt(savedWidth, 10);
        if (!isNaN(n) && n >= MIN_SIDEBAR_WIDTH && n <= MAX_SIDEBAR_WIDTH) {
          sidebarWidth = n;
        }
      }
      const savedGroups = localStorage.getItem(STORAGE_KEY_OPEN_GROUPS);
      if (savedGroups) {
        const parsed = JSON.parse(savedGroups);
        if (parsed && typeof parsed === "object") {
          openGroups = { ...DEFAULT_OPEN_GROUPS, ...parsed };
        }
      }
    } catch {
      // 容錯降級使用預設值
    }
  }

  return { collapsed, sidebarWidth, openGroups };
}

const initial = loadInitial();

export const useSidebarStore = create<SidebarState>((set, get) => ({
  collapsed: initial.collapsed,
  sidebarWidth: initial.sidebarWidth,
  openGroups: initial.openGroups,

  setCollapsed: (updater) => {
    const next = typeof updater === "function" ? updater(get().collapsed) : updater;
    set({ collapsed: next });
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem(STORAGE_KEY_SIDEBAR_COLLAPSED, String(next));
      } catch {}
    }
  },

  toggleCollapsed: () => {
    get().setCollapsed(!get().collapsed);
  },

  setSidebarWidth: (width, persist = true) => {
    const clamped = Math.min(MAX_SIDEBAR_WIDTH, Math.max(MIN_SIDEBAR_WIDTH, Math.round(width)));
    if (get().sidebarWidth !== clamped) {
      set({ sidebarWidth: clamped });
    }
    if (persist && typeof window !== "undefined") {
      try {
        localStorage.setItem(STORAGE_KEY_SIDEBAR_WIDTH, clamped.toString());
      } catch {}
    }
  },

  resetSidebarWidth: () => {
    set({ sidebarWidth: DEFAULT_SIDEBAR_WIDTH, collapsed: false });
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem(STORAGE_KEY_SIDEBAR_WIDTH, DEFAULT_SIDEBAR_WIDTH.toString());
        localStorage.setItem(STORAGE_KEY_SIDEBAR_COLLAPSED, "false");
      } catch {}
    }
  },

  toggleGroup: (groupKey) => {
    const prev = get().openGroups;
    const next = { ...prev, [groupKey]: !prev[groupKey] };
    set({ openGroups: next });
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem(STORAGE_KEY_OPEN_GROUPS, JSON.stringify(next));
      } catch {}
    }
  },

  ensureGroupOpen: (groupKey) => {
    const prev = get().openGroups;
    if (prev[groupKey]) return;
    const next = { ...prev, [groupKey]: true };
    set({ openGroups: next });
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem(STORAGE_KEY_OPEN_GROUPS, JSON.stringify(next));
      } catch {}
    }
  },
}));
