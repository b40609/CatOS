import { create } from "zustand";

export type SurfaceTone = "noir" | "oled" | "titanium" | "midnight" | "carbon" | "emerald-dark";
export type AccentColor = "gold" | "cyan" | "emerald" | "violet" | "amber" | "blue" | "rose" | "silver";
export type ColorConvention = "green-up" | "red-up" | "blue-up" | "gold-up";
export type FontScale = "compact-85" | "compact-92" | "standard-100" | "relaxed-112" | "large-125";
export type FontFamily = "jetbrains" | "sf-pro" | "space-grotesk" | "plex";
export type InterfaceMode = "pro" | "lite";
export type OverviewLayout = "focus" | "workspace";
export type PinnedTopControl = "refresh" | "layout" | "showcase";

export const DEFAULT_LITE_MODULES: Record<string, boolean> = {
  "/pro-chart": true,
  "/radar": true,
  "/bot-studio": true,
  "/ai-lab": true,
  "/research-lab": true,
  "/intel-hub": false,
  "/strategies": true,
  "/backtest": true,
  "/optimization": false,
  "/validation": false,
  "/review": false,
  "/bots": true,
  "/demo-bot": true,
  "/live": true,
  "/risk": true,
};

export interface ThemePreset {
  id: string;
  nameZh: string;
  nameEn: string;
  descZh: string;
  surfaceTone: SurfaceTone;
  accentColor: AccentColor;
  colorConvention: ColorConvention;
  fontFamily: FontFamily;
}

export const THEME_PRESETS: ThemePreset[] = [
  {
    id: "sentrix-oled-amber",
    nameZh: "純黑琥珀金（預設）",
    nameEn: "OLED Amber",
    descZh: "0 nit OLED 純黑畫布、微光炭黑卡片、暖琥珀金輔色與 IBM Plex 無襯線字體",
    surfaceTone: "oled",
    accentColor: "amber",
    colorConvention: "green-up",
    fontFamily: "plex",
  },
  {
    id: "catos-obsidian-cyan",
    nameZh: "黑曜冷青終端",
    nameEn: "Obsidian Cyan",
    descZh: "極深黑曜底座、低疲勞冷青輔色，國際綠漲紅跌",
    surfaceTone: "noir",
    accentColor: "cyan",
    colorConvention: "green-up",
    fontFamily: "plex",
  },
  {
    id: "oled-pure",
    nameZh: "極簡純黑白銀",
    nameEn: "OLED Monochrome",
    descZh: "絕對純黑搭配鈦晶銀白輔色，零色偏極致克制",
    surfaceTone: "oled",
    accentColor: "silver",
    colorConvention: "blue-up",
    fontFamily: "sf-pro",
  },
  {
    id: "titanium-pro",
    nameZh: "太空冷鈦翠綠",
    nameEn: "Titanium Emerald",
    descZh: "深鈦灰工程質感搭配翡翠綠輔色，高辨識度儀表層級",
    surfaceTone: "titanium",
    accentColor: "emerald",
    colorConvention: "green-up",
    fontFamily: "sf-pro",
  },
  {
    id: "noir-gold",
    nameZh: "黑曜經典香檳金",
    nameEn: "Noir Gold",
    descZh: "深邃黑曜石底座搭配香檳金輔色，沉穩交易質感",
    surfaceTone: "noir",
    accentColor: "gold",
    colorConvention: "green-up",
    fontFamily: "plex",
  },
  {
    id: "matrix",
    nameZh: "墨玉紅漲（台股慣例）",
    nameEn: "Void Red-Up",
    descZh: "極暗墨玉底色搭配台股紅漲綠跌慣例，長時看盤低眩光",
    surfaceTone: "emerald-dark",
    accentColor: "emerald",
    colorConvention: "red-up",
    fontFamily: "plex",
  },
];

export interface PersonalOsState {
  // 1. Trader Profile (交易員身分)
  avatar: string;
  avatarId: string;
  customAvatarUrl: string;
  displayName: string;
  subAccountAlias: string;
  traderBadge: string;

  // 2. Workspace Mode (專業版全模組 vs 簡易精簡版 + 作業系統桌面排版)
  interfaceMode: InterfaceMode;
  overviewLayout: OverviewLayout;
  showStatusBar: boolean;
  pinnedTopControls: PinnedTopControl[];
  liteModules: Record<string, boolean>;

  // 3. System Theme (作業系統主題 · 與漲跌色完全獨立！)
  surfaceTone: SurfaceTone;
  accentColor: AccentColor;
  fontFamily: FontFamily;

  // 4. Trading Ergonomics (金融看盤手感 · 獨立正交維度)
  colorConvention: ColorConvention;
  fontScale: FontScale;

  // Actions
  setAvatar: (avatar: string) => void;
  setAvatarId: (avatarId: string) => void;
  setCustomAvatarUrl: (url: string) => void;
  setInterfaceMode: (mode: InterfaceMode) => void;
  setOverviewLayout: (layout: OverviewLayout) => void;
  setShowStatusBar: (show: boolean) => void;
  togglePinnedTopControl: (id: PinnedTopControl) => void;
  toggleLiteModule: (route: string) => void;
  resetLiteModules: () => void;
  setDisplayName: (name: string) => void;
  setSubAccountAlias: (alias: string) => void;
  setTraderBadge: (badge: string) => void;
  setSurfaceTone: (tone: SurfaceTone) => void;
  setAccentColor: (accent: AccentColor) => void;
  setFontFamily: (font: FontFamily) => void;
  setColorConvention: (conv: ColorConvention) => void;
  setFontScale: (scale: FontScale) => void;
  applyPreset: (presetId: string) => void;
}

const STORAGE_KEY = "catos_personal_os_settings_v4";
const LEGACY_STORAGE_KEY_V3 = "catos_personal_os_settings_v3";

export const ACCENT_PALETTE: Record<
  AccentColor,
  {
    nameZh: string;
    nameEn: string;
    hex: string;
    primary: string;
    ring: string;
    foreground: string;
    ctaFrom: string;
    ctaTo: string;
  }
> = {
  amber: {
    nameZh: "琥珀金",
    nameEn: "Warm Amber",
    hex: "#f08a3e",
    primary: "#f08a3e",
    ring: "rgba(240, 138, 62, 0.45)",
    foreground: "#140c05",
    ctaFrom: "#ffbe6b",
    ctaTo: "#e67e30",
  },
  gold: {
    nameZh: "經典金",
    nameEn: "Champagne Gold",
    hex: "#e8b45e",
    primary: "#e8b45e",
    ring: "rgba(232, 180, 94, 0.45)",
    foreground: "#140e04",
    ctaFrom: "#f6d28b",
    ctaTo: "#d49b3d",
  },
  cyan: {
    nameZh: "賽博青",
    nameEn: "Cyber Cyan",
    hex: "#22d3ee",
    primary: "#22d3ee",
    ring: "rgba(34, 211, 238, 0.42)",
    foreground: "#041317",
    ctaFrom: "#67e8f9",
    ctaTo: "#06b6d4",
  },
  emerald: {
    nameZh: "科技翠",
    nameEn: "Tech Emerald",
    hex: "#10b981",
    primary: "#10b981",
    ring: "rgba(16, 185, 129, 0.42)",
    foreground: "#03150e",
    ctaFrom: "#34d399",
    ctaTo: "#059669",
  },
  blue: {
    nameZh: "電光藍",
    nameEn: "Electric Blue",
    hex: "#4b91f1",
    primary: "#4b91f1",
    ring: "rgba(75, 145, 241, 0.45)",
    foreground: "#ffffff",
    ctaFrom: "#74b0ff",
    ctaTo: "#2f74de",
  },
  violet: {
    nameZh: "紫羅蘭",
    nameEn: "Neon Violet",
    hex: "#a855f7",
    primary: "#a855f7",
    ring: "rgba(168, 85, 247, 0.45)",
    foreground: "#ffffff",
    ctaFrom: "#c084fc",
    ctaTo: "#9333ea",
  },
  rose: {
    nameZh: "緋紅玫",
    nameEn: "Crimson Rose",
    hex: "#f43f5e",
    primary: "#f43f5e",
    ring: "rgba(244, 63, 94, 0.45)",
    foreground: "#ffffff",
    ctaFrom: "#fb7185",
    ctaTo: "#e11d48",
  },
  silver: {
    nameZh: "鈦晶銀",
    nameEn: "Titanium Silver",
    hex: "#e2e8f0",
    primary: "#e2e8f0",
    ring: "rgba(226, 232, 240, 0.42)",
    foreground: "#090a0d",
    ctaFrom: "#f8fafc",
    ctaTo: "#cbd5e1",
  },
};

export const SURFACE_PALETTE: Record<
  SurfaceTone,
  {
    nameZh: string;
    nameEn: string;
    descZh: string;
    bg: string;
    sidebar: string;
    surface: string;
    raised: string;
    popover: string;
    border: string;
  }
> = {
  oled: {
    nameZh: "OLED 極致純黑",
    nameEn: "OLED Pure Black",
    descZh: "0 nit 絕對純黑畫布配微光炭黑卡片，最高對比度與頂級深色質感",
    bg: "#000000",
    sidebar: "#060608",
    surface: "#0e0e11",
    raised: "#18181d",
    popover: "#15151a",
    border: "rgba(255, 255, 255, 0.08)",
  },
  noir: {
    nameZh: "Noir 黑曜墨黑",
    nameEn: "Noir Obsidian",
    descZh: "深邃黑曜石微霧層次，柔和護眼的旗艦暗色底座",
    bg: "#090a0d",
    sidebar: "#0d0e12",
    surface: "#131419",
    raised: "#1c1e25",
    popover: "#181a21",
    border: "rgba(255, 255, 255, 0.085)",
  },
  carbon: {
    nameZh: "Carbon 碳纖暗黑",
    nameEn: "Carbon Matrix",
    descZh: "炭黑啞光，高密度數據閱讀專屬中性灰階",
    bg: "#0d0d10",
    sidebar: "#111115",
    surface: "#17171c",
    raised: "#212128",
    popover: "#1c1c23",
    border: "rgba(255, 255, 255, 0.08)",
  },
  titanium: {
    nameZh: "Titanium 冷鈦灰",
    nameEn: "Titanium Slate",
    descZh: "太空冷灰精密層次，柔和低對比長時盯盤",
    bg: "#12151a",
    sidebar: "#161a21",
    surface: "#1c2028",
    raised: "#252b36",
    popover: "#20252f",
    border: "rgba(255, 255, 255, 0.095)",
  },
  midnight: {
    nameZh: "Midnight 幽藍深空",
    nameEn: "Deep Midnight",
    descZh: "深海幽藍色系，深夜盯盤低眩光專屬",
    bg: "#070b14",
    sidebar: "#0b101c",
    surface: "#101726",
    raised: "#182236",
    popover: "#141d2e",
    border: "rgba(120, 175, 255, 0.12)",
  },
  "emerald-dark": {
    nameZh: "Void 墨玉深玄",
    nameEn: "Emerald Void",
    descZh: "極暗墨玉底色，高對比低疲勞暗調終端",
    bg: "#050c08",
    sidebar: "#08120c",
    surface: "#0d1b13",
    raised: "#14271d",
    popover: "#102117",
    border: "rgba(52, 211, 153, 0.12)",
  },
};

export const COLOR_CONVENTIONS: Record<
  ColorConvention,
  {
    nameZh: string;
    nameEn: string;
    descZh: string;
    upColor: string;
    downColor: string;
    upHex: string;
    downHex: string;
  }
> = {
  "green-up": {
    nameZh: "綠漲紅跌 (國際標準)",
    nameEn: "Green Up / Red Down",
    descZh: "Binance, OKX Global, TradingView, 國際加密與美股標準",
    upColor: "oklch(0.78 0.15 165)",
    downColor: "oklch(0.64 0.20 22)",
    upHex: "#10b981",
    downHex: "#f43f5e",
  },
  "red-up": {
    nameZh: "紅漲綠跌 (華人慣例)",
    nameEn: "Red Up / Green Down",
    descZh: "台股、A股、中資期貨終端，華人傳統看盤習慣",
    upColor: "oklch(0.64 0.20 22)",
    downColor: "oklch(0.78 0.15 165)",
    upHex: "#ef4444",
    downHex: "#10b981",
  },
  "blue-up": {
    nameZh: "天藍漲珊瑚跌 (色盲友善)",
    nameEn: "Blue Up / Coral Down",
    descZh: "Bloomberg 彭博專業版標配，色盲友善高辨識度",
    upColor: "oklch(0.74 0.15 220)",
    downColor: "oklch(0.68 0.18 20)",
    upHex: "#38bdf8",
    downHex: "#fb7185",
  },
  "gold-up": {
    nameZh: "金黃漲紫羅蘭跌 (奢華高對比)",
    nameEn: "Amber Up / Purple Down",
    descZh: "極致暗房高對比度，奢華金色多頭與霓虹紫空頭",
    upColor: "oklch(0.80 0.16 85)",
    downColor: "oklch(0.72 0.18 300)",
    upHex: "#fbbf24",
    downHex: "#c084fc",
  },
};

export const FONT_SCALES: Record<
  FontScale,
  {
    nameZh: string;
    nameEn: string;
    descZh: string;
    rootFontSize: string;
    uiScale: string;
  }
> = {
  "compact-85": {
    nameZh: "85% 極致緊湊",
    nameEn: "Ultra Compact",
    descZh: "彭博高密度模式，單屏容納 35+ 行合約，適合 4K/多螢幕",
    rootFontSize: "13.6px",
    uiScale: "0.85",
  },
  "compact-92": {
    nameZh: "92% 專業緊湊",
    nameEn: "Pro Compact",
    descZh: "OKX / 幣安專業版手感，高信息量與可讀性均衡",
    rootFontSize: "14.7px",
    uiScale: "0.92",
  },
  "standard-100": {
    nameZh: "100% 均衡標準",
    nameEn: "Standard",
    descZh: "黃金比例標準字號，兼顧舒適感與排版美學",
    rootFontSize: "16px",
    uiScale: "1.0",
  },
  "relaxed-112": {
    nameZh: "112% 舒適清晰",
    nameEn: "Relaxed",
    descZh: "字體與數據明顯放大，緩解長時間看盤視覺疲勞",
    rootFontSize: "17.9px",
    uiScale: "1.12",
  },
  "large-125": {
    nameZh: "125% 舒視大字",
    nameEn: "Large View",
    descZh: "護眼大字體，遠距螢幕看盤與夜間操作清晰無比",
    rootFontSize: "20px",
    uiScale: "1.25",
  },
};

export const FONT_FAMILIES: Record<
  FontFamily,
  {
    nameZh: string;
    nameEn: string;
    descZh: string;
    cssFamily: string;
  }
> = {
  plex: {
    nameZh: "IBM Plex Sans（旗艦推薦）",
    nameEn: "IBM Plex Sans",
    descZh: "專業金融終端無襯線介面配清晰等寬數字，層次銳利易掃讀",
    cssFamily: "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang TC', 'Noto Sans TC', 'Microsoft JhengHei', sans-serif",
  },
  "sf-pro": {
    nameZh: "System Sans（洗鍊原感）",
    nameEn: "System Sans",
    descZh: "macOS / Windows 原生俐落無襯線排版，細膩字重階梯",
    cssFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang TC', 'Noto Sans TC', 'Microsoft JhengHei', sans-serif",
  },
  jetbrains: {
    nameZh: "幾何現代（精簡數據）",
    nameEn: "Modern Sans + Mono",
    descZh: "清爽無襯線介面搭配 JetBrains Mono 數值對齊，兼顧閱讀與密度",
    cssFamily: "'IBM Plex Sans', 'Segoe UI', 'Noto Sans TC', sans-serif",
  },
  "space-grotesk": {
    nameZh: "Space Grotesk（科技幾何）",
    nameEn: "Space Grotesk",
    descZh: "現代幾何無襯線搭配等寬數值，銳利數位終端風格",
    cssFamily: "'Space Grotesk', 'IBM Plex Sans', 'Noto Sans TC', sans-serif",
  },
};

export function applyDomSettings(
  surfaceTone: SurfaceTone,
  accentColor: AccentColor,
  colorConvention: ColorConvention,
  fontScale: FontScale,
  fontFamily: FontFamily = "plex"
) {
  if (typeof document === "undefined") return;
  if (typeof document === "undefined") return;
  // CatOS v2 為唯一正式前端：由 v2ThemeStore 單一掌管 :root 變數，嚴禁舊版 v1 模組覆寫 --primary / --up / --down / --font-sans
  if (
    (typeof window !== "undefined" && (window as unknown as { __CATOS_V2__?: boolean }).__CATOS_V2__) ||
    document.body?.classList.contains("v2-body")
  ) {
    return;
  }
  const root = document.documentElement;
  const body = document.body;

  // 1. 全域字體縮放與數據密度 (雙軌驅動：root fontSize + --ui-font-scale)
  const scale = FONT_SCALES[fontScale] || FONT_SCALES["standard-100"];
  root.style.fontSize = scale.rootFontSize;
  root.style.setProperty("--ui-font-scale", scale.uiScale);
  root.style.setProperty("--ui-content-scale", scale.uiScale);

  // 2. 字體家族風格（介面統一用乾淨無襯線，數字由 .num / .font-mono 獨立控管）
  const font = FONT_FAMILIES[fontFamily] || FONT_FAMILIES.plex;
  root.style.setProperty("--font-primary-family", font.cssFamily);
  root.style.setProperty("--font-sans", font.cssFamily);
  root.style.setProperty("--font-display", font.cssFamily);
  if (body) {
    body.style.fontFamily = font.cssFamily;
  }

  // 3. 系統底座外觀 (同時覆寫變數與實體 DOM，確保 100% 即時反應)
  const surf = SURFACE_PALETTE[surfaceTone] || SURFACE_PALETTE.oled;
  root.style.setProperty("--background", surf.bg);
  root.style.setProperty("--color-background", surf.bg);
  root.style.setProperty("--sidebar", surf.sidebar);
  root.style.setProperty("--color-sidebar", surf.sidebar);
  root.style.setProperty("--surface", surf.surface);
  root.style.setProperty("--color-surface", surf.surface);
  root.style.setProperty("--surface-raised", surf.raised);
  root.style.setProperty("--color-surface-raised", surf.raised);
  root.style.setProperty("--card", surf.surface);
  root.style.setProperty("--color-card", surf.surface);
  root.style.setProperty("--popover", surf.popover);
  root.style.setProperty("--color-popover", surf.popover);
  root.style.setProperty("--secondary", surf.raised);
  root.style.setProperty("--color-secondary", surf.raised);
  root.style.setProperty("--border", surf.border);
  root.style.setProperty("--color-border", surf.border);
  root.style.setProperty("--sidebar-border", surf.border);
  root.style.setProperty("--color-sidebar-border", surf.border);

  if (body) {
    body.style.backgroundColor = surf.bg;
  }

  // 4. 系統強調光色 (與漲跌色徹底分開；同步更新柔光漸層 CTA 與焦點環)
  const acc = ACCENT_PALETTE[accentColor] || ACCENT_PALETTE.amber;
  root.style.setProperty("--primary", acc.primary);
  root.style.setProperty("--color-primary", acc.primary);
  root.style.setProperty("--primary-foreground", acc.foreground);
  root.style.setProperty("--color-primary-foreground", acc.foreground);
  root.style.setProperty("--gold", acc.primary);
  root.style.setProperty("--color-gold", acc.primary);
  root.style.setProperty("--gold-bright", acc.ctaFrom);
  root.style.setProperty("--color-gold-bright", acc.ctaFrom);
  root.style.setProperty("--cta-from", acc.ctaFrom);
  root.style.setProperty("--cta-to", acc.ctaTo);
  root.style.setProperty("--accent", `color-mix(in oklab, ${acc.primary} 14%, ${surf.surface})`);
  root.style.setProperty("--color-accent", `color-mix(in oklab, ${acc.primary} 14%, ${surf.surface})`);
  root.style.setProperty("--accent-hex", acc.hex);
  root.style.setProperty("--ring", acc.ring);
  root.style.setProperty("--color-ring", acc.ring);

  // 5. 金融漲跌色彩慣例 (獨立正交維度)
  const conv = COLOR_CONVENTIONS[colorConvention] || COLOR_CONVENTIONS["green-up"];
  root.style.setProperty("--up", conv.upColor);
  root.style.setProperty("--color-up", conv.upColor);
  root.style.setProperty("--down", conv.downColor);
  root.style.setProperty("--color-down", conv.downColor);

  // 注入全域 attribute 供 CSS 選擇器精準匹配
  root.setAttribute("data-surface-tone", surfaceTone);
  root.setAttribute("data-accent", accentColor);
  root.setAttribute("data-color-conv", colorConvention);
  root.setAttribute("data-font-scale", fontScale);
}

function loadInitialState(): Partial<PersonalOsState> {
  if (typeof window === "undefined") return {};
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) return JSON.parse(raw);
    // 無痛遷移 v3 個人身分與看盤設定，但自動啟用 v4 全新 OLED 純黑無襯線視覺基準
    const legacy = localStorage.getItem(LEGACY_STORAGE_KEY_V3);
    if (legacy) {
      const prev = JSON.parse(legacy) as Partial<PersonalOsState>;
      const migratedAvatar = prev.avatar && prev.avatar !== "⚡" && prev.avatar !== "≡" ? prev.avatar : "";
      return {
        avatar: migratedAvatar,
        displayName: prev.displayName,
        subAccountAlias: prev.subAccountAlias,
        traderBadge: prev.traderBadge,
        colorConvention: prev.colorConvention,
        fontScale: prev.fontScale,
      };
    }
  } catch {}
  return {};
}

const initial = loadInitialState();
const defaultTone: SurfaceTone = (initial.surfaceTone as SurfaceTone) || "oled";
const defaultAccent: AccentColor = (initial.accentColor as AccentColor) || "amber";
const defaultColor: ColorConvention = (initial.colorConvention as ColorConvention) || "green-up";
const defaultFont: FontScale = (initial.fontScale as FontScale) || "standard-100";
const defaultFontFamily: FontFamily = (initial.fontFamily as FontFamily) || "plex";

if (typeof document !== "undefined") {
  applyDomSettings(defaultTone, defaultAccent, defaultColor, defaultFont, defaultFontFamily);
}

export const usePersonalOs = create<PersonalOsState>((set, get) => ({
  avatar: initial.avatar ?? "",
  avatarId: initial.avatarId || "obsidian-cat",
  customAvatarUrl: initial.customAvatarUrl || "",
  displayName: initial.displayName || "CatOS",
  subAccountAlias: initial.subAccountAlias || "OKX-SWAP-01",
  traderBadge: initial.traderBadge || "TRADER",

  interfaceMode: initial.interfaceMode === "lite" ? "lite" : "pro",
  overviewLayout: (() => {
    if (initial.overviewLayout === "workspace" || initial.overviewLayout === "focus") {
      return initial.overviewLayout;
    }
    if (typeof window !== "undefined") {
      try {
        if (window.localStorage.getItem("catos_overview_view_v1") === "pro") return "workspace";
      } catch {}
    }
    return "focus";
  })(),
  showStatusBar: typeof initial.showStatusBar === "boolean" ? initial.showStatusBar : true,
  pinnedTopControls: Array.isArray(initial.pinnedTopControls)
    ? (initial.pinnedTopControls.filter((x): x is PinnedTopControl => x === "refresh" || x === "layout" || x === "showcase"))
    : [],
  liteModules: { ...DEFAULT_LITE_MODULES, ...(initial.liteModules || {}) },

  surfaceTone: defaultTone,
  accentColor: defaultAccent,
  fontFamily: defaultFontFamily,
  colorConvention: defaultColor,
  fontScale: defaultFont,

  setAvatar: (avatar) => {
    set({ avatar });
    save(get());
  },

  setAvatarId: (avatarId) => {
    set({ avatarId, customAvatarUrl: "" });
    save(get());
  },

  setCustomAvatarUrl: (customAvatarUrl) => {
    set({ customAvatarUrl });
    save(get());
  },

  setInterfaceMode: (interfaceMode) => {
    set({ interfaceMode });
    save(get());
  },

  setOverviewLayout: (overviewLayout) => {
    set({ overviewLayout });
    save(get());
  },

  setShowStatusBar: (showStatusBar) => {
    set({ showStatusBar });
    save(get());
  },

  togglePinnedTopControl: (id) => {
    const cur = get().pinnedTopControls;
    const next = cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id];
    set({ pinnedTopControls: next });
    save(get());
  },

  toggleLiteModule: (route) => {
    const cur = get().liteModules;
    set({ liteModules: { ...cur, [route]: !cur[route] } });
    save(get());
  },

  resetLiteModules: () => {
    set({ liteModules: { ...DEFAULT_LITE_MODULES } });
    save(get());
  },

  setDisplayName: (displayName) => {
    set({ displayName });
    save(get());
  },

  setSubAccountAlias: (subAccountAlias) => {
    set({ subAccountAlias });
    save(get());
  },

  setTraderBadge: (traderBadge) => {
    set({ traderBadge });
    save(get());
  },

  setSurfaceTone: (surfaceTone) => {
    set({ surfaceTone });
    const s = get();
    applyDomSettings(surfaceTone, s.accentColor, s.colorConvention, s.fontScale, s.fontFamily);
    save(s);
  },

  setAccentColor: (accentColor) => {
    set({ accentColor });
    const s = get();
    applyDomSettings(s.surfaceTone, accentColor, s.colorConvention, s.fontScale, s.fontFamily);
    save(s);
  },

  setFontFamily: (fontFamily) => {
    set({ fontFamily });
    const s = get();
    applyDomSettings(s.surfaceTone, s.accentColor, s.colorConvention, s.fontScale, fontFamily);
    save(s);
  },

  setColorConvention: (colorConvention) => {
    set({ colorConvention });
    const s = get();
    applyDomSettings(s.surfaceTone, s.accentColor, colorConvention, s.fontScale, s.fontFamily);
    save(s);
  },

  setFontScale: (fontScale) => {
    set({ fontScale });
    const s = get();
    applyDomSettings(s.surfaceTone, s.accentColor, s.colorConvention, fontScale, s.fontFamily);
    save(s);
  },

  applyPreset: (presetId) => {
    const p = THEME_PRESETS.find((x) => x.id === presetId);
    if (!p) return;
    set({
      surfaceTone: p.surfaceTone,
      accentColor: p.accentColor,
      colorConvention: p.colorConvention,
      fontFamily: p.fontFamily,
    });
    const s = get();
    applyDomSettings(p.surfaceTone, p.accentColor, p.colorConvention, s.fontScale, p.fontFamily);
    save(s);
  },
}));

function save(state: PersonalOsState) {
  if (typeof window === "undefined") return;
  try {
    const payload = {
      avatar: state.avatar,
      avatarId: state.avatarId,
      customAvatarUrl: state.customAvatarUrl,
      displayName: state.displayName,
      subAccountAlias: state.subAccountAlias,
      traderBadge: state.traderBadge,
      interfaceMode: state.interfaceMode,
      overviewLayout: state.overviewLayout,
      showStatusBar: state.showStatusBar,
      pinnedTopControls: state.pinnedTopControls,
      liteModules: state.liteModules,
      surfaceTone: state.surfaceTone,
      accentColor: state.accentColor,
      fontFamily: state.fontFamily,
      colorConvention: state.colorConvention,
      fontScale: state.fontScale,
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
  } catch {}
}
