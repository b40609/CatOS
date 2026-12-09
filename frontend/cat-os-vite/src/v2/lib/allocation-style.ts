/**
 * CatOS v2 「曝險與配置」語意視圖與雙環樣式系統（方案 A）
 *
 * - 四分頁依資料語意預設最適圖表（可各自覆寫並持久化至 localStorage）：
 *   - 幣種（coin）：預設 bullet（風控子彈列），可切 dual（雙環）/ treemap（權重×盈虧）
 *   - Bot（bot）：預設 dual（目標×實倉雙環），可切 bullet（額度子彈列）/ treemap（巢狀矩形）
 *   - 多空（direction）：預設 diverging（雙向多空曝險軸），可切 dual（父子多空雙環）
 *   - 矩陣（matrix）：策略 × 幣種交叉曝險矩陣
 * - 雙環提供三款經實證之機構結構：nested（D1 父子對齊）/ target（D2 目標×實倉）/ bezel（D3 光學切面襯環）
 * - 摘要建築格提供「卡片下（footer，預設）」與「卡片上（top）」兩款純文字零進度條架構，以及「隱藏（none）」
 */

export type AllocationDimension = "coin" | "bot" | "direction" | "matrix";
export type AllocationViewMode = "bullet" | "dual" | "treemap" | "diverging" | "matrix";
export type AllocationDualVariant = "nested" | "target" | "bezel";
export type AllocationListStyle = "hairline" | "clean" | "micro";
export type AllocationIdleMode = "tray" | "inline";
export type AllocationSummaryBand = "top" | "none" | "footer";

export interface AllocationStyleConfig {
  views: Record<AllocationDimension, AllocationViewMode>;
  dualVariant: AllocationDualVariant;
  listStyle: AllocationListStyle;
  idleMode: AllocationIdleMode;
  summaryBand: AllocationSummaryBand;
}

export interface AllocationViewOption {
  id: AllocationViewMode;
  label: string;
  desc: string;
}

export interface AllocationDualOption {
  id: AllocationDualVariant;
  code: string;
  label: string;
  desc: string;
}

export const ALLOCATION_STYLE_STORAGE_KEY = "catos_v2_allocation_style_v2";

export const DIMENSION_ALLOWED_VIEWS: Readonly<Record<AllocationDimension, readonly AllocationViewMode[]>> = {
  coin: ["bullet", "dual", "treemap"],
  bot: ["dual", "bullet", "treemap"],
  direction: ["diverging", "dual"],
  matrix: ["matrix"],
};

export const ALLOCATION_VIEW_META: Readonly<Record<AllocationViewMode, AllocationViewOption>> = {
  bullet: {
    id: "bullet",
    label: "風控子彈列",
    desc: "三段安全帶＋硬上限靶線，精準監控水位",
  },
  dual: {
    id: "dual",
    label: "機構雙環",
    desc: "雙層結構對照＋已定案髮絲底軌清單",
  },
  treemap: {
    id: "treemap",
    label: "權重×盈虧圖",
    desc: "面積表名目規模，低飽和底色表即時浮盈",
  },
  diverging: {
    id: "diverging",
    label: "雙向多空軸",
    desc: "零軸左空右多＋對稱 ±上限虛線（PORT 風格）",
  },
  matrix: {
    id: "matrix",
    label: "策略×幣種矩陣",
    desc: "交叉熱力表，一眼抓出多 Bot 同幣疊加超限",
  },
};

export const ALLOCATION_DUAL_OPTIONS: readonly AllocationDualOption[] = [
  {
    id: "nested",
    code: "D1",
    label: "父子對齊雙環",
    desc: "內環母類（多空 / Bot）× 外環嚴格對齊細項",
  },
  {
    id: "target",
    code: "D2",
    label: "目標×實倉雙環",
    desc: "內環核定配比或佔權益（含緩衝）× 外環實際持倉",
  },
  {
    id: "bezel",
    code: "D3",
    label: "光學切面襯環",
    desc: "單色金階鈦銀主環 ＋ 同角度低透明內襯切面",
  },
] as const;

export const DEFAULT_DIMENSION_VIEWS: Readonly<Record<AllocationDimension, AllocationViewMode>> = {
  coin: "bullet",
  bot: "dual",
  direction: "diverging",
  matrix: "matrix",
};

export const DEFAULT_ALLOCATION_STYLE: AllocationStyleConfig = {
  views: { ...DEFAULT_DIMENSION_VIEWS },
  dualVariant: "target",
  listStyle: "hairline",
  idleMode: "tray",
  summaryBand: "footer",
};

const VALID_DUAL = new Set<AllocationDualVariant>(["nested", "target", "bezel"]);
const VALID_LIST = new Set<AllocationListStyle>(["hairline", "clean", "micro"]);
const VALID_IDLE = new Set<AllocationIdleMode>(["tray", "inline"]);
const VALID_BAND = new Set<AllocationSummaryBand>(["top", "none", "footer"]);

export function getViewForDimension(
  cfg: AllocationStyleConfig,
  dim: AllocationDimension
): AllocationViewMode {
  const allowed = DIMENSION_ALLOWED_VIEWS[dim];
  const chosen = cfg.views[dim];
  return allowed.includes(chosen) ? chosen : DEFAULT_DIMENSION_VIEWS[dim];
}

export function sanitizeAllocationStyle(
  raw: Partial<AllocationStyleConfig> | null | undefined
): AllocationStyleConfig {
  if (!raw || typeof raw !== "object") {
    return {
      ...DEFAULT_ALLOCATION_STYLE,
      views: { ...DEFAULT_DIMENSION_VIEWS },
    };
  }
  const rawViews = (raw.views && typeof raw.views === "object" ? raw.views : {}) as Partial<
    Record<AllocationDimension, AllocationViewMode>
  >;
  const views: Record<AllocationDimension, AllocationViewMode> = {
    coin: DIMENSION_ALLOWED_VIEWS.coin.includes(rawViews.coin as AllocationViewMode)
      ? (rawViews.coin as AllocationViewMode)
      : DEFAULT_DIMENSION_VIEWS.coin,
    bot: DIMENSION_ALLOWED_VIEWS.bot.includes(rawViews.bot as AllocationViewMode)
      ? (rawViews.bot as AllocationViewMode)
      : DEFAULT_DIMENSION_VIEWS.bot,
    direction: DIMENSION_ALLOWED_VIEWS.direction.includes(rawViews.direction as AllocationViewMode)
      ? (rawViews.direction as AllocationViewMode)
      : DEFAULT_DIMENSION_VIEWS.direction,
    matrix: "matrix",
  };
  return {
    views,
    dualVariant:
      raw.dualVariant && VALID_DUAL.has(raw.dualVariant)
        ? raw.dualVariant
        : DEFAULT_ALLOCATION_STYLE.dualVariant,
    listStyle:
      raw.listStyle && VALID_LIST.has(raw.listStyle)
        ? raw.listStyle
        : DEFAULT_ALLOCATION_STYLE.listStyle,
    idleMode:
      raw.idleMode && VALID_IDLE.has(raw.idleMode)
        ? raw.idleMode
        : DEFAULT_ALLOCATION_STYLE.idleMode,
    summaryBand:
      raw.summaryBand && VALID_BAND.has(raw.summaryBand)
        ? raw.summaryBand
        : DEFAULT_ALLOCATION_STYLE.summaryBand,
  };
}

export function isDefaultAllocationStyle(cfg: AllocationStyleConfig): boolean {
  return (
    cfg.views.coin === DEFAULT_DIMENSION_VIEWS.coin &&
    cfg.views.bot === DEFAULT_DIMENSION_VIEWS.bot &&
    cfg.views.direction === DEFAULT_DIMENSION_VIEWS.direction &&
    cfg.views.matrix === DEFAULT_DIMENSION_VIEWS.matrix &&
    cfg.dualVariant === DEFAULT_ALLOCATION_STYLE.dualVariant &&
    cfg.listStyle === DEFAULT_ALLOCATION_STYLE.listStyle &&
    cfg.idleMode === DEFAULT_ALLOCATION_STYLE.idleMode &&
    cfg.summaryBand === DEFAULT_ALLOCATION_STYLE.summaryBand
  );
}

export function describeActiveView(
  cfg: AllocationStyleConfig,
  dim: AllocationDimension
): string {
  const view = getViewForDimension(cfg, dim);
  if (view === "dual") {
    if (dim === "direction") return "父子對齊雙環";
    const found = ALLOCATION_DUAL_OPTIONS.find((d) => d.id === cfg.dualVariant);
    return found ? found.label : "機構雙環";
  }
  if (view === "bullet" && dim === "bot") return "額度子彈列";
  return ALLOCATION_VIEW_META[view].label;
}

export function loadAllocationStyle(): AllocationStyleConfig {
  if (typeof window === "undefined") {
    return { ...DEFAULT_ALLOCATION_STYLE, views: { ...DEFAULT_DIMENSION_VIEWS } };
  }
  try {
    const raw = window.localStorage.getItem(ALLOCATION_STYLE_STORAGE_KEY);
    if (!raw) {
      return { ...DEFAULT_ALLOCATION_STYLE, views: { ...DEFAULT_DIMENSION_VIEWS } };
    }
    return sanitizeAllocationStyle(JSON.parse(raw) as Partial<AllocationStyleConfig>);
  } catch {
    return { ...DEFAULT_ALLOCATION_STYLE, views: { ...DEFAULT_DIMENSION_VIEWS } };
  }
}

export function saveAllocationStyle(cfg: AllocationStyleConfig): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      ALLOCATION_STYLE_STORAGE_KEY,
      JSON.stringify(sanitizeAllocationStyle(cfg))
    );
  } catch {
    // 瀏覽器隱私模式或配額滿時靜默略過
  }
}
