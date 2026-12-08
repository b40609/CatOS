import { useEffect, useState } from "react";

/**
 * 讓浮層（Popover / Modal / Drawer / Floating）同時擁有平滑進場與退場動畫：
 * - `mounted`: 控制是否留在 DOM 中
 * - `state`: "open" | "closed"，驅動 CSS data-state 過渡
 */
export function usePresence(open: boolean, exitMs = 170): {
  mounted: boolean;
  state: "open" | "closed";
} {
  const [mounted, setMounted] = useState(open);
  const [state, setState] = useState<"open" | "closed">(open ? "open" : "closed");

  useEffect(() => {
    if (open) {
      setMounted(true);
      let raf2 = 0;
      const raf1 = requestAnimationFrame(() => {
        raf2 = requestAnimationFrame(() => setState("open"));
      });
      return () => {
        cancelAnimationFrame(raf1);
        cancelAnimationFrame(raf2);
      };
    }

    setState("closed");
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const delay = reduced ? 0 : exitMs;
    const timer = window.setTimeout(() => setMounted(false), delay);
    return () => window.clearTimeout(timer);
  }, [open, exitMs]);

  return { mounted, state };
}
