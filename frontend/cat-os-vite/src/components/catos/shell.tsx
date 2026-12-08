import { Link } from "@tanstack/react-router";
import { AccountMenu } from "@/components/catos/account-menu";
import {
  Bot,
  CalendarDays,
  CandlestickChart,
  Cat,
  ChevronDown,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  Cpu,
  FlaskConical,
  LayoutDashboard,
  MoreHorizontal,
  Radar,
  Search,
  Settings2,
  ShieldCheck,
  TrendingUp,
  X,
  type LucideIcon,
} from "lucide-react";
import {
  createContext,
  lazy,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AppShellBypassProvider, useAppShellBypass } from "@/lib/app-shell-bypass";
export { AppShellBypassProvider };
import { useI18n } from "@/lib/i18n";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { ControlCenterPopover } from "@/components/catos/control-center-popover";
import { Repeat2, Layers, Telescope, History, Compass } from "lucide-react";
import { NotificationsPopover } from "@/components/catos/notifications-popover";
import { SimulationStatusStrip } from "@/components/catos/simulation-status-strip";
import { useRouter } from "@/lib/router";
import { createGoChordTracker } from "@/lib/keyboard-shortcuts";
import { notifySidebarAnimating, setSidebarDragging } from "@/lib/sidebar-motion";
import { cn } from "@/lib/utils";
import { useIsMobile } from "@/hooks/use-mobile";

const loadCommandPalette = () =>
  import("@/components/catos/command-palette").then((m) => ({ default: m.CommandPalette }));
const LazyCommandPalette = lazy(loadCommandPalette);

interface ShellLayoutContextValue {
  persistent: boolean;
  setDashboardTools: (tools: ReactNode) => void;
}

const ShellLayoutContext = createContext<ShellLayoutContextValue>({
  persistent: false,
  setDashboardTools: () => {},
});
import {
  useSidebarStore,
  MIN_SIDEBAR_WIDTH,
  MAX_SIDEBAR_WIDTH,
  FOLDED_SIDEBAR_WIDTH,
  COLLAPSE_THRESHOLD,
  EXPAND_THRESHOLD,
} from "@/state/sidebarStore";

interface NavigationItem {
  to: string;
  name: string;
  sub: string;
  short: string;
}

interface NavigationGroup {
  key: string;
  titleZh: string;
  titleEn: string;
  shortZh: string;
  shortEn: string;
  icon: LucideIcon;
  items: NavigationItem[];
}

const HOME_ITEM: NavigationItem = {
  to: "/",
  name: "帳戶總覽",
  sub: "Overview",
  short: "總覽",
};

const ITEM_ICONS: Record<string, LucideIcon> = {
  "/performance": CalendarDays,
  "/risk": ShieldCheck,
  "/strategies": Layers,
  "/backtest": History,
  "/optimization": Settings2,
  "/validation": Repeat2,
  "/pro-chart": CandlestickChart,
  "/radar": Radar,
  "/intel-hub": Telescope,
};
function NavLabel({zh,en}: {zh:string; en:string}) {
  return <span className="flex min-w-0 flex-col leading-tight"><span className="truncate">{zh}</span><span className="truncate font-mono text-t1 text-muted-foreground">{en}</span></span>;
}

const NAV_GROUPS: NavigationGroup[] = [
  {
    key: "execution",
    titleZh: "交易執行",
    titleEn: "Execution",
    shortZh: "執行",
    shortEn: "Exec",
    icon: Cpu,
    items: [
      { to: "/performance", name: "交易績效", sub: "Performance", short: "績效" },
      { to: "/risk", name: "帳戶風控系統", sub: "Risk Control", short: "風控" },
    ],
  },
  {
    key: "research",
    titleZh: "策略研發",
    titleEn: "Strategy R&D",
    shortZh: "研發",
    shortEn: "R&D",
    icon: TrendingUp,
    items: [
      { to: "/strategies", name: "策略中心", sub: "Strategies", short: "策略" },
      { to: "/backtest", name: "歷史回測", sub: "Backtest", short: "回測" },
      { to: "/optimization", name: "參數優化", sub: "Optimization", short: "優化" },
      { to: "/validation", name: "滾動驗證", sub: "Validation", short: "驗證" },
    ],
  },
  {
    key: "market",
    titleZh: "行情看盤",
    titleEn: "Market Watch",
    shortZh: "看盤",
    shortEn: "Market",
    icon: Radar,
    items: [
      { to: "/pro-chart", name: "專業圖表", sub: "Pro Chart", short: "圖表" },
      { to: "/radar", name: "行情雷達", sub: "Market Radar", short: "雷達" },
      { to: "/intel-hub", name: "即時市場情報", sub: "Live Intel", short: "情報" },
    ],
  },
];

const FOOTER_LINKS: {
  to: string;
  nameZh: string;
  nameEn: string;
  shortZh: string;
  shortEn: string;
  icon: LucideIcon;
}[] = [
  { to: "/settings", nameZh: "系統設定", nameEn: "Settings", shortZh: "設定", shortEn: "Set", icon: Settings2 },
];

function isNavItemActive(itemTo: string, pathname: string): boolean {
  if (pathname === itemTo) return true;
  if (itemTo === "/performance" && pathname === "/review") return true;
  if (itemTo === "/risk" && (pathname === "/live" || pathname === "/logs")) return true;
  if (itemTo === "/strategies" && (pathname === "/demo-bot" || pathname === "/bots" || pathname.startsWith("/strategy/"))) return true;
  if (itemTo === "/radar" && pathname === "/markets") return true;
  if (itemTo === "/intel-hub" && (pathname === "/macro" || pathname === "/derivatives" || pathname === "/us-stocks")) return true;
  return false;
}

const ALL_ITEMS: NavigationItem[] = [
  HOME_ITEM,
  ...NAV_GROUPS.flatMap((g) => g.items),
  ...FOOTER_LINKS.map((f) => ({ to: f.to, name: f.nameZh, sub: f.nameEn, short: f.shortZh })),
];

const EXTRA_TITLES: NavigationItem[] = [
  { to: "/account", name: "OKX 模擬盤帳戶", sub: "Demo Account", short: "帳戶" },
  { to: "/demo-bot", name: "策略中心 · OKX 模擬盤", sub: "OKX Demo", short: "模擬盤" },
  { to: "/bots", name: "策略中心 · 本機模擬盤", sub: "Local Sim", short: "本機" },
  { to: "/live", name: "帳戶風控系統 · 實盤檢核", sub: "Live Gate", short: "實盤" },
  { to: "/logs", name: "帳戶風控系統 · 事件日誌", sub: "Event Logs", short: "日誌" },
  { to: "/review", name: "交易績效", sub: "Performance", short: "績效" },
  { to: "/strategy/", name: "策略中心 · 策略詳情", sub: "Strategy Detail", short: "策略" },
  { to: "/markets", name: "行情雷達", sub: "Market Radar", short: "雷達" },
  { to: "/derivatives", name: "即時市場情報 · 期權衍生品", sub: "Derivatives", short: "期權" },
  { to: "/us-stocks", name: "即時市場情報 · 美股板塊輪動", sub: "US Stocks", short: "美股" },
  { to: "/macro", name: "即時市場情報 · 總經流動性", sub: "Macro", short: "總經" },
];

const MOBILE_PRIMARY_TABS: {
  to: string;
  labelZh: string;
  labelEn: string;
  icon: LucideIcon;
}[] = [
  { to: "/pro-chart", labelZh: "圖表", labelEn: "Chart", icon: CandlestickChart },
  { to: "/radar", labelZh: "雷達", labelEn: "Radar", icon: Radar },
  { to: "/", labelZh: "總覽", labelEn: "Home", icon: LayoutDashboard },
  { to: "/strategies", labelZh: "策略", labelEn: "Strategy", icon: Layers },
];

/** 頂部極細路由載入進度條：僅在 lazy chunk 載入超過 80ms 時顯現，完全不遮擋畫面。 */
function RoutePendingBar({ pending }: { pending: boolean }) {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!pending) {
      setVisible(false);
      return;
    }
    const t = window.setTimeout(() => setVisible(true), 80);
    return () => window.clearTimeout(t);
  }, [pending]);
  if (!visible) return null;
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-x-0 top-0 z-50 h-[2px] overflow-hidden bg-transparent"
    >
      <div className="catos-route-bar h-full w-1/2 bg-gradient-to-r from-transparent via-primary to-transparent" />
    </div>
  );
}

/** 全站持久化外殼（掛載於 App.tsx 頂層）：切換路由時側邊欄與頂欄 0ms 零卸載、零重建。 */
export function PersistentShell({ children }: { children: ReactNode }) {
  const [slotTools, setSlotTools] = useState<ReactNode>(undefined);
  const ctxValue = useMemo<ShellLayoutContextValue>(
    () => ({ persistent: true, setDashboardTools: setSlotTools }),
    [],
  );
  return (
    <ShellLayoutContext.Provider value={ctxValue}>
      <ShellFrame dashboardTools={slotTools}>{children}</ShellFrame>
    </ShellLayoutContext.Provider>
  );
}

export function AppShell({ children, dashboardTools }: { children: ReactNode; dashboardTools?: ReactNode }) {
  const bypass = useAppShellBypass();
  const { persistent, setDashboardTools } = useContext(ShellLayoutContext);

  useLayoutEffect(() => {
    if (bypass || !persistent) return;
    setDashboardTools(dashboardTools);
    return () => setDashboardTools(undefined);
  }, [bypass, persistent, dashboardTools, setDashboardTools]);

  if (bypass || persistent) {
    return <>{children}</>;
  }
  return <ShellFrame dashboardTools={dashboardTools}>{children}</ShellFrame>;
}

function ShellFrame({ children, dashboardTools }: { children: ReactNode; dashboardTools?: ReactNode }) {
  const collapsed = useSidebarStore((s) => s.collapsed);
  const sidebarWidth = useSidebarStore((s) => s.sidebarWidth);
  const openGroups = useSidebarStore((s) => s.openGroups);
  const setCollapsed = useSidebarStore((s) => s.setCollapsed);
  const setSidebarWidth = useSidebarStore((s) => s.setSidebarWidth);
  const resetSidebarWidth = useSidebarStore((s) => s.resetSidebarWidth);
  const toggleCollapsedRaw = useSidebarStore((s) => s.toggleCollapsed);
  const toggleGroup = useSidebarStore((s) => s.toggleGroup);
  const ensureGroupOpen = useSidebarStore((s) => s.ensureGroupOpen);

  const toggleCollapsed = useCallback(() => {
    notifySidebarAnimating(175);
    toggleCollapsedRaw();
  }, [toggleCollapsedRaw]);

  const { path: pathname, isPending: isRoutePending, navigate } = useRouter();
  const [cmdOpen, setCmdOpen] = useState(false);
  const cmdOpenRef = useRef(cmdOpen);
  cmdOpenRef.current = cmdOpen;
  const asideRef = useRef<HTMLElement>(null);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const prevEffectiveWidthRef = useRef<number | null>(null);
  // 不在側欄的頁面（帳戶、策略詳情、相容子頁）也要顯示正確的頂列頁名，不能退回「帳戶總覽」
  const current =
    ALL_ITEMS.find((n) => n.to === pathname) ??
    EXTRA_TITLES.find((n) => (n.to.endsWith("/") ? pathname.startsWith(n.to) : n.to === pathname));
  const visibleGroups = NAV_GROUPS;
  const activeGroup = visibleGroups.find((g) => g.items.some((item) => isNavItemActive(item.to, pathname)));
  const { language } = useI18n();
  const isZh = language === "zh-TW";
  const isMobile = useIsMobile();
  const { enabled: showcaseEnabled, setEnabled: setShowcaseEnabled } = useShowcaseMode();

  // 直接進入某子頁時，自動確保所屬父群組展開（同時保留其他已展開的群組）
  useEffect(() => {
    if (activeGroup) {
      ensureGroupOpen(activeGroup.key);
    }
  }, [activeGroup, ensureGroupOpen]);

  // 窄欄 Hover/Focus 浮出子選單（對標 Sentrix 72px 窄欄 Flyout，不擠壓主畫面寬度）
  const [flyout, setFlyout] = useState<{ group: NavigationGroup; top: number } | null>(null);
  const flyoutCloseTimer = useRef<number | null>(null);

  const cancelFlyoutClose = () => {
    if (flyoutCloseTimer.current !== null) {
      window.clearTimeout(flyoutCloseTimer.current);
      flyoutCloseTimer.current = null;
    }
  };

  const openFlyout = (group: NavigationGroup, anchorEl: HTMLElement) => {
    cancelFlyoutClose();
    const rect = anchorEl.getBoundingClientRect();
    const maxTop = Math.max(16, window.innerHeight - (group.items.length * 38 + 64));
    setFlyout({ group, top: Math.min(rect.top, maxTop) });
  };

  const scheduleFlyoutClose = () => {
    cancelFlyoutClose();
    flyoutCloseTimer.current = window.setTimeout(() => {
      setFlyout(null);
    }, 160);
  };

  // 行動端「更多」完整分類抽屜
  const [mobileMoreOpen, setMobileMoreOpen] = useState(false);

  useEffect(() => {
    setFlyout(null);
    setMobileMoreOpen(false);
  }, [pathname]);

  useEffect(() => {
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setFlyout(null);
        setMobileMoreOpen(false);
      }
    };
    window.addEventListener("keydown", onEsc);
    return () => window.removeEventListener("keydown", onEsc);
  }, []);

  const effectiveWidth = isMobile ? 0 : collapsed ? FOLDED_SIDEBAR_WIDTH : sidebarWidth;
  const [isResizing, setIsResizing] = useState(false);

  const collapsedRef = useRef(collapsed);
  collapsedRef.current = collapsed;
  const sidebarWidthRef = useRef(sidebarWidth);
  sidebarWidthRef.current = sidebarWidth;

  const handleResizerPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsResizing(true);
    setSidebarDragging(true);
    const startX = e.clientX;
    const startW = collapsedRef.current ? FOLDED_SIDEBAR_WIDTH : sidebarWidthRef.current;
    let latestW = startW;
    let rafId: number | null = null;

    const applyLiveCssWidth = (w: number) => {
      const px = `${Math.round(w)}px`;
      // 直接更新非繼承屬性 width / paddingLeft，杜絕在根容器改 CSS 變數觸發全頁 1,000+ 節點 Style Recalculation
      if (asideRef.current) asideRef.current.style.width = px;
      if (workspaceRef.current) workspaceRef.current.style.paddingLeft = px;
    };

    const onPointerMove = (moveEvent: PointerEvent) => {
      const deltaX = moveEvent.clientX - startX;
      const rawTarget = startW + deltaX;
      if (rafId !== null) return;
      rafId = requestAnimationFrame(() => {
        rafId = null;
        if (collapsedRef.current) {
          if (rawTarget > EXPAND_THRESHOLD) {
            const clamped = Math.min(MAX_SIDEBAR_WIDTH, Math.max(MIN_SIDEBAR_WIDTH, Math.round(rawTarget)));
            collapsedRef.current = false;
            latestW = clamped;
            setCollapsed(false);
            applyLiveCssWidth(clamped);
          }
          return;
        }

        if (rawTarget < COLLAPSE_THRESHOLD) {
          collapsedRef.current = true;
          latestW = FOLDED_SIDEBAR_WIDTH;
          setCollapsed(true);
          applyLiveCssWidth(FOLDED_SIDEBAR_WIDTH);
          return;
        }

        const clamped = Math.min(MAX_SIDEBAR_WIDTH, Math.max(MIN_SIDEBAR_WIDTH, Math.round(rawTarget)));
        latestW = clamped;
        applyLiveCssWidth(clamped);
      });
    };

    const onPointerUp = () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      setIsResizing(false);
      if (!collapsedRef.current) {
        setSidebarWidth(latestW, true);
      }
      setSidebarDragging(false);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerUp);
    };

    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerUp);
  };

  const handleResizerDblClick = () => {
    collapsedRef.current = false;
    notifySidebarAnimating(175);
    resetSidebarWidth();
  };

  useEffect(() => {
    if (isResizing) {
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
    } else {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
    }
    return () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
    };
  }, [isResizing]);

  useEffect(() => {
    const chordTracker = createGoChordTracker();
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
        chordTracker.reset();
        const target = e.target as HTMLElement | null;
        if (
          target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.isContentEditable)
        ) {
          return;
        }
        e.preventDefault();
        toggleCollapsed();
        return;
      }
      if (e.key === "Escape") {
        chordTracker.reset();
        setCmdOpen(false);
        return;
      }
      if ((e.key === "k" || e.key === "K") && (e.metaKey || e.ctrlKey)) {
        chordTracker.reset();
        e.preventDefault();
        void loadCommandPalette();
        setCmdOpen((prev) => !prev);
        return;
      }
      if (e.key === "/" && !e.metaKey && !e.ctrlKey && !e.altKey) {
        chordTracker.reset();
        const target = e.target as HTMLElement | null;
        if (
          target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.tagName === "SELECT" ||
            target.isContentEditable)
        ) {
          return;
        }
        e.preventDefault();
        void loadCommandPalette();
        setCmdOpen(true);
        return;
      }
      const chordRoute = chordTracker.handleKeyDown(e, Date.now(), cmdOpenRef.current);
      if (chordRoute) {
        e.preventDefault();
        navigate(chordRoute);
      }
    };
    const openFromEvent = () => {
      chordTracker.reset();
      void loadCommandPalette();
      setCmdOpen(true);
    };
    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("catos-open-command-palette", openFromEvent);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("catos-open-command-palette", openFromEvent);
    };
  }, [toggleCollapsed, navigate]);

  // 手機固定視口殼下文件不該有捲動量。iOS 會為了露出輸入框把整個視窗往上推，
  // 鍵盤收起後 iOS 26 常留下殘餘位移（visualViewport.offsetTop > 0），整個殼跟著上移。
  // 不在編輯狀態時把視窗歸零；正在輸入時不干預，讓 iOS 正常把輸入框捲進可視區。
  useEffect(() => {
    if (!isMobile) return;
    let timer: number | undefined;
    const isEditing = () => {
      const el = document.activeElement as HTMLElement | null;
      return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
    };
    const resetWindowScroll = () => {
      if (isEditing()) return;
      if (window.scrollY !== 0 || window.scrollX !== 0) window.scrollTo(0, 0);
    };
    const deferredReset = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(resetWindowScroll, 80);
    };
    const vv = window.visualViewport;
    window.addEventListener("scroll", deferredReset, { passive: true });
    window.addEventListener("focusout", deferredReset);
    vv?.addEventListener("resize", deferredReset);
    resetWindowScroll();
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("scroll", deferredReset);
      window.removeEventListener("focusout", deferredReset);
      vv?.removeEventListener("resize", deferredReset);
    };
  }, [isMobile]);

  const openCommandPalette = () => {
    void loadCommandPalette();
    setCmdOpen(true);
  };

  // 收合／展開採 FLIP GPU transform，且只改非繼承屬性 width/paddingLeft（零全樹 Style Recalc、零逐幀 Layout）
  useLayoutEffect(() => {
    const prevW = prevEffectiveWidthRef.current;
    prevEffectiveWidthRef.current = effectiveWidth;
    if (
      prevW === null ||
      prevW === effectiveWidth ||
      isMobile ||
      isResizing ||
      !workspaceRef.current
    ) {
      return;
    }
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const ws = workspaceRef.current;
    if (reduced || typeof ws.animate !== "function") return;

    const delta = prevW - effectiveWidth;
    if (Math.abs(delta) < 4) return;
    ws.style.willChange = "transform";
    const anim = ws.animate(
      [
        { transform: `translate3d(${delta}px, 0, 0)` },
        { transform: "translate3d(0, 0, 0)" },
      ],
      {
        duration: 160,
        easing: "cubic-bezier(0.16, 1, 0.3, 1)",
      },
    );
    const clearWillChange = () => {
      ws.style.willChange = "";
    };
    anim.onfinish = clearWillChange;
    anim.oncancel = clearWillChange;
  }, [effectiveWidth, isMobile, isResizing]);

  const isMobileMoreActive =
    !MOBILE_PRIMARY_TABS.some((tab) => tab.to === pathname);

  return (
    <div
      className={cn(
        "bg-background text-foreground antialiased selection:bg-primary/25 selection:text-foreground",
        // 手機：固定視口殼。文件本身永不捲動，只有 <main> 捲動；頂欄與底欄是殼內的一般流元素，
        // 不靠 position: fixed/sticky 對齊視口，避開 iOS 26 WebKit 鍵盤收起／工具列伸縮後
        // fixed 元素錯位（WebKit bug 297779：底欄浮到畫面中間、頂欄被捲走）。
        isMobile ? "fixed inset-0 flex flex-col overflow-hidden" : "min-h-[100dvh] overflow-x-clip"
      )}
    >
      <RoutePendingBar pending={isRoutePending} />
      {/* ==================== 桌機側邊欄（1:1 對標 Sentrix：品牌+回測圖表 / 獨立捲動分類 / 極簡底部+收合） ==================== */}
      {!isMobile && (
        <aside
          ref={asideRef}
          style={{ width: `${effectiveWidth}px` }}
          className="fixed inset-y-0 left-0 z-30 flex flex-col border-r border-white/[0.07] bg-sidebar select-none [contain:layout_style]"
        >
          {/* 寬度拖曳分隔條 */}
          <div
            className="absolute top-0 -right-[5px] bottom-0 w-[10px] cursor-col-resize z-40 flex items-center justify-center select-none touch-none group"
            onPointerDown={handleResizerPointerDown}
            onDoubleClick={handleResizerDblClick}
            title={collapsed ? "向右拖移展開側邊欄" : "拖移調整寬度 · 雙擊重設 (256px)"}
            role="separator"
            aria-orientation="vertical"
          >
            <div
              className={cn(
                "absolute inset-y-0 left-[4px] w-[2px] transition-colors pointer-events-none",
                isResizing ? "bg-primary" : "bg-transparent group-hover:bg-primary/65"
              )}
            />
          </div>

          {/* 1. 頂部品牌列 + Sentrix 同款暖金漸層「回測圖表 ›」（對標 Sentrix「專業圖表 ›」） */}
          {!collapsed ? (
            <div className="flex h-14 shrink-0 items-center justify-between gap-2 px-3.5 border-b border-white/[0.06]">
              <Link to="/" instantOnPress className="flex items-center gap-2 min-w-0 group" title="CatOS">
                <span className="grid size-8 shrink-0 place-items-center rounded-xl bg-white/[0.06] border border-white/[0.09] text-primary transition-colors group-hover:border-primary/40">
                  <Cat className="size-4.5" strokeWidth={2} />
                </span>
                <span className="text-base font-bold tracking-tight text-foreground truncate">
                  CatOS
                </span>
              </Link>

              <Link
                to="/pro-chart"
                instantOnPress
                className="catos-cta-pill inline-flex h-8 shrink-0 items-center gap-1 rounded-full px-3 text-t2 font-semibold transition-all"
                title={isZh ? "開啟多幣專業圖表工作區" : "Open Pro Chart"}
              >
                <CandlestickChart className="size-3.5" strokeWidth={2.2} />
                <span>{isZh ? "專業圖表" : "Pro Chart"}</span>
                <ChevronRight className="size-3.5 -mr-0.5" strokeWidth={2.4} />
              </Link>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-2 py-3 shrink-0 border-b border-white/[0.06]">
              <Link
                to="/"
                instantOnPress
                className="grid size-9 place-items-center rounded-xl bg-white/[0.06] border border-white/[0.09] text-primary hover:border-primary/40 transition-colors"
                title="CatOS 帳戶總覽"
              >
                <Cat className="size-5" strokeWidth={2} />
              </Link>
              <Link
                to="/pro-chart"
                instantOnPress
                className="catos-cta-pill grid size-9 place-items-center rounded-full transition-all"
                title={isZh ? "專業圖表" : "Pro Charts"}
              >
                <CandlestickChart className="size-4" strokeWidth={2.2} />
              </Link>
            </div>
          )}

          {/* 2. 中部獨立捲動導覽區 */}
          <nav
            aria-label={isZh ? "主導覽" : "Main navigation"}
            className={cn(
              "min-h-0 flex-1 overflow-y-auto overflow-x-hidden custom-scrollbar",
              collapsed ? "px-1.5 py-2.5 space-y-1.5" : "px-2.5 py-3 space-y-1"
            )}
          >
            {/* 系統總覽直達入口 */}
            {!collapsed ? (
              <Link
                to="/"
                instantOnPress
                activeOptions={{ exact: true }}
                className={cn(
                  "flex h-10 items-center gap-2.5 rounded-xl border px-3 text-t4 transition-colors",
                  pathname === "/"
                    ? "border-primary/75 bg-primary/[0.08] font-semibold text-foreground"
                    : "border-transparent font-medium text-foreground/80 hover:bg-white/[0.05] hover:text-foreground"
                )}
              >
                <LayoutDashboard
                  className={cn("size-[18px] shrink-0", pathname === "/" ? "text-primary" : "text-muted-foreground")}
                  strokeWidth={1.8}
                />
                <NavLabel zh={HOME_ITEM.name} en={HOME_ITEM.sub} />
              </Link>
            ) : (
              <Link
                to="/"
                instantOnPress
                activeOptions={{ exact: true }}
                onMouseEnter={() => setFlyout(null)}
                className={cn(
                  "mx-auto flex h-[50px] w-[58px] flex-col items-center justify-center gap-1 rounded-xl border transition-colors",
                  pathname === "/"
                    ? "border-primary/75 bg-primary/[0.10] text-foreground font-semibold"
                    : "border-transparent text-muted-foreground hover:bg-white/[0.06] hover:text-foreground"
                )}
                title={isZh ? HOME_ITEM.name : HOME_ITEM.sub}
              >
                <LayoutDashboard
                  className={cn("size-[18px]", pathname === "/" && "text-primary")}
                  strokeWidth={1.8}
                />
                <span className="text-t1 leading-none">
                  {isZh ? HOME_ITEM.short : "Home"}
                </span>
              </Link>
            )}

            {/* 可獨立展開／同時多開的分類群組 */}
            {visibleGroups.map((group) => {
              const GroupIcon = group.icon;
              const isGroupActive = group.items.some((item) => isNavItemActive(item.to, pathname));
              const isOpen = Boolean(openGroups[group.key]);

              if (collapsed) {
                return (
                  <button
                    key={group.key}
                    type="button"
                    aria-expanded={flyout?.group.key === group.key}
                    aria-current={isGroupActive ? "true" : undefined}
                    onMouseEnter={(e) => openFlyout(group, e.currentTarget)}
                    onMouseLeave={scheduleFlyoutClose}
                    onFocus={(e) => openFlyout(group, e.currentTarget)}
                    onClick={(e) => {
                      if (flyout?.group.key === group.key) {
                        setFlyout(null);
                      } else {
                        openFlyout(group, e.currentTarget);
                      }
                    }}
                    className={cn(
                      "mx-auto flex h-[50px] w-[58px] flex-col items-center justify-center gap-1 rounded-xl border transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/60",
                      isGroupActive || flyout?.group.key === group.key
                        ? "border-primary/75 bg-primary/[0.10] text-foreground font-semibold"
                        : "border-transparent text-muted-foreground hover:bg-white/[0.06] hover:text-foreground"
                    )}
                    title={isZh ? group.titleZh : group.titleEn}
                  >
                    <GroupIcon
                      className={cn("size-[18px]", (isGroupActive || flyout?.group.key === group.key) && "text-primary")}
                      strokeWidth={1.8}
                    />
                    <span className="text-t1 leading-none">
                      {isZh ? group.shortZh : group.shortEn}
                    </span>
                  </button>
                );
              }

              return (
                <div key={group.key} className="pt-0.5">
                  <button
                    type="button"
                    onClick={() => toggleGroup(group.key)}
                    aria-expanded={isOpen}
                    aria-current={isGroupActive ? "true" : undefined}
                    className={cn(
                      "flex h-10 w-full items-center gap-2.5 rounded-xl border px-3 text-left text-t4 transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/60",
                      isGroupActive
                        ? "border-primary/75 bg-primary/[0.06] font-semibold text-foreground"
                        : "border-transparent font-medium text-foreground/85 hover:bg-white/[0.05] hover:text-foreground"
                    )}
                  >
                    <GroupIcon
                      className={cn(
                        "size-[18px] shrink-0",
                        isGroupActive ? "text-primary" : "text-muted-foreground"
                      )}
                      strokeWidth={1.8}
                    />
                    <span className="min-w-0 flex-1 truncate">
                      {isZh ? group.titleZh : group.titleEn}
                    </span>
                    {isOpen ? (
                      <ChevronDown className="size-4 shrink-0 text-muted-foreground/80" />
                    ) : (
                      <ChevronRight className="size-4 shrink-0 text-muted-foreground/70" />
                    )}
                  </button>

                  <div
                    className={cn(
                      "grid transition-[grid-template-rows,opacity] duration-150 ease-[cubic-bezier(0.16,1,0.3,1)]",
                      isOpen ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0"
                    )}
                  >
                    <div className="overflow-hidden">
                      <div className="mt-1 space-y-0.5">
                        {group.items.map((item) => {
                          const isItemActive = isNavItemActive(item.to, pathname);
                          const ItemIcon = ITEM_ICONS[item.to] ?? Compass;
                          return (
                            <Link
                              key={item.to}
                              to={item.to}
                              instantOnPress
                              tabIndex={isOpen ? undefined : -1}
                              aria-current={isItemActive ? "page" : undefined}
                              className={cn(
                                "flex h-9 items-center gap-2.5 rounded-lg pl-5 pr-3 text-t4 transition-colors duration-100 active:scale-[0.99]",
                                isItemActive
                                  ? "bg-white/[0.08] font-semibold text-foreground"
                                  : "text-muted-foreground hover:bg-white/[0.04] hover:text-foreground"
                              )}
                            >
                              <ItemIcon className="size-4 shrink-0" strokeWidth={1.65}/><NavLabel zh={item.name} en={item.sub} />
                              {isItemActive && (
                                <span className="size-1.5 shrink-0 rounded-full bg-primary" />
                              )}
                            </Link>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </nav>

          {/* 3. 底部固定區（1:1 復刻 Sentrix 側欄底部：系統日誌／系統設定／本機工作站 «） */}
          <div className="mt-auto shrink-0 border-t border-white/[0.07] px-2.5 py-2 space-y-0.5">
            {FOOTER_LINKS.map((item) => {
              const Icon = item.icon;
              const active = pathname === item.to;
              if (collapsed) {
                return (
                  <Link
                    key={item.to}
                    to={item.to}
                    instantOnPress
                    onMouseEnter={() => setFlyout(null)}
                    className={cn(
                      "mx-auto flex h-10 w-[52px] items-center justify-center rounded-xl transition-colors",
                      active
                        ? "bg-white/[0.08] text-primary"
                        : "text-muted-foreground hover:bg-white/[0.06] hover:text-foreground"
                    )}
                    title={isZh ? item.nameZh : item.nameEn}
                  >
                    <Icon className="size-[18px]" strokeWidth={1.8} />
                  </Link>
                );
              }
              return (
                <Link
                  key={item.to}
                  to={item.to}
                  instantOnPress
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "flex h-9 items-center gap-2.5 rounded-xl px-3 text-t4 transition-colors",
                    active
                      ? "bg-white/[0.08] font-semibold text-foreground"
                      : "text-foreground/80 hover:bg-white/[0.05] hover:text-foreground"
                  )}
                >
                  <Icon
                    className={cn("size-[17px] shrink-0", active ? "text-primary" : "text-muted-foreground")}
                    strokeWidth={1.8}
                  />
                  <NavLabel zh={item.nameZh} en={item.nameEn} />
                </Link>
              );
            })}

            {!collapsed ? (
              <div className="flex items-center justify-between gap-2 px-2 pt-1.5 text-t2 text-muted-foreground/75">
                <span className="font-mono text-t1 text-muted-foreground/70 truncate">
                  {isZh ? "本機量化工作站" : "Local Workstation"}
                </span>
                <button
                  type="button"
                  onClick={toggleCollapsed}
                  title={isZh ? "收合側邊欄 (Ctrl+B)" : "Collapse sidebar (Ctrl+B)"}
                  aria-label={isZh ? "收合側邊欄" : "Collapse sidebar"}
                  className="grid size-7 place-items-center rounded-lg text-muted-foreground hover:bg-white/[0.07] hover:text-foreground transition-colors cursor-pointer"
                >
                  <ChevronsLeft className="size-4" />
                </button>
              </div>
            ) : (
              <div className="flex justify-center pt-1">
                <button
                  type="button"
                  onClick={toggleCollapsed}
                  title={isZh ? "固定展開側邊欄 (Ctrl+B)" : "Expand sidebar (Ctrl+B)"}
                  aria-label={isZh ? "展開側邊欄" : "Expand sidebar"}
                  className="grid size-8 place-items-center rounded-lg text-muted-foreground hover:bg-white/[0.07] hover:text-foreground transition-colors cursor-pointer"
                >
                  <ChevronsRight className="size-4" />
                </button>
              </div>
            )}
          </div>
        </aside>
      )}

      {/* 窄欄 Hover/Focus 浮出子選單（Fixed 脫離 overflow 裁切，零推擠主畫面） */}
      {!isMobile && collapsed && flyout && (
        <div
          role="menu"
          aria-label={isZh ? flyout.group.titleZh : flyout.group.titleEn}
          onMouseEnter={cancelFlyoutClose}
          onMouseLeave={scheduleFlyoutClose}
          style={{ left: FOLDED_SIDEBAR_WIDTH + 6, top: flyout.top }}
          className="fixed z-50 w-[208px] rounded-2xl border border-white/[0.14] bg-popover p-1.5 shadow-[0_20px_52px_rgba(0,0,0,0.88)] ring-1 ring-white/[0.05] catos-pop-enter"
        >
          <div className="px-2.5 py-1.5 text-t2 font-semibold text-muted-foreground">
            {isZh ? flyout.group.titleZh : flyout.group.titleEn}
          </div>
          <div className="space-y-0.5">
            {flyout.group.items.map((item) => {
              const isItemActive = isNavItemActive(item.to, pathname);
              return (
                <Link
                  key={item.to}
                  to={item.to}
                  onClick={() => setFlyout(null)}
                  aria-current={isItemActive ? "page" : undefined}
                  className={cn(
                    "flex h-9 items-center justify-between rounded-xl px-2.5 text-t3 transition-colors",
                    isItemActive
                      ? "bg-primary/[0.12] font-semibold text-foreground"
                      : "text-muted-foreground hover:bg-white/[0.06] hover:text-foreground"
                  )}
                >
                  <span className="truncate">{isZh ? item.name : item.sub}</span>
                  {isItemActive && <span className="size-1.5 rounded-full bg-primary" />}
                </Link>
              );
            })}
          </div>
        </div>
      )}

      {/* ==================== 主工作區容器（FLIP GPU 滑移，零逐幀 padding-left 重排與零全樹 CSS 變數污染） ==================== */}
      <div
        ref={workspaceRef}
        style={isMobile ? undefined : { paddingLeft: `${effectiveWidth}px` }}
        className={cn(
          "min-w-0",
          isMobile && "flex min-h-0 flex-1 flex-col",
        )}
      >
        {/* 56px 頂部導覽列（移除全寬 backdrop-blur-xl，捲動 0 GPU 模糊重繪） */}
        <header
          className={cn(
            "z-30 flex items-center justify-between gap-2.5 border-b border-white/[0.07] px-3.5 lg:px-5 [contain:layout_style]",
            isMobile
              ? "relative shrink-0 h-[calc(3.5rem+var(--safe-top))] pt-[var(--safe-top)] bg-background"
              : "sticky top-0 h-14 bg-background/95"
          )}
        >
          {/* 左側：行動端 Logo+搜尋膠囊 / 桌機搜尋膠囊+頁名 */}
          <div className="flex items-center gap-3 min-w-0 flex-1">
            {isMobile ? (
              <>
                <Link to="/" className="grid size-8 shrink-0 place-items-center rounded-xl bg-white/[0.06] border border-white/[0.09] text-primary">
                  <Cat className="size-4.5" strokeWidth={2} />
                </Link>
                <button
                  type="button"
                  onClick={openCommandPalette}
                  className="flex h-9 min-w-0 flex-1 items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.05] px-3 text-t3 text-muted-foreground cursor-pointer"
                >
                  <Search className="size-3.5 shrink-0" />
                  <span className="truncate text-left">
                    {isZh ? (current?.name ?? "搜尋策略或頁面") : (current?.sub ?? "Search")}
                  </span>
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  onClick={openCommandPalette}
                  onPointerEnter={() => { void loadCommandPalette(); }}
                  className="flex h-9 w-56 lg:w-64 items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.05] px-3.5 text-t3 text-muted-foreground transition-colors hover:border-white/[0.16] hover:bg-white/[0.08] hover:text-foreground cursor-pointer"
                >
                  <Search className="size-3.5 shrink-0" />
                  <span className="flex-1 truncate text-left">
                    {isZh ? "搜尋策略、回測或指令..." : "Search strategies, pages..."}
                  </span>
                  <kbd className="rounded bg-white/[0.07] px-1.5 py-0.5 font-mono text-t1 text-muted-foreground">
                    /
                  </kbd>
                </button>

                <span className="hidden xl:inline text-t3 font-medium text-muted-foreground truncate">
                  {isZh ? (current?.name ?? "帳戶總覽") : (current?.sub ?? "Overview")}
                </span>
              </>
            )}

            {/* 異常警示條（正常時不佔空間，僅有異常或待恢復命令時浮出） */}
            <div className="hidden lg:flex items-center min-w-0 overflow-hidden">
              <SimulationStatusStrip />
            </div>
          </div>

          {/* 右側控制群（1:1 對標 Sentrix 右上：預覽模式識別 + 唯一分段膠囊 + 36px 純淨圖示群 + 漸層圓球帳號） */}
          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            {showcaseEnabled && (
              <button
                type="button"
                onClick={() => setShowcaseEnabled(false)}
                title={isZh ? "目前為前端預覽假資料模式（非真實帳務），點擊切回即時後端" : "Preview dataset active — click to switch back to live backend"}
                className="inline-flex h-8 items-center gap-1.5 rounded-full border border-primary/35 bg-primary/[0.12] px-2.5 text-t2 font-medium text-primary transition-colors hover:bg-primary/[0.2] cursor-pointer whitespace-nowrap"
              >
                <FlaskConical className="size-3.5 shrink-0" />
                <span>{isMobile ? (isZh ? "預覽" : "Mock") : isZh ? "預覽假資料" : "Preview Data"}</span>
                <span className="hidden sm:inline text-primary/70">·</span>
                <span className="hidden sm:inline text-foreground/90">{isZh ? "切回即時" : "Live"}</span>
                <X className="size-3 shrink-0 opacity-75" />
              </button>
            )}
            
            {!isMobile && dashboardTools}
            <ControlCenterPopover />
            <NotificationsPopover />
            <AccountMenu />
          </div>
        </header>

        <main
          data-app-scroll={isMobile ? "" : undefined}
          className={cn(
            "w-full min-w-0 p-3 lg:p-4",
            isMobile &&
              "min-h-0 flex-1 overflow-y-auto overflow-x-clip overscroll-contain touch-pan-y [-webkit-overflow-scrolling:touch] pb-6"
          )}
        >
          <div key={pathname} className="catos-page-enter min-w-0">
            {children}
          </div>
        </main>
      </div>

      {/* ==================== 行動端底部導覽列（殼內一般流，永遠貼齊殼底，不用 fixed） ==================== */}
      {isMobile && (
        <>
          <nav
            aria-label={isZh ? "行動版導覽" : "Mobile navigation"}
            className="relative z-40 shrink-0 border-t border-white/[0.08] bg-sidebar pb-[var(--safe-bottom)]"
          >
            <div className="grid h-16 grid-cols-5 items-center px-1">
              {MOBILE_PRIMARY_TABS.map(({ to, labelZh, labelEn, icon: Icon }) => {
                const active = pathname === to;
                return (
                  <Link
                    key={to}
                    to={to}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex min-h-[44px] flex-col items-center justify-center gap-1 rounded-xl transition-colors",
                      active ? "text-primary font-semibold" : "text-muted-foreground hover:text-foreground"
                    )}
                  >
                    <Icon className="size-5" strokeWidth={active ? 2.1 : 1.75} />
                    <span className="text-t1 leading-none">{isZh ? labelZh : labelEn}</span>
                  </Link>
                );
              })}

              <button
                type="button"
                onClick={() => setMobileMoreOpen((v) => !v)}
                aria-expanded={mobileMoreOpen}
                className={cn(
                  "flex min-h-[44px] flex-col items-center justify-center gap-1 rounded-xl transition-colors cursor-pointer",
                  mobileMoreOpen || isMobileMoreActive
                    ? "text-primary font-semibold"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                <MoreHorizontal className="size-5" strokeWidth={2} />
                <span className="text-t1 leading-none">{isZh ? "更多" : "More"}</span>
              </button>
            </div>
          </nav>

          {/* 行動端「更多」分類抽屜 */}
          {mobileMoreOpen && (
            <div className="fixed inset-0 z-50 flex flex-col justify-end">
              <div
                onClick={() => setMobileMoreOpen(false)}
                className="fixed inset-0 bg-black/65 backdrop-blur-xs"
              />
              <div
                role="dialog"
                aria-label={isZh ? "全部功能導覽" : "All sections"}
                className="relative z-10 max-h-[82dvh] overflow-y-auto overscroll-contain rounded-t-2xl border-t border-white/[0.12] bg-popover px-4 pt-2.5 pb-[max(1.5rem,env(safe-area-inset-bottom))] shadow-2xl space-y-4"
              >
                <div className="mx-auto -mb-1 h-1 w-9 rounded-full bg-white/20" aria-hidden="true" />
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Bot className="size-4 text-primary" />
                    <span className="text-sm font-semibold text-foreground">
                      {isZh ? "全部功能" : "All Modules"}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setMobileMoreOpen(false)}
                    aria-label={isZh ? "關閉選單" : "Close menu"}
                    className="touch-hit grid size-9 place-items-center rounded-full bg-white/[0.07] text-muted-foreground hover:text-foreground cursor-pointer"
                  >
                    <X className="size-4" />
                  </button>
                </div>

                {visibleGroups.map((group) => {
                  const GroupIcon = group.icon;
                  return (
                    <div key={group.key} className="space-y-1.5">
                      <div className="flex items-center gap-2 px-1 text-t2 font-semibold text-muted-foreground">
                        <GroupIcon className="size-3.5 text-primary" />
                        <span>{isZh ? group.titleZh : group.titleEn}</span>
                      </div>
                      <div className="grid grid-cols-2 gap-1.5">
                        {group.items.map((item) => {
                          const active = pathname === item.to;
                          return (
                            <Link
                              key={item.to}
                              to={item.to}
                              onClick={() => setMobileMoreOpen(false)}
                              className={cn(
                                "flex min-h-[44px] items-center justify-between rounded-xl border px-3 text-t3 font-medium transition-colors",
                                active
                                  ? "border-primary/70 bg-primary/[0.10] text-foreground font-semibold"
                                  : "border-white/[0.07] bg-white/[0.03] text-foreground/85 hover:bg-white/[0.07]"
                              )}
                            >
                              <span className="truncate">{isZh ? item.name : item.sub}</span>
                              <ChevronRight className="size-3.5 text-muted-foreground" />
                            </Link>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}

                <div className="space-y-1.5">
                  <div className="flex items-center gap-2 px-1 text-t2 font-semibold text-muted-foreground">
                    <ShieldCheck className="size-3.5 text-primary" />
                    <span>{isZh ? "系統管理" : "System"}</span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    {FOOTER_LINKS.map((item) => {
                      const active = pathname === item.to;
                      return (
                        <Link
                          key={item.to}
                          to={item.to}
                          onClick={() => setMobileMoreOpen(false)}
                          className={cn(
                            "flex min-h-[44px] items-center justify-between rounded-xl border px-3 text-t3 font-medium transition-colors",
                            active
                              ? "border-primary/70 bg-primary/[0.10] text-foreground font-semibold"
                              : "border-white/[0.07] bg-white/[0.03] text-foreground/85 hover:bg-white/[0.07]"
                          )}
                        >
                          <span className="truncate">{isZh ? item.nameZh : item.nameEn}</span>
                          <ChevronRight className="size-3.5 text-muted-foreground" />
                        </Link>
                      );
                    })}
                  </div>
                </div>
              </div>
            </div>
          )}
        </>
      )}

      {/* 全域快捷指令台 (Ctrl + K / /)：僅在開啟時動態載入 cmdk 與對話框 */}
      {cmdOpen && (
        <Suspense fallback={null}>
          <LazyCommandPalette open={cmdOpen} onOpenChange={setCmdOpen} />
        </Suspense>
      )}
    </div>
  );
}

export function PageHead({
  title,
  code,
  desc,
  right,
}: {
  title: string;
  code: string;
  desc: string;
  dateText?: string;
  onExport?: () => void;
  isExported?: boolean;
  right?: ReactNode;
}) {
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2.5 panel px-4 py-2.5 text-xs">
      <div className="flex items-center gap-2.5 min-w-0">
        <span className="font-mono text-t1 font-semibold uppercase tracking-wider text-primary bg-primary/12 rounded-md px-2 py-0.5 shrink-0">
          {code}
        </span>
        <span className="font-semibold text-foreground text-sm truncate">
          {title}
        </span>
        {desc && (
          <span className="text-t2 text-muted-foreground hidden md:inline truncate">
            · {desc}
          </span>
        )}
      </div>
      {right && <div className="flex items-center gap-1.5 shrink-0">{right}</div>}
    </div>
  );
}

export function Panel({ title, meta, className, children }: { title: ReactNode; meta?: ReactNode; className?: string; children: ReactNode }) {
  return (
    <section className={cn("panel flex min-w-0 flex-col overflow-hidden", className)}>
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5 shrink-0">
        <div className="flex items-center gap-2">
          <h2 className="text-t4 font-semibold text-foreground tracking-tight">{title}</h2>
        </div>
        {meta}
      </header>
      <div className="min-w-0 flex-1 p-3.5 flex flex-col overflow-hidden">{children}</div>
    </section>
  );
}
