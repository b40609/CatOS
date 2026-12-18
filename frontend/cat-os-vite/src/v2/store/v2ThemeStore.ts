import { create } from "zustand";

export type V2FontFamily = "plex" | "inter" | "swiss-serif" | "jetbrains";
export type V2ColorConvention = "intl" | "tw";
export type V2Language = "zh-TW" | "en";
export type V2SurfaceMaterial = "oled" | "mica" | "acrylic";
export type V2WallpaperStyle = "none" | "silver-mist" | "ambient-aura" | "swiss-grid" | "custom-image";
export type V2SidebarStyle = "seamless" | "floating";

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
  /** 側邊欄結構風格：A1 seamless（無縫純黑） / A2 floating（圓角浮島卡片，與總覽卡同源） */
  sidebarStyle: V2SidebarStyle;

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

/** 開箱原廠預設：純黑細線（#000000 畫布 ＋ A2 圓角浮島側欄 ＋ 極致融入純黑卡面 ＋ 淡灰 1px 細線 ＋ 12px 精工圓角，零強制彩光） */
export const SWISS_NOIR_DEFAULT: V2ThemeConfig = {
  material: "oled",
  bgLightness: 0,
  cardElevation: 2,
  cardOpacity: 100,
  glassBlur: 0,
  borderOpacity: 8.5,
  shadowDepth: 0,
  wallpaper: "none",
  wallpaperUrl: "",
  wallpaperOpacity: 24,
  wallpaperBlur: 0,
  sidebarStyle: "floating",
  accentHue: 39,
  accentSat: 52,
  accentLight: 64,
  tintStrength: 0,
  accentOnSidebar: false,
  accentOnCardGlow: false,
  fontFamily: "inter",
  fontScale: 100,
  monoTracking: 0,
  contrastBoost: 100,
  cardRadius: 12,
  density: 100,
  motionScale: 100,
  colorConvention: "intl",
  language: "zh-TW",
};

export const BUILTIN_PROFILES: V2WorkspaceProfile[] = [
  {
    id: "swiss-noir",
    name: "純黑細線",
    tag: "預設",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: { ...SWISS_NOIR_DEFAULT },
  },
  {
    id: "velvet-matte",
    name: "霧黑絲絨",
    tag: "霧黑",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: {
      ...SWISS_NOIR_DEFAULT,
      material: "oled",
      bgLightness: 0,
      cardElevation: 5,
      borderOpacity: 7.5,
      wallpaper: "none",
      cardRadius: 12,
    },
  },
  {
    id: "smoked-glass",
    name: "煙燻玻璃",
    tag: "玻璃",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: {
      ...SWISS_NOIR_DEFAULT,
      material: "acrylic",
      bgLightness: 0,
      cardElevation: 3,
      cardOpacity: 56,
      glassBlur: 24,
      borderOpacity: 9,
      shadowDepth: 25,
      wallpaper: "silver-mist",
      wallpaperOpacity: 22,
      wallpaperBlur: 0,
      cardRadius: 12,
    },
  },
  {
    id: "ultra-clear-glass",
    name: "超透冰晶",
    tag: "超透",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: {
      ...SWISS_NOIR_DEFAULT,
      material: "acrylic",
      bgLightness: 0,
      cardElevation: 2,
      cardOpacity: 8,
      glassBlur: 28,
      borderOpacity: 13,
      shadowDepth: 22,
      wallpaper: "silver-mist",
      wallpaperOpacity: 32,
      wallpaperBlur: 0,
      cardRadius: 12,
    },
  },
  {
    id: "borderless-ghost",
    name: "無框懸浮",
    tag: "極簡",
    isBuiltin: true,
    updatedAt: "2026-12-08",
    theme: {
      ...SWISS_NOIR_DEFAULT,
      material: "mica",
      bgLightness: 0,
      cardElevation: 1,
      cardOpacity: 100,
      glassBlur: 0,
      borderOpacity: 3,
      shadowDepth: 0,
      wallpaper: "none",
      cardRadius: 12,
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

function blendRgbaOverHex(r: number, g: number, b: number, alpha: number, bgHex: string): string {
  const clean = bgHex.trim().replace(/^#/, "");
  const br = clean.length === 6 ? parseInt(clean.slice(0, 2), 16) : 0;
  const bg = clean.length === 6 ? parseInt(clean.slice(2, 4), 16) : 0;
  const bb = clean.length === 6 ? parseInt(clean.slice(4, 6), 16) : 0;
  const a = Math.max(0, Math.min(1, alpha));
  const mix = (fg: number, base: number) =>
    Math.max(0, Math.min(255, Math.round(fg * a + base * (1 - a))))
      .toString(16)
      .padStart(2, "0");
  return `#${mix(r, br)}${mix(g, bg)}${mix(b, bb)}`.toUpperCase();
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
    sans: '"IBM Plex Sans", "IBM Plex Sans Fallback", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif',
    display: '"IBM Plex Sans", "IBM Plex Sans Fallback", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif',
  },
  inter: {
    sans: '"Inter", "Inter Fallback", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif',
    display: '"Inter", "Inter Fallback", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif',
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

export interface V2ChartPalette {
  bgHex: string;
  surfaceHex: string;
  raisedHex: string;
  accentHex: string;
  accentInk: string;
  upHex: string;
  downHex: string;
  mutedHex: string;
  fgHex: string;
}

/** 將 V2 主題設定解析為具體 Hex 色票，供 Canvas／KLineCharts／Recharts 等不吃 CSS 變數的繪圖引擎共用 */
export function resolveV2ChartPalette(cfg: V2ThemeConfig): V2ChartPalette {
  const tintSat = Math.round((cfg.tintStrength / 100) * 14);
  const surfaceHue = tintSat > 2 ? cfg.accentHue : 225;
  const baseSat = tintSat > 2 ? tintSat : 9;

  const bgHex = hslToHex(surfaceHue, Math.round(tintSat * 0.4), cfg.bgLightness);
  const surfaceHex = hslToHex(surfaceHue, baseSat, Math.min(20, cfg.bgLightness + cfg.cardElevation));
  const raisedHex = hslToHex(surfaceHue, baseSat + 2, Math.min(24, cfg.bgLightness + cfg.cardElevation + 3.5));
  const accentHex = hslToHex(cfg.accentHue, cfg.accentSat, cfg.accentLight);
  const accentInk = cfg.accentLight >= 52 ? "#0A0907" : "#F5F7FA";
  const mutedL = Math.max(50, Math.min(80, Math.round(60 * (cfg.contrastBoost / 100))));
  const mutedHex = hslToHex(220, 7, mutedL);
  const upHex = cfg.colorConvention === "tw" ? "#F05A67" : "#24C98B";
  const downHex = cfg.colorConvention === "tw" ? "#24C98B" : "#F05A67";

  return {
    bgHex,
    surfaceHex,
    raisedHex,
    accentHex,
    accentInk,
    upHex,
    downHex,
    mutedHex,
    fgHex: "#F5F7FA",
  };
}

export function applyV2ThemeToDom(cfg: V2ThemeConfig): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  // 純淨黑曜石石墨表面（低色偏冷中性灰階，不發黃混濁；色調微染僅在拉高 tintStrength 時介入）
  const tintSat = Math.round((cfg.tintStrength / 100) * 14);
  const surfaceHue = tintSat > 2 ? cfg.accentHue : 225;
  const baseSat = tintSat > 2 ? tintSat : 9;

  const { bgHex, surfaceHex, raisedHex, accentHex, accentInk, mutedHex, upHex, downHex } =
    resolveV2ChartPalette(cfg);
  // A1 無縫側邊欄預設直接融入純黑畫布，不再浮出灰藍厚柱；僅於開啟側欄微染時輕微抬升色調
  const sidebarHex = cfg.accentOnSidebar
    ? hslToHex(surfaceHue, Math.min(20, tintSat + 6), Math.min(14, cfg.bgLightness + 2.2))
    : bgHex;
  const popoverHex = hslToHex(surfaceHue, baseSat + 2, Math.min(22, cfg.bgLightness + cfg.cardElevation + 2));

  const effectiveBorderOpacity = Math.min(38, cfg.borderOpacity * (cfg.contrastBoost / 100));
  const borderAlpha = (effectiveBorderOpacity / 100).toFixed(3);
  const borderStrongAlpha = Math.min(0.5, (effectiveBorderOpacity / 100) * 2).toFixed(3);

  // 對比增強影響次要文字亮度（純淨中性冷灰，告別混濁暗褐，保底 WCAG AA 可讀對比）
  const dimL = Math.max(46, Math.min(68, Math.round(50 * (cfg.contrastBoost / 100))));
  const dimHex = hslToHex(220, 6, dimL);

  const effectiveBlur = cfg.material === "acrylic" ? Math.max(0, cfg.glassBlur) : 0;
  const shadowAlpha = ((cfg.shadowDepth / 100) * 0.45).toFixed(2);
  const cardShadow =
    cfg.shadowDepth > 0
      ? `0 ${Math.round(4 + cfg.shadowDepth * 0.14)}px ${Math.round(14 + cfg.shadowDepth * 0.3)}px rgba(0, 0, 0, ${shadowAlpha})`
      : "none";

  // 統一驅動總覽卡片與頂欄／側欄材質（純黑細線→霧黑絲絨滑桿 / 透感玻璃超透→煙燻滑桿 / 無框懸浮，全與背景解耦）
  const borderNum = Number(borderAlpha);
  const hoverBorderAlpha = Math.min(0.32, Math.max(0.11, borderNum + 0.065)).toFixed(3);
  let leafBg = surfaceHex;
  let leafBgHover = surfaceHex;
  let leafBgSolid = surfaceHex;
  let leafBlurCss = "none";
  let leafShadowCss = cardShadow;
  let chromeTopbarBg = bgHex;
  let chromeSidebarBg = sidebarHex;
  let chromeBlurCss = "none";

  if (cfg.material === "oled") {
    // 黑細線 (cardElevation ~2) → 霧黑絲絨 (cardElevation ~5+) 無段滑桿控制
    leafBg = surfaceHex;
    leafBgHover = surfaceHex;
    leafBgSolid = surfaceHex;
    const velvetHighlight = cfg.cardElevation >= 4 ? "inset 0 1px 0 rgba(255, 255, 255, 0.035)" : "";
    const parts = [velvetHighlight, cardShadow !== "none" ? cardShadow : ""].filter(Boolean);
    leafShadowCss = parts.length ? parts.join(", ") : "none";
  } else if (cfg.material === "acrylic") {
    // 玻璃滑桿：cardOpacity 4..24 = 超透液態玻璃漸層；25..88 = 煙燻→深霧半透暗玻璃
    const op = Math.max(4, Math.min(92, cfg.cardOpacity));
    if (op <= 24) {
      const t = (op - 4) / 20;
      const hi = (0.045 + t * 0.04).toFixed(3);
      const midNum = 0.014 + t * 0.025;
      const mid = midNum.toFixed(3);
      const lo = (0.026 + t * 0.032).toFixed(3);
      leafBg = `linear-gradient(145deg, rgba(255, 255, 255, ${hi}) 0%, rgba(255, 255, 255, ${mid}) 55%, rgba(255, 255, 255, ${lo}) 100%)`;
      leafBgHover = leafBg;
      leafBgSolid = blendRgbaOverHex(255, 255, 255, midNum, bgHex);
      const rimTop = (0.14 + (1 - t) * 0.05).toFixed(3);
      leafShadowCss = `inset 0 1px 0 rgba(255, 255, 255, ${rimTop}), inset 1px 0 0 rgba(255, 255, 255, 0.065), 0 8px 30px rgba(0, 0, 0, 0.26)`;
    } else {
      const alphaNum = op / 100;
      const alpha = alphaNum.toFixed(2);
      leafBg = `rgba(9, 11, 15, ${alpha})`;
      leafBgHover = leafBg;
      leafBgSolid = blendRgbaOverHex(9, 11, 15, alphaNum, bgHex);
      const rimTop = Math.max(0.05, 0.11 - ((op - 24) / 68) * 0.05).toFixed(3);
      leafShadowCss = `inset 0 1px 0 rgba(255, 255, 255, ${rimTop}), 0 6px 24px rgba(0, 0, 0, 0.30)`;
    }
    const sat = op <= 24 ? 150 : 130;
    leafBlurCss = effectiveBlur > 0 ? `blur(${effectiveBlur}px) saturate(${sat}%)` : "none";
    const chromeAlpha = Math.max(0.42, Math.min(0.76, 0.42 + (op / 100) * 0.36)).toFixed(2);
    chromeTopbarBg = `rgba(6, 8, 12, ${chromeAlpha})`;
    chromeSidebarBg = `rgba(7, 9, 13, ${chromeAlpha})`;
    chromeBlurCss = effectiveBlur > 0 ? `blur(${Math.max(12, Math.round(effectiveBlur * 0.85))}px) saturate(135%)` : "none";
  } else {
    // 無框懸浮（mica）：卡片感趨近於零，滑鼠移入才浮出淡灰細線
    const baseWhiteNum = 0.008 + Math.min(0.025, cfg.cardElevation * 0.003);
    const baseWhite = baseWhiteNum.toFixed(3);
    leafBg = `rgba(255, 255, 255, ${baseWhite})`;
    leafBgHover = `rgba(255, 255, 255, ${(baseWhiteNum + 0.014).toFixed(3)})`;
    leafBgSolid = blendRgbaOverHex(255, 255, 255, baseWhiteNum, bgHex);
    leafShadowCss = "none";
  }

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

  root.style.setProperty("--v2-leaf-bg", leafBg);
  root.style.setProperty("--v2-leaf-bg-hover", leafBgHover);
  root.style.setProperty("--v2-leaf-bg-solid", leafBgSolid);
  root.style.setProperty("--v2-leaf-border", `rgba(255, 255, 255, ${borderAlpha})`);
  root.style.setProperty("--v2-leaf-border-hover", `rgba(255, 255, 255, ${hoverBorderAlpha})`);
  root.style.setProperty("--v2-leaf-blur", leafBlurCss);
  root.style.setProperty("--v2-leaf-shadow", leafShadowCss);
  root.style.setProperty("--v2-shell-topbar-bg", chromeTopbarBg);
  root.style.setProperty("--v2-shell-sidebar-bg", chromeSidebarBg);
  root.style.setProperty("--v2-shell-chrome-blur", chromeBlurCss);

  root.style.setProperty("--v2-border-alpha", borderAlpha);
  root.style.setProperty("--v2-border", `rgba(255, 255, 255, ${borderAlpha})`);
  root.style.setProperty("--v2-border-strong", `rgba(255, 255, 255, ${borderStrongAlpha})`);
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

  root.style.setProperty("--v2-up", upHex);
  root.style.setProperty(
    "--v2-up-soft",
    cfg.colorConvention === "tw" ? "rgba(240, 90, 103, 0.14)" : "rgba(36, 201, 139, 0.14)"
  );
  root.style.setProperty("--v2-down", downHex);
  root.style.setProperty(
    "--v2-down-soft",
    cfg.colorConvention === "tw" ? "rgba(36, 201, 139, 0.14)" : "rgba(240, 90, 103, 0.14)"
  );

  root.lang = cfg.language === "en" ? "en" : "zh-Hant";
}

const STORAGE_THEME_KEY = "catos_v2_theme_cfg_v4_surface";
const STORAGE_PROFILES_KEY = "catos_v2_profiles_v2";
const STORAGE_ACTIVE_PROFILE_KEY = "catos_v2_active_profile_v2";
const STORAGE_SIDEBAR_MIGRATED_KEY = "catos_v2_sidebar_default_a2_v1";

function loadInitialTheme(): V2ThemeConfig {
  if (typeof window === "undefined") return { ...SWISS_NOIR_DEFAULT };
  try {
    const raw = localStorage.getItem(STORAGE_THEME_KEY);
    const migrated = localStorage.getItem(STORAGE_SIDEBAR_MIGRATED_KEY) === "1";
    if (!raw) {
      if (!migrated) localStorage.setItem(STORAGE_SIDEBAR_MIGRATED_KEY, "1");
      return { ...SWISS_NOIR_DEFAULT };
    }
    const parsed = JSON.parse(raw) as Partial<V2ThemeConfig>;
    const merged: V2ThemeConfig = { ...SWISS_NOIR_DEFAULT, ...parsed };
    // 一次性預設升級：原預設為 A1 seamless，切換為 A2 floating 浮島卡片後保留其他自訂，之後完全尊重使用者手動切換 A1/A2
    if (!migrated) {
      if (!parsed.sidebarStyle || parsed.sidebarStyle === "seamless") {
        merged.sidebarStyle = "floating";
        localStorage.setItem(STORAGE_THEME_KEY, JSON.stringify(merged));
      }
      localStorage.setItem(STORAGE_SIDEBAR_MIGRATED_KEY, "1");
    }
    return merged;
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
  restoreProfile: (profile: V2WorkspaceProfile) => void;
  importProfileJson: (jsonText: string) => { ok: boolean; error?: string; profile?: V2WorkspaceProfile };
}

const initialConfig = loadInitialTheme();
const initialCustom = loadCustomProfiles();
const initialActiveId: string | null = (() => {
  if (typeof window === "undefined") return "swiss-noir";
  try {
    const storedActive = localStorage.getItem(STORAGE_ACTIVE_PROFILE_KEY);
    if (storedActive) {
      const valid =
        BUILTIN_PROFILES.some((p) => p.id === storedActive) ||
        initialCustom.some((p) => p.id === storedActive);
      return valid ? storedActive : null;
    }
    // 只有在尚未存過任何自訂設定時，預設選中 swiss-noir；若使用者已手動微調並清空 activeProfileId，重整後不假打勾
    return localStorage.getItem(STORAGE_THEME_KEY) ? null : "swiss-noir";
  } catch {
    return "swiss-noir";
  }
})();

function persistConfig(cfg: V2ThemeConfig, activeId: string | null) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(STORAGE_THEME_KEY, JSON.stringify(cfg));
    localStorage.setItem(STORAGE_SIDEBAR_MIGRATED_KEY, "1");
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
    const next = {
      ...SWISS_NOIR_DEFAULT,
      ...found.theme,
      ...(found.isBuiltin ? { sidebarStyle: get().config.sidebarStyle } : {}),
    };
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
    persistConfig(get().config, id);
    set({ customProfiles: nextList, activeProfileId: id });
  },

  deleteProfile: (id) => {
    const state = get();
    const nextList = state.customProfiles.filter((p) => p.id !== id);
    const nextActiveId = state.activeProfileId === id ? null : state.activeProfileId;
    persistProfiles(nextList);
    if (state.activeProfileId === id) {
      persistConfig(state.config, null);
    }
    set({
      customProfiles: nextList,
      activeProfileId: nextActiveId,
    });
  },

  restoreProfile: (profile) => {
    const exists = get().customProfiles.some((p) => p.id === profile.id);
    if (exists) return;
    const nextList = [profile, ...get().customProfiles];
    persistProfiles(nextList);
    set({ customProfiles: nextList });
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
