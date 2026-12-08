import { create } from "zustand";

export type V2FontFamily = "plex" | "inter" | "swiss-serif" | "jetbrains";
export type V2ColorConvention = "intl" | "tw";
export type V2Language = "zh-TW" | "en";
export type V2SurfaceMaterial = "oled" | "mica" | "acrylic";
export type V2WallpaperStyle = "none" | "swiss-grid" | "ambient-aura" | "custom-image";

export interface V2ThemeConfig {
  // ---- 1. 材質與畫布（Win11 Mica / Acrylic + iOS Glass + 純黑預設）----
  material: V2SurfaceMaterial;
  /** 畫布純黑明度 0..10 (0 = #000000 絕對純黑) */
  bgLightness: number;
  /** 卡片明度層差 2..14 */
  cardElevation: number;
  /** 卡片不透明度 50..100 (%) */
  cardOpacity: number;
  /** 毛玻璃模糊強度 0..32 (px)（Acrylic/Mica 生效） */
  glassBlur: number;
  /** 暖象牙細框透明度 4..28 (%) */
  borderOpacity: number;
  /** 卡片陰影深度 0..100 (%) */
  shadowDepth: number;
  /** 環境桌布樣式與參數（預設 none = 純黑零干擾） */
  wallpaper: V2WallpaperStyle;
  wallpaperUrl: string;
  /** 桌布不透明度 0..45 (%) */
  wallpaperOpacity: number;
  /** 桌布柔和模糊 0..24 (px) */
  wallpaperBlur: number;

  // ---- 2. 專業輔色與色調微染（Win11 Accent + iOS 18 Tinted）----
  accentHue: number;
  accentSat: number;
  accentLight: number;
  /** 系統層色調微染強度 0..100 (%)（0% = 極致冷冽純黑白，預設 18%） */
  tintStrength: number;
  /** Win11 輔色套用範圍開關 */
  accentOnSidebar: boolean;
  accentOnCardGlow: boolean;

  // ---- 3. 動態排版與視覺可讀性（iPhone Dynamic Type + Accessibility Contrast）----
  fontFamily: V2FontFamily;
  /** 全域文字尺寸 85..125 (%) 無段滑桿 */
  fontScale: number;
  /** 數值字距 -0.04..+0.04 (em) */
  monoTracking: number;
  /** 次要文字與格線對比增強 70..140 (%) */
  contrastBoost: number;
  /** 卡片圓角半徑 0..20 (px) */
  cardRadius: number;
  /** 介面留白密度 85..115 (%) */
  density: number;
  /** 動效速度 0..100 (%)（0% = iOS 減少動態效果） */
  motionScale: number;

  // ---- 4. 金融看盤與地區習慣 ----
  colorConvention: V2ColorConvention;
  language: V2Language;
}

export interface V2WorkspaceProfile {
  id: string;
  name: string;
  tag: string;
  isBuiltin: boolean;
  updatedAt: string;
  theme: V2ThemeConfig;
  layoutSnapshot?: string;
  sidebarSnapshot?: { width: number; collapsed: boolean };
}

/** 開箱原廠預設：絕對純黑 #000000 + 瑞士私行香檳金 #C8A96E，零花俏干擾 */
export const SWISS_NOIR_DEFAULT: V2ThemeConfig = {
  material: "oled",
  bgLightness: 0,
  cardElevation: 5,
  cardOpacity: 96,
  glassBlur: 0,
  borderOpacity: 9,
  shadowDepth: 0,
  wallpaper: "none",
  wallpaperUrl: "",
  wallpaperOpacity: 16,
  wallpaperBlur: 8,
  accentHue: 39,
  accentSat: 46,
  accentLight: 61,
  tintStrength: 18,
  accentOnSidebar: true,
  accentOnCardGlow: false,
  fontFamily: "plex",
  fontScale: 100,
  monoTracking: 0,
  contrastBoost: 100,
  cardRadius: 8,
  density: 100,
  motionScale: 100,
  colorConvention: "intl",
  language: "zh-TW",
};

export const BUILTIN_PROFILES: V2WorkspaceProfile[] = [
  {
    id: "swiss-noir",
    name: "瑞士私行純黑",
    tag: "預設",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: { ...SWISS_NOIR_DEFAULT },
  },
  {
    id: "win11-mica-gold",
    name: "Win11 雲母流光",
    tag: "Mica",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: {
      ...SWISS_NOIR_DEFAULT,
      material: "mica",
      bgLightness: 2,
      cardElevation: 6,
      cardOpacity: 82,
      glassBlur: 18,
      borderOpacity: 13,
      shadowDepth: 35,
      wallpaper: "ambient-aura",
      wallpaperOpacity: 24,
      wallpaperBlur: 14,
      accentOnCardGlow: true,
      cardRadius: 12,
    },
  },
  {
    id: "ios-liquid-glass",
    name: "iPhone 霧面玻璃",
    tag: "Acrylic",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: {
      ...SWISS_NOIR_DEFAULT,
      material: "acrylic",
      bgLightness: 1,
      cardElevation: 7,
      cardOpacity: 74,
      glassBlur: 24,
      borderOpacity: 16,
      shadowDepth: 45,
      wallpaper: "swiss-grid",
      wallpaperOpacity: 20,
      wallpaperBlur: 0,
      accentHue: 210,
      accentSat: 58,
      accentLight: 66,
      tintStrength: 28,
      fontFamily: "inter",
      cardRadius: 14,
    },
  },
  {
    id: "compact-desk",
    name: "高密盯盤終端",
    tag: "高密",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: {
      ...SWISS_NOIR_DEFAULT,
      bgLightness: 0,
      cardElevation: 4,
      borderOpacity: 12,
      accentHue: 34,
      accentSat: 62,
      accentLight: 60,
      fontFamily: "inter",
      fontScale: 92,
      monoTracking: -0.02,
      contrastBoost: 112,
      cardRadius: 6,
      density: 88,
      motionScale: 50,
    },
  },
  {
    id: "private-ledger",
    name: "私行月報（襯線大字）",
    tag: "閱讀",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: {
      ...SWISS_NOIR_DEFAULT,
      bgLightness: 3,
      cardElevation: 6,
      borderOpacity: 12,
      accentHue: 40,
      accentSat: 44,
      accentLight: 64,
      fontFamily: "swiss-serif",
      fontScale: 108,
      contrastBoost: 108,
      cardRadius: 10,
      density: 108,
    },
  },
];

export const CURATED_ACCENT_SWATCHES = [
  { name: "香檳金", hex: "#C8A96E", h: 39, s: 46, l: 61 },
  { name: "琥珀金", hex: "#E69A4B", h: 31, s: 75, l: 60 },
  { name: "鉑晶銀", hex: "#D4D8E0", h: 220, s: 14, l: 85 },
  { name: "蘇黎世翠", hex: "#3BB389", h: 159, s: 50, l: 47 },
  { name: "冰湖藍", hex: "#64A6D8", h: 206, s: 60, l: 62 },
  { name: "勃根地", hex: "#D66E82", h: 348, s: 56, l: 64 },
] as const;

export function hslToHex(h: number, s: number, l: number): string {
  const sn = Math.max(0, Math.min(100, s)) / 100;
  const ln = Math.max(0, Math.min(100, l)) / 100;
  const c = (1 - Math.abs(2 * ln - 1)) * sn;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = ln - c / 2;
  let r = 0;
  let g = 0;
  let b = 0;
  if (h < 60) [r, g, b] = [c, x, 0];
  else if (h < 120) [r, g, b] = [x, c, 0];
  else if (h < 180) [r, g, b] = [0, c, x];
  else if (h < 240) [r, g, b] = [0, x, c];
  else if (h < 300) [r, g, b] = [x, 0, c];
  else [r, g, b] = [c, 0, x];
  const toHex = (v: number) => Math.round((v + m) * 255).toString(16).padStart(2, "0");
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`.toUpperCase();
}

export function hexToHsl(hex: string): { h: number; s: number; l: number } | null {
  const clean = hex.trim().replace(/^#/, "");
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) return null;
  const r = parseInt(clean.slice(0, 2), 16) / 255;
  const g = parseInt(clean.slice(2, 4), 16) / 255;
  const b = parseInt(clean.slice(4, 6), 16) / 255;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const d = max - min;
  let h = 0;
  if (d !== 0) {
    if (max === r) h = ((g - b) / d + (g < b ? 6 : 0)) * 60;
    else if (max === g) h = ((b - r) / d + 2) * 60;
    else h = ((r - g) / d + 4) * 60;
  }
  const l = (max + min) / 2;
  const s = d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1));
  return { h: Math.round(h) % 360, s: Math.round(s * 100), l: Math.round(l * 100) };
}

export function contrastAgainstDark(hex: string, bgL: number): number {
  const clean = hex.replace(/^#/, "");
  if (clean.length !== 6) return 4.5;
  const lin = (c: number) => (c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
  const r = lin(parseInt(clean.slice(0, 2), 16) / 255);
  const g = lin(parseInt(clean.slice(2, 4), 16) / 255);
  const b = lin(parseInt(clean.slice(4, 6), 16) / 255);
  const lumFg = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  const lumBg = lin(Math.max(0, Math.min(1, bgL / 100)));
  return (Math.max(lumFg, lumBg) + 0.05) / (Math.min(lumFg, lumBg) + 0.05);
}

const FONT_STACKS: Record<V2FontFamily, { sans: string; display: string }> = {
  plex: {
    sans: '"IBM Plex Sans", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif',
    display: '"IBM Plex Sans", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif',
  },
  inter: {
    sans: '"Inter", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif',
    display: '"Inter", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif',
  },
  "swiss-serif": {
    sans: '"Inter", "Noto Sans TC", -apple-system, sans-serif',
    display: '"Noto Serif TC", Georgia, "Times New Roman", serif',
  },
  jetbrains: {
    sans: '"JetBrains Mono", "Noto Sans TC", ui-monospace, monospace',
    display: '"JetBrains Mono", "Noto Sans TC", ui-monospace, monospace',
  },
};

export function applyV2ThemeToDom(cfg: V2ThemeConfig): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  // 色調微染（iOS Tinted / Win11 Mica 風格：tintStrength 決定中性表面帶多少輔色色相）
  const tintSat = Math.round((cfg.tintStrength / 100) * 18);
  const surfaceHue = tintSat > 1 ? cfg.accentHue : 222;

  const bgHex = hslToHex(surfaceHue, Math.round(tintSat * 0.6), cfg.bgLightness);
  const sidebarHex = hslToHex(
    surfaceHue,
    cfg.accentOnSidebar ? Math.min(24, tintSat + 4) : Math.round(tintSat * 0.4),
    Math.min(16, cfg.bgLightness + 2.5)
  );
  const surfaceHex = hslToHex(surfaceHue, Math.max(8, tintSat), Math.min(20, cfg.bgLightness + cfg.cardElevation));
  const raisedHex = hslToHex(surfaceHue, Math.max(8, tintSat), Math.min(24, cfg.bgLightness + cfg.cardElevation + 3.5));
  const popoverHex = hslToHex(surfaceHue, Math.max(10, tintSat), Math.min(22, cfg.bgLightness + cfg.cardElevation + 1.5));

  const accentHex = hslToHex(cfg.accentHue, cfg.accentSat, cfg.accentLight);
  const accentInk = cfg.accentLight >= 52 ? "#0A0907" : "#F5F2EB";
  const effectiveBorderOpacity = Math.min(38, cfg.borderOpacity * (cfg.contrastBoost / 100));
  const borderAlpha = (effectiveBorderOpacity / 100).toFixed(3);
  const borderStrongAlpha = Math.min(0.5, (effectiveBorderOpacity / 100) * 2).toFixed(3);

  // 對比增強影響次要文字亮度（iOS Increase Contrast）
  const mutedL = Math.max(44, Math.min(78, Math.round(57 * (cfg.contrastBoost / 100))));
  const dimL = Math.max(30, Math.min(62, Math.round(39 * (cfg.contrastBoost / 100))));
  const mutedHex = hslToHex(38, 8, mutedL);
  const dimHex = hslToHex(38, 7, dimL);

  const effectiveBlur = cfg.material === "oled" ? 0 : cfg.glassBlur;
  const shadowAlpha = ((cfg.shadowDepth / 100) * 0.55).toFixed(2);
  const cardShadow =
    cfg.shadowDepth > 0
      ? `0 ${Math.round(4 + cfg.shadowDepth * 0.16)}px ${Math.round(14 + cfg.shadowDepth * 0.34)}px rgba(0, 0, 0, ${shadowAlpha})`
      : "none";

  root.style.setProperty("--v2-bg", bgHex);
  root.style.setProperty("--v2-sidebar", sidebarHex);
  root.style.setProperty("--v2-surface", surfaceHex);
  root.style.setProperty("--v2-surface-alpha", (cfg.cardOpacity / 100).toFixed(2));
  root.style.setProperty("--v2-surface-raised", raisedHex);
  root.style.setProperty("--v2-popover", popoverHex);
  root.style.setProperty("--v2-glass-blur", `${effectiveBlur}px`);
  root.style.setProperty("--v2-card-shadow", cardShadow);
  root.style.setProperty(
    "--v2-card-glow",
    cfg.accentOnCardGlow
      ? `inset 0 1px 0 hsla(${cfg.accentHue}, ${cfg.accentSat}%, ${cfg.accentLight}%, 0.18)`
      : "none"
  );

  root.style.setProperty("--v2-border-alpha", borderAlpha);
  root.style.setProperty("--v2-border", `rgba(244, 236, 220, ${borderAlpha})`);
  root.style.setProperty("--v2-border-strong", `rgba(244, 236, 220, ${borderStrongAlpha})`);
  root.style.setProperty("--v2-muted", mutedHex);
  root.style.setProperty("--v2-dim", dimHex);

  root.style.setProperty("--v2-accent-h", String(cfg.accentHue));
  root.style.setProperty("--v2-accent-s", `${cfg.accentSat}%`);
  root.style.setProperty("--v2-accent-l", `${cfg.accentLight}%`);
  root.style.setProperty("--v2-accent", accentHex);
  root.style.setProperty("--v2-accent-ink", accentInk);
  root.style.setProperty("--v2-accent-soft", `hsla(${cfg.accentHue}, ${cfg.accentSat}%, ${cfg.accentLight}%, 0.14)`);
  root.style.setProperty("--v2-accent-ring", `hsla(${cfg.accentHue}, ${cfg.accentSat}%, ${cfg.accentLight}%, 0.42)`);

  const stack = FONT_STACKS[cfg.fontFamily] ?? FONT_STACKS.plex;
  root.style.setProperty("--v2-font-sans", stack.sans);
  root.style.setProperty("--v2-font-display", stack.display);
  root.style.setProperty("--v2-font-scale", (cfg.fontScale / 100).toFixed(3));
  root.style.setProperty("--v2-mono-tracking", `${cfg.monoTracking.toFixed(3)}em`);
  root.style.setProperty("--v2-radius", `${cfg.cardRadius}px`);
  root.style.setProperty("--v2-density", (cfg.density / 100).toFixed(3));
  root.style.setProperty("--v2-motion-ms", `${Math.round(180 * (cfg.motionScale / 100))}ms`);

  if (cfg.colorConvention === "tw") {
    root.style.setProperty("--v2-up", "#D95360");
    root.style.setProperty("--v2-up-soft", "rgba(217, 83, 96, 0.14)");
    root.style.setProperty("--v2-down", "#35B37E");
    root.style.setProperty("--v2-down-soft", "rgba(53, 179, 126, 0.13)");
  } else {
    root.style.setProperty("--v2-up", "#35B37E");
    root.style.setProperty("--v2-up-soft", "rgba(53, 179, 126, 0.13)");
    root.style.setProperty("--v2-down", "#D95360");
    root.style.setProperty("--v2-down-soft", "rgba(217, 83, 96, 0.14)");
  }

  root.lang = cfg.language === "en" ? "en" : "zh-Hant";
}

const STORAGE_THEME_KEY = "catos_v2_theme_cfg_v2";
const STORAGE_PROFILES_KEY = "catos_v2_profiles_v2";
const STORAGE_ACTIVE_PROFILE_KEY = "catos_v2_active_profile_v2";

function loadInitialTheme(): V2ThemeConfig {
  if (typeof window === "undefined") return { ...SWISS_NOIR_DEFAULT };
  try {
    const raw = localStorage.getItem(STORAGE_THEME_KEY);
    if (!raw) return { ...SWISS_NOIR_DEFAULT };
    const parsed = JSON.parse(raw) as Partial<V2ThemeConfig>;
    return { ...SWISS_NOIR_DEFAULT, ...parsed };
  } catch {
    return { ...SWISS_NOIR_DEFAULT };
  }
}

function loadCustomProfiles(): V2WorkspaceProfile[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(STORAGE_PROFILES_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

interface V2ThemeStore {
  config: V2ThemeConfig;
  activeProfileId: string | null;
  customProfiles: V2WorkspaceProfile[];
  update: (patch: Partial<V2ThemeConfig>) => void;
  resetDefault: () => void;
  applyProfile: (profileId: string) => V2WorkspaceProfile | null;
  saveProfile: (
    name: string,
    layoutSnapshot?: string,
    sidebarSnapshot?: { width: number; collapsed: boolean }
  ) => V2WorkspaceProfile;
  overwriteProfile: (
    id: string,
    layoutSnapshot?: string,
    sidebarSnapshot?: { width: number; collapsed: boolean }
  ) => void;
  deleteProfile: (id: string) => void;
  importProfileJson: (jsonText: string) => { ok: boolean; error?: string; profile?: V2WorkspaceProfile };
}

const initialConfig = loadInitialTheme();
const initialCustom = loadCustomProfiles();
const initialActiveId =
  typeof window !== "undefined" ? localStorage.getItem(STORAGE_ACTIVE_PROFILE_KEY) ?? "swiss-noir" : "swiss-noir";

function persistConfig(cfg: V2ThemeConfig, activeId: string | null) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_THEME_KEY, JSON.stringify(cfg));
    if (activeId) localStorage.setItem(STORAGE_ACTIVE_PROFILE_KEY, activeId);
    else localStorage.removeItem(STORAGE_ACTIVE_PROFILE_KEY);
  } catch {}
}

function persistProfiles(list: V2WorkspaceProfile[]) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_PROFILES_KEY, JSON.stringify(list));
  } catch {}
}

export const useV2ThemeStore = create<V2ThemeStore>((set, get) => ({
  config: initialConfig,
  activeProfileId: initialActiveId,
  customProfiles: initialCustom,

  update: (patch) => {
    const next = { ...get().config, ...patch };
    applyV2ThemeToDom(next);
    persistConfig(next, null);
    set({ config: next, activeProfileId: null });
  },

  resetDefault: () => {
    const next = { ...SWISS_NOIR_DEFAULT };
    applyV2ThemeToDom(next);
    persistConfig(next, "swiss-noir");
    set({ config: next, activeProfileId: "swiss-noir" });
  },

  applyProfile: (profileId) => {
    const all = [...BUILTIN_PROFILES, ...get().customProfiles];
    const found = all.find((p) => p.id === profileId);
    if (!found) return null;
    const next = { ...SWISS_NOIR_DEFAULT, ...found.theme };
    applyV2ThemeToDom(next);
    persistConfig(next, found.id);
    set({ config: next, activeProfileId: found.id });
    return found;
  },

  saveProfile: (name, layoutSnapshot, sidebarSnapshot) => {
    const trimmed = name.trim() || `我的場景 ${get().customProfiles.length + 1}`;
    const prof: V2WorkspaceProfile = {
      id: `custom-${Date.now()}`,
      name: trimmed,
      tag: "自訂",
      isBuiltin: false,
      updatedAt: new Date().toISOString().slice(0, 16).replace("T", " "),
      theme: { ...get().config },
      layoutSnapshot,
      sidebarSnapshot,
    };
    const nextList = [prof, ...get().customProfiles];
    persistProfiles(nextList);
    persistConfig(get().config, prof.id);
    set({ customProfiles: nextList, activeProfileId: prof.id });
    return prof;
  },

  overwriteProfile: (id, layoutSnapshot, sidebarSnapshot) => {
    const nextList = get().customProfiles.map((p) =>
      p.id === id
        ? {
            ...p,
            updatedAt: new Date().toISOString().slice(0, 16).replace("T", " "),
            theme: { ...get().config },
            layoutSnapshot: layoutSnapshot ?? p.layoutSnapshot,
            sidebarSnapshot: sidebarSnapshot ?? p.sidebarSnapshot,
          }
        : p
    );
    persistProfiles(nextList);
    set({ customProfiles: nextList, activeProfileId: id });
  },

  deleteProfile: (id) => {
    const nextList = get().customProfiles.filter((p) => p.id !== id);
    persistProfiles(nextList);
    set((s) => ({
      customProfiles: nextList,
      activeProfileId: s.activeProfileId === id ? null : s.activeProfileId,
    }));
  },

  importProfileJson: (jsonText) => {
    try {
      const parsed = JSON.parse(jsonText) as Partial<V2WorkspaceProfile> & { theme?: Partial<V2ThemeConfig> };
      const themeRaw = parsed.theme ?? (parsed as unknown as Partial<V2ThemeConfig>);
      if (!themeRaw || typeof themeRaw !== "object") {
        return { ok: false, error: "JSON 格式不符：缺少主題設定物件" };
      }
      const merged: V2ThemeConfig = { ...SWISS_NOIR_DEFAULT, ...themeRaw };
      const prof: V2WorkspaceProfile = {
        id: `import-${Date.now()}`,
        name: typeof parsed.name === "string" && parsed.name.trim() ? parsed.name.trim() : "匯入場景檔",
        tag: "匯入",
        isBuiltin: false,
        updatedAt: new Date().toISOString().slice(0, 16).replace("T", " "),
        theme: merged,
        layoutSnapshot: typeof parsed.layoutSnapshot === "string" ? parsed.layoutSnapshot : undefined,
        sidebarSnapshot: parsed.sidebarSnapshot,
      };
      const nextList = [prof, ...get().customProfiles];
      persistProfiles(nextList);
      applyV2ThemeToDom(merged);
      persistConfig(merged, prof.id);
      set({ config: merged, customProfiles: nextList, activeProfileId: prof.id });
      return { ok: true, profile: prof };
    } catch {
      return { ok: false, error: "JSON 解析失敗，請確認格式正確" };
    }
  },
}));
