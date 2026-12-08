/**
 * 側邊欄寬度動畫／拖曳期間的 ResizeObserver 節流協調器。
 *
 * 當側邊欄正在收合／展開（150-180ms）或被使用者拖曳調整寬度時，
 * 卡片的 ResizeObserver 延後到動畫結束瞬間才觸發一次 React setState，
 * 徹底消滅動畫期間每幀多張卡片同時全樹重繪造成的掉幀！
 */
import { useEffect, useRef, useState, type RefObject } from "react";

let animatingCount = 0;
let settleTimer: number | null = null;
const settleCallbacks = new Set<() => void>();

export function isSidebarAnimating(): boolean {
  return animatingCount > 0;
}

export function setSidebarDragging(active: boolean): void {
  if (active) {
    animatingCount += 1;
  } else {
    animatingCount = Math.max(0, animatingCount - 1);
    if (animatingCount === 0) flushSettle();
  }
}

export function notifySidebarAnimating(durationMs = 190): void {
  if (typeof window === "undefined") return;
  if (settleTimer !== null) {
    window.clearTimeout(settleTimer);
  } else {
    animatingCount += 1;
  }
  settleTimer = window.setTimeout(() => {
    settleTimer = null;
    animatingCount = Math.max(0, animatingCount - 1);
    if (animatingCount === 0) flushSettle();
  }, durationMs);
}

function flushSettle() {
  for (const fn of settleCallbacks) fn();
}

export function onSidebarSettled(cb: () => void): () => void {
  settleCallbacks.add(cb);
  return () => {
    settleCallbacks.delete(cb);
  };
}

/**
 * 高效能容器尺寸觀測 Hook（取代各卡片原本無節流、每 0.1px 都 setState 的 ResizeObserver）：
 * 1. 使用 requestAnimationFrame 合併同幀內的多次變動。
 * 2. 側邊欄收合／展開動畫期間暫緩中繼幀的 React 重繪，結束瞬間立刻精準更新一次。
 * 3. 僅當整數寬高變動 >= minDeltaPx（預設 2px）時才觸發 setState，杜絕亞像素抖動。
 */
export function useStableSize(
  ref: RefObject<HTMLElement | null>,
  initial: { width: number; height: number },
  minDeltaPx = 2,
): { width: number; height: number } {
  const [size, setSize] = useState(initial);
  const lastRef = useRef(initial);
  const pendingRef = useRef<{ width: number; height: number } | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let rafId: number | null = null;

    const commit = (w: number, h: number) => {
      const rw = Math.round(w);
      const rh = Math.round(h);
      if (rw <= 0 && rh <= 0) return;
      if (
        Math.abs(rw - lastRef.current.width) < minDeltaPx &&
        Math.abs(rh - lastRef.current.height) < minDeltaPx
      ) {
        return;
      }
      lastRef.current = { width: rw, height: rh };
      setSize({ width: rw, height: rh });
    };

    const schedule = (w: number, h: number) => {
      pendingRef.current = { width: w, height: h };
      if (isSidebarAnimating()) return;
      if (rafId !== null) return;
      rafId = requestAnimationFrame(() => {
        rafId = null;
        const p = pendingRef.current;
        pendingRef.current = null;
        if (p) commit(p.width, p.height);
      });
    };

    // 初次量測同步校正，避免初始預設值與實際容器尺寸落差造成首幀閃跳
    if (el.clientWidth > 0 || el.clientHeight > 0) {
      commit(el.clientWidth, el.clientHeight);
    }

    const ro = new ResizeObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (!entry) return;
      schedule(entry.contentRect.width, entry.contentRect.height);
    });
    ro.observe(el);

    const unsubSettle = onSidebarSettled(() => {
      const target = ref.current;
      if (!target) return;
      const rect = target.getBoundingClientRect();
      pendingRef.current = null;
      if (rafId !== null) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        rafId = null;
        commit(rect.width, rect.height);
      });
    });

    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      ro.disconnect();
      unsubSettle();
    };
  }, [ref, minDeltaPx]);

  return size;
}
