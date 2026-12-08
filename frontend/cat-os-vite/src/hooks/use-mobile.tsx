import { useSyncExternalStore } from "react";

const MOBILE_BREAKPOINT = 768;

let currentMobile =
  typeof window !== "undefined" ? window.innerWidth < MOBILE_BREAKPOINT : false;
const listeners = new Set<() => void>();
let bound = false;

function ensureListener() {
  if (bound || typeof window === "undefined") return;
  bound = true;
  const mql = window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT - 1}px)`);
  const update = () => {
    const next = window.innerWidth < MOBILE_BREAKPOINT;
    if (next !== currentMobile) {
      currentMobile = next;
      for (const fn of listeners) fn();
    }
  };
  currentMobile = window.innerWidth < MOBILE_BREAKPOINT;
  mql.addEventListener("change", update);
}

function subscribe(cb: () => void) {
  ensureListener();
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

function getSnapshot() {
  ensureListener();
  return currentMobile;
}

/**
 * 全站單例行動端斷點偵測：
 * 1. 首幀同步給出真實視口判斷（徹底消滅手機先閃桌機側邊欄再重排的 CLS）。
 * 2. 全站共用單一 matchMedia 監聽器，不再每個元件重複綁定。
 */
export function useIsMobile(): boolean {
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}
