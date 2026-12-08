/**
 * V2 效能橋接層（零侵入式）：
 * 1. 訂閱 v2WorkspaceStore 的側欄收合／調寬狀態，自動驅動 sidebar-motion 協調器，
 *    讓所有卡片的 useStableSize 在 180ms 側欄動畫期間暫緩中繼幀重繪、結束瞬間一次對齊。
 * 2. 以 passive 事件委派攔截側欄、行動端底欄與命令面板的 hover / focus，
 *    提前預載目標路由 JS chunk 與關鍵唯讀 API（點下去 0ms 瞬切）。
 */
import { prefetchRoute } from "@/lib/route-prefetch";
import { notifySidebarAnimating } from "@/lib/sidebar-motion";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";

const LABEL_TO_ROUTE: Record<string, string> = {
  // 總覽
  帳戶總覽: "/",
  總覽: "/",
  overview: "/",
  home: "/",
  // 交易執行
  交易績效: "/performance",
  performance: "/performance",
  帳戶風控系統: "/risk",
  "risk control": "/risk",
  // 策略研發
  策略中心: "/strategies",
  策略: "/strategies",
  strategies: "/strategies",
  bots: "/strategies",
  歷史回測: "/backtest",
  backtest: "/backtest",
  參數優化: "/optimization",
  optimization: "/optimization",
  滾動驗證: "/validation",
  validation: "/validation",
  // 行情看盤
  專業圖表: "/pro-chart",
  圖表: "/pro-chart",
  "pro chart": "/pro-chart",
  chart: "/pro-chart",
  行情雷達: "/radar",
  "market radar": "/radar",
  即時市場情報: "/intel-hub",
  情報: "/intel-hub",
  "live intel": "/intel-hub",
  intel: "/intel-hub",
  // 系統設定
  設定中心: "/settings",
  系統設定頁: "/settings",
  settings: "/settings",
};

export function resolveNavLabelToRoute(rawText: string | null | undefined): string | null {
  if (!rawText) return null;
  const trimmed = rawText.replace(/\s+/g, " ").trim();
  if (!trimmed) return null;
  const direct = LABEL_TO_ROUTE[trimmed] ?? LABEL_TO_ROUTE[trimmed.toLowerCase()];
  if (direct) return direct;
  // 命令面板項目可能附帶快捷鍵字樣（如「設定中心 Ctrl+,」），取第一段比對
  const firstLine = trimmed.split(/\s{2,}|\n/)[0]?.trim();
  if (firstLine) {
    return LABEL_TO_ROUTE[firstLine] ?? LABEL_TO_ROUTE[firstLine.toLowerCase()] ?? null;
  }
  return null;
}

export function attachV2PerfBridge(): () => void {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return () => {};
  }

  // 1. 側欄收合 / 調寬 → 自動節流所有卡片 ResizeObserver
  let prevCollapsed = useV2WorkspaceStore.getState().sidebarCollapsed;
  let prevWidth = useV2WorkspaceStore.getState().sidebarWidth;
  const unsubStore = useV2WorkspaceStore.subscribe((state) => {
    if (state.sidebarCollapsed !== prevCollapsed) {
      prevCollapsed = state.sidebarCollapsed;
      notifySidebarAnimating(210);
    } else if (state.sidebarWidth !== prevWidth) {
      prevWidth = state.sidebarWidth;
      notifySidebarAnimating(120);
    }
  });

  // 2. 側欄 / 行動端底欄 / 命令面板 hover 與 focus → 智慧預載 chunk + 唯讀 API
  let lastBtn: HTMLElement | null = null;
  const maybePrefetchFromTarget = (target: EventTarget | null) => {
    if (!(target instanceof Element)) return;
    const btn = target.closest("aside button, nav button, [data-testid='v2-command-palette'] button") as HTMLElement | null;
    if (!btn || btn === lastBtn) return;
    lastBtn = btn;

    const explicit = btn.getAttribute("data-prefetch-route");
    const route = explicit || resolveNavLabelToRoute(btn.textContent);
    if (route) {
      prefetchRoute(route);
    }
  };

  const onPointerOver = (e: Event) => maybePrefetchFromTarget(e.target);
  const onFocusIn = (e: Event) => maybePrefetchFromTarget(e.target);

  document.addEventListener("pointerover", onPointerOver, { capture: true, passive: true });
  document.addEventListener("focusin", onFocusIn, { capture: true, passive: true });

  return () => {
    unsubStore();
    document.removeEventListener("pointerover", onPointerOver, true);
    document.removeEventListener("focusin", onFocusIn, true);
  };
}
