// 四大策略組合：伺服器結果轉成畫面文字的純函式。
import type { PortfolioFlattenResult } from "@/adapters/core-portfolio-adapter";

const PRESET_NAMES: Record<string, string> = {
  demo_first_1x: "預設 1.0x",
  demo_step_1_5x: "第二級 1.5x",
  steady: "進階 2.0x",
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
  const unverified = lots(flatten?.unverified_positions ?? {});
  const cancels = flatten?.unconfirmed_cancels ?? [];
  const skipped = lots(flatten?.skipped_foreign_positions ?? {});
  const skippedOrders = flatten?.skipped_foreign_orders ?? [];
  const outside = [
    skipped && `未處理部位 ${skipped}`,
    skippedOrders.length && `未處理委託 ${skippedOrders.length} 筆`,
  ].filter(Boolean).join("，");
  if (flatten?.ok === true && !flatten.halt_reason && !unverified && !cancels.length && !lots(flatten.remaining_positions ?? {})
      && !flatten.unresolved_orders?.length && !lots(flatten.hedge_spot_held ?? {})) {
    if (flatten.account_verified !== true && !outside) {
      return { ok: false, message: "帳戶尚未刷新，平倉待確認。請核對 OKX 模擬盤，勿重複送單。" };
    }
    return outside
      ? { ok: false, message: `本組合處理結束，${outside}。請到 OKX 模擬盤核對，未確認帳戶空倉。` }
      : { ok: true, message: "本組合歸屬部位已平，請核對最新帳戶快照。" };
  }
  const parts = ["全平未完成，請核對帳本與交易所"];
  if (flatten?.account_verified === false) parts.push("帳戶刷新失敗，平倉待確認");
  if (outside) parts.push(outside);
  if (unverified) parts.push(`交易所仍回報 ${unverified}`);
  if (cancels.length) parts.push(`${cancels.length} 張撤單待確認`);
  const remaining = lots(flatten?.remaining_positions ?? {});
  const held = lots(flatten?.hedge_spot_held ?? {});
  const unresolved = flatten?.unresolved_orders ?? [];
  if (remaining) parts.push(`剩下 ${remaining}`);
  if (held) parts.push(`現貨 ${held} 先保留，用來對沖還沒平掉的永續空單`);
  if (unresolved.length > 0) parts.push(`${unresolved.length} 張委託狀態未確認`);
  if (!remaining && !held && unresolved.length === 0 && flatten?.halt_reason) parts.push(flatten.halt_reason);
  return { ok: false, message: `${parts.join("，")}。請先到 OKX 模擬盤核對，勿重複送單。` };
}
