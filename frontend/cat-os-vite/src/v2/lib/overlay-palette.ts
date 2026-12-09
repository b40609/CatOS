export interface OverlaySymbolItem {
  /** OKX instId，例如 BTC-USDT-SWAP 或 BTC-USDT */
  instId: string;
  /** 簡短顯示代號，例如 BTC、PEPE */
  base: string;
  /** 曲線專屬色 */
  color: string;
}

export const COMPARE_PALETTE = [
  "#DF9452", // 琥珀金
  "#6EA8E5", // 冰湖藍
  "#4CC3D1", // 青晶
  "#4BC79A", // 薄荷翡翠
  "#C8A96E", // 香檳金
  "#E57C92", // 玫瑰珊瑚
  "#B8C4D4", // 鉑銀
  "#8B9BB4", // 霧鋼藍
] as const;

export function pickColorForOverlay(existing: OverlaySymbolItem[]): string {
  const used = new Set(existing.map((x) => x.color));
  for (const c of COMPARE_PALETTE) {
    if (!used.has(c)) return c;
  }
  return COMPARE_PALETTE[existing.length % COMPARE_PALETTE.length];
}
