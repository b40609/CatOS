/**
 * 量化終端機全域雙鍵直達快捷鍵（G -> O / S / C / R / B / K，900ms 視窗）。
 *
 * 設計原則：
 * 1. 焦點位於任何輸入框（input / textarea / select / contenteditable）或開啟對話框（[role="dialog"]）時自動忽略。
 * 2. 帶 Ctrl / Meta / Alt 組合鍵或輸入法組字（isComposing）時自動忽略並重設序列。
 * 3. 純狀態機可於 Node 單元測試做確定性毫秒級驗證。
 */

export const GO_CHORD_WINDOW_MS = 900;

export interface GoChordEntry {
  key: string;
  to: string;
  keys: readonly [string, string];
  label: string;
}

export const GO_CHORD_ENTRIES: readonly GoChordEntry[] = [
  { key: "o", to: "/", keys: ["G", "O"], label: "帳戶總覽" },
  { key: "s", to: "/strategies", keys: ["G", "S"], label: "策略中心" },
  { key: "c", to: "/pro-chart", keys: ["G", "C"], label: "專業圖表" },
  { key: "r", to: "/radar", keys: ["G", "R"], label: "行情雷達" },
  { key: "b", to: "/backtest", keys: ["G", "B"], label: "歷史回測" },
  { key: "k", to: "/risk", keys: ["G", "K"], label: "帳戶風控系統" },
] as const;

export const GO_CHORD_BY_SECOND_KEY: Record<string, GoChordEntry> = Object.fromEntries(
  GO_CHORD_ENTRIES.map((entry) => [entry.key, entry]),
);

export const ROUTE_TO_GO_CHORD: Record<string, readonly [string, string]> = Object.fromEntries(
  GO_CHORD_ENTRIES.map((entry) => [entry.to, entry.keys]),
);

const MODIFIER_ONLY_KEYS = new Set(["Shift", "Control", "Alt", "Meta", "CapsLock"]);

export interface ChordKeyEventLike {
  key: string;
  metaKey?: boolean;
  ctrlKey?: boolean;
  altKey?: boolean;
  repeat?: boolean;
  isComposing?: boolean;
  defaultPrevented?: boolean;
  target?: unknown;
}

export function isEditableOrDialogTarget(target: unknown): boolean {
  if (!target || typeof target !== "object") return false;
  const el = target as {
    tagName?: string;
    isContentEditable?: boolean;
    getAttribute?: (name: string) => string | null;
    closest?: (selector: string) => unknown;
  };
  const tag = (el.tagName || "").toUpperCase();
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (el.isContentEditable) return true;
  const ce = typeof el.getAttribute === "function" ? el.getAttribute("contenteditable") : null;
  if (ce === "" || ce === "true") return true;
  if (typeof el.closest === "function") {
    if (el.closest('input, textarea, select, [contenteditable="true"], [role="dialog"]')) {
      return true;
    }
  }
  return false;
}

export interface GoChordTracker {
  /** 處理 keydown；若命中雙鍵直達路由則回傳路由字串（如 "/strategies"），否則回傳 null。 */
  handleKeyDown: (e: ChordKeyEventLike, nowMs?: number, dialogOpen?: boolean) => string | null;
  reset: () => void;
  isArmed: (nowMs?: number) => boolean;
}

export function createGoChordTracker(windowMs = GO_CHORD_WINDOW_MS): GoChordTracker {
  let armedAt: number | null = null;

  return {
    reset() {
      armedAt = null;
    },
    isArmed(nowMs = Date.now()) {
      return armedAt !== null && nowMs - armedAt <= windowMs;
    },
    handleKeyDown(e, nowMs = Date.now(), dialogOpen = false) {
      if (e.defaultPrevented || e.isComposing || dialogOpen) {
        armedAt = null;
        return null;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) {
        armedAt = null;
        return null;
      }
      if (isEditableOrDialogTarget(e.target)) {
        armedAt = null;
        return null;
      }
      if (MODIFIER_ONLY_KEYS.has(e.key)) {
        return null;
      }
      if (e.repeat) {
        return null;
      }

      const lower = (e.key || "").toLowerCase();
      const withinWindow = armedAt !== null && nowMs - armedAt <= windowMs;

      if (withinWindow) {
        const hit = GO_CHORD_BY_SECOND_KEY[lower];
        if (hit) {
          armedAt = null;
          return hit.to;
        }
        if (lower === "g") {
          armedAt = nowMs;
          return null;
        }
        armedAt = null;
        return null;
      }

      if (lower === "g") {
        armedAt = nowMs;
      } else {
        armedAt = null;
      }
      return null;
    },
  };
}
