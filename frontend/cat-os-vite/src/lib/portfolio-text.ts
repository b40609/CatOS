// 四大策略組合：伺服器結果轉成畫面文字的純函式。
import type { PortfolioFlattenResult } from "@/adapters/core-portfolio-adapter";

const PRESET_NAMES: Record<string, string> = {
  demo_first_1x: "預設 1.0x",
  demo_step_1_5x: "第二級 1.5x",
  steady: "穩健複利 2.0x",
  recommended: "高倍率 3.0x",
  aggressive: "極限進取 4.0x",
};

export function portfolioPresetName(presetId: string | null | undefined): string {
  return PRESET_NAMES[presetId ?? ""] ?? "自訂配置";
}

const lots = (rows: Record<string, string>) =>
  Object.entries(rows)
    .map(([inst, qty]) => `${inst} ${qty}`)
    .join("、");

/** 全平的 HTTP 請求成功不等於平倉成功：要看伺服器回的 flatten.ok。 */
export function describeFlattenResult(flatten: PortfolioFlattenResult | null | undefined): {
  ok: boolean;
  message: string;
} {
  if (flatten?.ok === true) {
    return { ok: true, message: "已平倉本組合引擎歸屬持倉（外部陌生倉位維持不動）" };
  }
  const parts = ["全平未完成，部位還在"];
  const remaining = lots(flatten?.remaining_positions ?? {});
  const held = lots(flatten?.hedge_spot_held ?? {});
  const unresolved = flatten?.unresolved_orders ?? [];
  if (remaining) parts.push(`剩下 ${remaining}`);
  if (held) parts.push(`現貨 ${held} 先保留，用來對沖還沒平掉的永續空單`);
  if (unresolved.length > 0) parts.push(`${unresolved.length} 張委託狀態未確認`);
  if (!remaining && !held && unresolved.length === 0 && flatten?.halt_reason) parts.push(flatten.halt_reason);
  return { ok: false, message: `${parts.join("；")}。請到 OKX 模擬盤核對後再按一次全平。` };
}
