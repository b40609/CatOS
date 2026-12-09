import { cn } from "@/lib/utils";

export type TabCountTone = "default" | "warn" | "alert" | "critical";
export type TabCountState = "idle" | "active" | "zero" | "warn" | "critical";

export interface TabCountProps {
  /** 純數字或複合計數（如 "4/6"） */
  value?: number | string | null;
  /** 所屬分頁是否為當前選中態（選中時仍維持比標籤低一階明度） */
  active?: boolean;
  /** 語意層級：僅告警／異常點亮固定語意色，一般數量一律維持靜音冷灰 */
  tone?: TabCountTone;
  /** 為 true 時，數值 <= 0 隱藏不渲染（通知／告警分頁適用；資料清單分頁預設 false 保留暗灰 0） */
  hideZero?: boolean;
  className?: string;
}

export function resolveTabCountState({
  value,
  active = false,
  tone = "default",
  hideZero = false,
}: Pick<TabCountProps, "value" | "active" | "tone" | "hideZero">): {
  visible: boolean;
  text: string;
  state: TabCountState;
} {
  if (value === null || value === undefined || value === "") {
    return { visible: false, text: "", state: "idle" };
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return { visible: false, text: "", state: "idle" };
    if (hideZero && value <= 0) return { visible: false, text: "", state: "idle" };
  }
  const text = String(value);
  const isZero = value === 0 || text === "0";
  if (hideZero && isZero) {
    return { visible: false, text: "", state: "idle" };
  }
  if (!isZero && tone === "critical") {
    return { visible: true, text, state: "critical" };
  }
  if (!isZero && (tone === "warn" || tone === "alert")) {
    return { visible: true, text, state: "warn" };
  }
  if (isZero) {
    return { visible: true, text, state: "zero" };
  }
  return { visible: true, text, state: active ? "active" : "idle" };
}

/**
 * 全站統一分頁／篩選器計數原語（方案 1 · 靜音降階等寬數字）：
 * - 無括號、無底塊、零盒中盒；嚴格與中文標籤分離成獨立等寬 tabular-nums 元素
 * - 一般數量維持冷灰降階，僅告警／異常於非零時點亮語意色
 */
export function TabCount({
  value,
  active = false,
  tone = "default",
  hideZero = false,
  className,
}: TabCountProps) {
  const { visible, text, state } = resolveTabCountState({ value, active, tone, hideZero });
  if (!visible) return null;
  return (
    <span
      data-testid="v2-tab-count"
      data-count-state={state}
      className={cn("v2-tab-count", className)}
    >
      {text}
    </span>
  );
}
