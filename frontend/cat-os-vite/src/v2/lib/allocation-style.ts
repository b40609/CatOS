/**
 * CatOS v2 「曝險與配置」甜甜圈樣式系統
 *
 * 支援 5 款開箱預設（3 款主方案＋2 款精選混搭）與 4 軸正交自由混搭（共 54 種組合），
 * 寫入瀏覽器 localStorage 持久化，跨重整保留使用者偏好的視覺形態。
 */

export type AllocationRingStyle = "chrono" | "dual" | "clean";
export type AllocationListStyle = "clean" | "micro" | "hairline";
export type AllocationIdleMode = "inline" | "tray";
export type AllocationSummaryBand = "none" | "top" | "footer";

export type AllocationPresetId =
  | "chronograph"
  | "dual-ring"
  | "split-kpi"
  | "chrono-split"
  | "dual-clean";

export interface AllocationStyleConfig {
  ringStyle: AllocationRingStyle;
  listStyle: AllocationListStyle;
  idleMode: AllocationIdleMode;
  summaryBand: AllocationSummaryBand;
}

export interface AllocationStylePreset {
  id: AllocationPresetId;
  name: string;
  nameEn: string;
  badge: string;
  desc: string;
  config: AllocationStyleConfig;
}

export const ALLOCATION_STYLE_STORAGE_KEY = "catos_v2_allocation_style_v1";

export const ALLOCATION_STYLE_PRESETS: readonly AllocationStylePreset[] = [
  {
    id: "chronograph",
    name: "瑞士精密錶盤",
    nameEn: "Chronograph Ring",
    badge: "方案 1",
    desc: "60 格微刻度細環＋純淨對齊列表，零冗餘條",
    config: {
      ringStyle: "chrono",
      listStyle: "clean",
      idleMode: "inline",
      summaryBand: "none",
    },
  },
  {
    id: "dual-ring",
    name: "雙環同心儀錶",
    nameEn: "Dual-Ring Exposure",
    badge: "方案 2",
    desc: "外實倉＋內金環水位＋迷你微條＋底部風險足列",
    config: {
      ringStyle: "dual",
      listStyle: "micro",
      idleMode: "inline",
      summaryBand: "footer",
    },
  },
  {
    id: "split-kpi",
    name: "頂部 KPI · 動靜分層",
    nameEn: "KPI + Active/Idle Split",
    badge: "方案 3",
    desc: "頂部 4 項核心指標＋2px 髮絲軌＋無倉收至待機列",
    config: {
      ringStyle: "clean",
      listStyle: "hairline",
      idleMode: "tray",
      summaryBand: "top",
    },
  },
  {
    id: "chrono-split",
    name: "混搭 A · 錶盤 × 動靜分層",
    nameEn: "Hybrid A · Chrono + Split",
    badge: "混搭",
    desc: "60 格錶盤細環＋無倉收底待機列＋底部風險足列",
    config: {
      ringStyle: "chrono",
      listStyle: "clean",
      idleMode: "tray",
      summaryBand: "footer",
    },
  },
  {
    id: "dual-clean",
    name: "混搭 B · 雙環 × 純淨列表",
    nameEn: "Hybrid B · Dual + Clean",
    badge: "混搭",
    desc: "同心雙環＋純淨無條列表＋頂部精簡 KPI 帶",
    config: {
      ringStyle: "dual",
      listStyle: "clean",
      idleMode: "inline",
      summaryBand: "top",
    },
  },
] as const;

export const DEFAULT_ALLOCATION_STYLE: AllocationStyleConfig = {
  ...ALLOCATION_STYLE_PRESETS[0].config,
};

const VALID_RING = new Set<AllocationRingStyle>(["chrono", "dual", "clean"]);
const VALID_LIST = new Set<AllocationListStyle>(["clean", "micro", "hairline"]);
const VALID_IDLE = new Set<AllocationIdleMode>(["inline", "tray"]);
const VALID_BAND = new Set<AllocationSummaryBand>(["none", "top", "footer"]);

export function sanitizeAllocationStyle(
  raw: Partial<AllocationStyleConfig> | null | undefined
): AllocationStyleConfig {
  if (!raw || typeof raw !== "object") return { ...DEFAULT_ALLOCATION_STYLE };
  return {
    ringStyle:
      raw.ringStyle && VALID_RING.has(raw.ringStyle)
        ? raw.ringStyle
        : DEFAULT_ALLOCATION_STYLE.ringStyle,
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

export function matchAllocationPreset(cfg: AllocationStyleConfig): AllocationPresetId | null {
  for (const preset of ALLOCATION_STYLE_PRESETS) {
    const p = preset.config;
    if (
      p.ringStyle === cfg.ringStyle &&
      p.listStyle === cfg.listStyle &&
      p.idleMode === cfg.idleMode &&
      p.summaryBand === cfg.summaryBand
    ) {
      return preset.id;
    }
  }
  return null;
}

export function getAllocationPresetConfig(id: AllocationPresetId): AllocationStyleConfig {
  const found = ALLOCATION_STYLE_PRESETS.find((p) => p.id === id);
  return { ...(found ? found.config : DEFAULT_ALLOCATION_STYLE) };
}

export function loadAllocationStyle(): AllocationStyleConfig {
  if (typeof window === "undefined") return { ...DEFAULT_ALLOCATION_STYLE };
  try {
    const raw = window.localStorage.getItem(ALLOCATION_STYLE_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_ALLOCATION_STYLE };
    return sanitizeAllocationStyle(JSON.parse(raw) as Partial<AllocationStyleConfig>);
  } catch {
    return { ...DEFAULT_ALLOCATION_STYLE };
  }
}

export function saveAllocationStyle(cfg: AllocationStyleConfig): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(ALLOCATION_STYLE_STORAGE_KEY, JSON.stringify(sanitizeAllocationStyle(cfg)));
  } catch {
    // 瀏覽器隱私模式或配額滿時靜默略過
  }
}

export function describeAllocationStyle(cfg: AllocationStyleConfig): string {
  const matched = matchAllocationPreset(cfg);
  if (matched) {
    return ALLOCATION_STYLE_PRESETS.find((p) => p.id === matched)?.name ?? "瑞士精密錶盤";
  }
  return "自訂混搭";
}
