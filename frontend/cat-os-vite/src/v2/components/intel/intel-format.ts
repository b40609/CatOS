/**
 * Shared formatting helpers and semantic mappings for CatOS intel-v2 panels.
 */

export function fmtIntelPrice(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  if (v >= 1000) return v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  if (v >= 100) return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (v >= 1) return v.toFixed(4);
  return v.toFixed(5);
}

export function fmtIntelPct(v: number | null | undefined, digits = 2, signed = true): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const rounded = Object.is(Number(v.toFixed(digits)), -0) ? 0 : Number(v.toFixed(digits));
  const txt = rounded.toFixed(digits);
  return `${signed && rounded > 0 ? "+" : ""}${txt}%`;
}

export function fmtIntelUsd(v: number | null | undefined, signed = false): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const abs = Math.abs(v);
  const sign = v < 0 ? "-" : signed && v > 0 ? "+" : "";
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
  return `${sign}$${abs.toFixed(0)}`;
}

export function fmtAgeSec(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec) || sec < 0) return "—";
  if (sec < 60) return `${Math.round(sec)} 秒前`;
  const m = Math.floor(sec / 60);
  if (m < 60) return `${m} 分鐘前`;
  const h = Math.floor(m / 60);
  return `${h} 小時 ${m % 60} 分前`;
}

export function fmtShortTime(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "—";
  return new Date(ms).toLocaleString("zh-TW", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export const REGIME_COLORS: Record<string, { fg: string; bg: string }> = {
  順勢漲: { fg: "var(--v2-up)", bg: "var(--v2-up-soft)" },
  漲勢衰竭: { fg: "#e0a84b", bg: "rgba(224, 168, 75, 0.14)" },
  分化: { fg: "#8ba6d9", bg: "rgba(139, 166, 217, 0.14)" },
  跌勢衰竭: { fg: "#4cc3d1", bg: "rgba(76, 195, 209, 0.14)" },
  順勢跌: { fg: "var(--v2-down)", bg: "var(--v2-down-soft)" },
};

export const CLOSE_REASON_ZH: Record<string, string> = {
  adaptive_trailing: "自適應移動停損",
  reverse_stop: "逆向停損 (-20%)",
  max_age: "逾時自動結案",
  regime_flip: "市況反轉出場",
};

export const EXCHANGE_LABEL_ZH: Record<string, string> = {
  binance_perp: "Binance 永續",
  binance_spot: "Binance 現貨",
  okx_spot: "OKX 現貨",
  bybit_spot: "Bybit 現貨",
  coinbase_spot: "Coinbase 現貨",
  kraken_spot: "Kraken 現貨",
};

export const GRADE_STYLE: Record<string, { fg: string; bg: string }> = {
  S: { fg: "var(--v2-accent)", bg: "rgba(200, 169, 110, 0.18)" },
  A: { fg: "var(--v2-up)", bg: "var(--v2-up-soft)" },
  B: { fg: "var(--v2-fg)", bg: "rgba(255, 255, 255, 0.08)" },
  C: { fg: "#e0a84b", bg: "rgba(224, 168, 75, 0.14)" },
  D: { fg: "var(--v2-down)", bg: "var(--v2-down-soft)" },
};

export function trendCellTone(v: number | undefined): { fg: string; bg: string } {
  if (v === undefined || !Number.isFinite(v)) {
    return { fg: "var(--v2-muted)", bg: "rgba(255, 255, 255, 0.04)" };
  }
  if (v >= 50) return { fg: "var(--v2-up)", bg: "color-mix(in srgb, var(--v2-up) 18%, transparent)" };
  if (v > 0) return { fg: "color-mix(in srgb, var(--v2-up) 78%, var(--v2-fg))", bg: "color-mix(in srgb, var(--v2-up) 9%, transparent)" };
  if (v <= -50) return { fg: "var(--v2-down)", bg: "color-mix(in srgb, var(--v2-down) 18%, transparent)" };
  if (v < 0) return { fg: "color-mix(in srgb, var(--v2-down) 78%, var(--v2-fg))", bg: "color-mix(in srgb, var(--v2-down) 9%, transparent)" };
  return { fg: "var(--v2-muted)", bg: "rgba(255, 255, 255, 0.05)" };
}
