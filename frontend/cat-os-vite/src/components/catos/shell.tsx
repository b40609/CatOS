import { Link, useRouterState } from "@tanstack/react-router";
import { AccountMenu } from "@/components/catos/account-menu";
import {
  Activity,
  Bot,
  Cat,
  ChevronDown,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  Cpu,
  FlaskConical,
  LayoutDashboard,
  MoreHorizontal,
  Radio,
  Search,
  Settings2,
  TrendingUp,
  X,
  type LucideIcon,
} from "lucide-react";
import { useState, useEffect, useRef, type ReactNode } from "react";
import { useI18n } from "@/lib/i18n";
import { ModeSelector } from "@/components/catos/mode-selector";
import { CardManagerDropdown } from "@/components/catos/card-manager-dropdown";
import { PreferencesPopover } from "@/components/catos/preferences-popover";
import { CommandPalette } from "@/components/catos/command-palette";
import { SimulationStatusStrip } from "@/components/catos/simulation-status-strip";
import { cn } from "@/lib/utils";
import { useIsMobile } from "@/hooks/use-mobile";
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
  name: "系統總覽",
  sub: "Overview",
  short: "總覽",
};

const NAV_GROUPS: NavigationGroup[] = [
  {
    key: "strategy",
    titleZh: "策略研究",
    titleEn: "Research",
    shortZh: "研究",
    shortEn: "Lab",
    icon: TrendingUp,
    items: [
      { to: "/strategies", name: "策略中心", sub: "Strategy Hub", short: "策略" },
      { to: "/backtest", name: "歷史回測", sub: "Backtesting", short: "回測" },
      { to: "/optimization", name: "參數優化", sub: "Optimization", short: "優化" },
      { to: "/validation", name: "滾動驗證", sub: "Walk-Forward", short: "驗證" },
      { to: "/review", name: "策略覆盤", sub: "Strategy Review", short: "覆盤" },
    ],
  },
  {
    key: "execution",
    titleZh: "執行與監控",
    titleEn: "Execution",
    shortZh: "執行",
    shortEn: "Exec",
    icon: Cpu,
    items: [
      { to: "/bots", name: "實例監控", sub: "Fleet Monitor", short: "實例" },
      { to: "/demo-bot", name: "模擬盤 Bot", sub: "OKX Demo", short: "模擬盤" },
      { to: "/risk", name: "風控中心", sub: "Risk Control", short: "風控" },
    ],
  },
  {
    key: "system",
    titleZh: "系統管理",
    titleEn: "System",
    shortZh: "系統",
    shortEn: "Sys",
    icon: Settings2,
    items: [
      { to: "/logs", name: "系統日誌", sub: "System Logs", short: "日誌" },
      { to: "/settings", name: "系統設定", sub: "Settings", short: "設定" },
    ],
  },
];

const ALL_ITEMS: NavigationItem[] = [HOME_ITEM, ...NAV_GROUPS.flatMap((g) => g.items)];

const MOBILE_PRIMARY_TABS: {
  to: string;
  labelZh: string;
  labelEn: string;
  icon: LucideIcon;
}[] = [
  { to: "/", labelZh: "總覽", labelEn: "Home", icon: LayoutDashboard },
  { to: "/strategies", labelZh: "策略", labelEn: "Hub", icon: Activity },
  { to: "/backtest", labelZh: "回測", labelEn: "Test", icon: FlaskConical },
  { to: "/demo-bot", labelZh: "模擬盤", labelEn: "Demo", icon: Radio },
];

export function AppShell({ children, dashboardTools }: { children: ReactNode; dashboardTools?: ReactNode }) {
  const {
    collapsed,
    sidebarWidth,
    openGroups,
    setCollapsed,
    setSidebarWidth,
    resetSidebarWidth,
    toggleCollapsed,
    toggleGroup,
    ensureGroupOpen,
  } = useSidebarStore();

  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const current = ALL_ITEMS.find((n) => n.to === pathname);
  const activeGroup = NAV_GROUPS.find((g) => g.items.some((item) => item.to === pathname));
  const { t, language } = useI18n();
  const isZh = language === "zh-TW";
  const isMobile = useIsMobile();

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

  // 切換路由時自動關閉暫時浮層與行動抽屜
  useEffect(() => {
    setFlyout(null);
    setMobileMoreOpen(false);
  }, [pathname]);

  // 鍵盤 Esc 關閉窄欄 Flyout 與行動抽屜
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
    const startX = e.clientX;
    const startW = collapsedRef.current ? FOLDED_SIDEBAR_WIDTH : sidebarWidthRef.current;

    const onPointerMove = (moveEvent: PointerEvent) => {
      const deltaX = moveEvent.clientX - startX;
      const rawTarget = startW + deltaX;

      if (collapsedRef.current) {
        if (rawTarget > EXPAND_THRESHOLD) {
          collapsedRef.current = false;
          setCollapsed(false);
          setSidebarWidth(Math.min(MAX_SIDEBAR_WIDTH, Math.max(MIN_SIDEBAR_WIDTH, rawTarget)));
        }
        return;
      }

      if (rawTarget < COLLAPSE_THRESHOLD) {
        collapsedRef.current = true;
        setCollapsed(true);
        return;
      }

      collapsedRef.current = false;
      setCollapsed(false);
      setSidebarWidth(Math.min(MAX_SIDEBAR_WIDTH, Math.max(MIN_SIDEBAR_WIDTH, rawTarget)));
    };

    const onPointerUp = () => {
      setIsResizing(false);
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

  // 全域 Ctrl+B 收合／展開側邊欄
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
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
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [toggleCollapsed]);

  const openCommandPalette = () => {
    window.dispatchEvent(new CustomEvent("catos-open-command-palette"));
  };

  const isMobileMoreActive =
    pathname !== "/" && !MOBILE_PRIMARY_TABS.some((tab) => tab.to === pathname);

  return (
    <div className="min-h-[100dvh] overflow-x-clip bg-background text-foreground antialiased selection:bg-primary/25 selection:text-foreground">
      {/* ==================== 桌機側邊欄（對標 Sentrix 實機三段式：頂部品牌+CTA / 中部獨立捲動分類 / 底部固定） ==================== */}
      {!isMobile && (
        <aside
          style={{ width: effectiveWidth }}
          className={cn(
            "fixed inset-y-0 left-0 z-30 flex flex-col border-r border-white/[0.07] bg-sidebar select-none",
            !isResizing && "transition-[width] duration-200 ease-out"
          )}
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

          {/* 1. 頂部品牌列 + Sentrix 同款高質感主行動膠囊按鈕 */}
          {!collapsed ? (
            <div className="flex h-14 shrink-0 items-center justify-between gap-2 px-3.5 border-b border-white/[0.06]">
              <Link
                to="/"
                className="flex items-center gap-2 min-w-0 group"
                title="CatOS"
              >
                <span className="grid size-8 shrink-0 place-items-center rounded-xl bg-white/[0.06] border border-white/[0.09] text-primary transition-colors group-hover:border-primary/40">
                  <Cat className="size-4.5" strokeWidth={2} />
                </span>
                <span className="text-base font-bold tracking-tight text-foreground truncate">
                  CatOS
                </span>
              </Link>

              <Link
                to="/demo-bot"
                className="catos-cta-pill inline-flex h-8 shrink-0 items-center gap-1 rounded-full px-3 text-t2 font-semibold transition-all"
                title={isZh ? "開啟 OKX 模擬盤即時監控" : "Open OKX Demo Bot"}
              >
                <Radio className="size-3.5" strokeWidth={2.2} />
                <span>{isZh ? "模擬盤" : "Demo"}</span>
                <ChevronRight className="size-3.5 -mr-0.5" strokeWidth={2.4} />
              </Link>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-2 py-3 shrink-0 border-b border-white/[0.06]">
              <Link
                to="/"
                className="grid size-9 place-items-center rounded-xl bg-white/[0.06] border border-white/[0.09] text-primary hover:border-primary/40 transition-colors"
                title="CatOS 系統總覽"
              >
                <Cat className="size-5" strokeWidth={2} />
              </Link>
              <Link
                to="/demo-bot"
                className="catos-cta-pill grid size-9 place-items-center rounded-full transition-all"
                title={isZh ? "模擬盤 Bot（OKX Demo）" : "OKX Demo Bot"}
              >
                <Radio className="size-4" strokeWidth={2.2} />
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
                <span className="truncate">{isZh ? HOME_ITEM.name : HOME_ITEM.sub}</span>
              </Link>
            ) : (
              <Link
                to="/"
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
            {NAV_GROUPS.map((group) => {
              const GroupIcon = group.icon;
              const isGroupActive = group.items.some((item) => item.to === pathname);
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

                  {isOpen && (
                    <div className="mt-1 space-y-0.5">
                      {group.items.map((item) => {
                        const isItemActive = pathname === item.to;
                        return (
                          <Link
                            key={item.to}
                            to={item.to}
                            aria-current={isItemActive ? "page" : undefined}
                            className={cn(
                              "flex h-9 items-center justify-between rounded-lg pl-10 pr-3 text-t4 transition-colors",
                              isItemActive
                                ? "bg-white/[0.08] font-semibold text-foreground"
                                : "text-muted-foreground hover:bg-white/[0.04] hover:text-foreground"
                            )}
                          >
                            <span className="truncate">{isZh ? item.name : item.sub}</span>
                            {isItemActive && (
                              <span className="size-1.5 shrink-0 rounded-full bg-primary" />
                            )}
                          </Link>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </nav>

          {/* 3. 底部固定區：個人檔案 + Sentrix 同款輕量收合條 */}
          <div className="mt-auto shrink-0 border-t border-white/[0.07] pt-2 pb-2 space-y-1.5">
            <AccountMenu isFolded={collapsed} />

            {!collapsed ? (
              <div className="flex items-center justify-between px-4 pt-0.5 text-t2 text-muted-foreground/75">
                <span className="truncate">{isZh ? "本機量化工作站" : "Local Quant OS"}</span>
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
              <div className="flex justify-center pt-0.5">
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
          className="fixed z-50 w-[208px] rounded-2xl border border-white/[0.14] bg-popover/98 p-1.5 shadow-[0_24px_60px_rgba(0,0,0,0.92)] ring-1 ring-white/[0.05] backdrop-blur-2xl animate-in fade-in slide-in-from-left-1 duration-120"
        >
          <div className="px-2.5 py-1.5 text-t2 font-semibold text-muted-foreground">
            {isZh ? flyout.group.titleZh : flyout.group.titleEn}
          </div>
          <div className="space-y-0.5">
            {flyout.group.items.map((item) => {
              const isItemActive = pathname === item.to;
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

      {/* ==================== 主工作區容器 ==================== */}
      <div
        style={{ paddingLeft: effectiveWidth }}
        className={cn(
          "min-w-0",
          !isResizing && "transition-[padding] duration-200 ease-out"
        )}
      >
        {/* 56px 頂部導覽列（對標 Sentrix 實機頂列：乾淨對齊、膠囊搜尋、無框線工具群） */}
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-white/[0.07] bg-background/92 px-3.5 backdrop-blur-xl lg:px-5">
          {/* 左側：行動端品牌 / 桌機麵包屑 + 膠囊全域搜尋 */}
          <div className="flex items-center gap-3 min-w-0 flex-1">
            {isMobile ? (
              <Link to="/" className="flex items-center gap-2 shrink-0">
                <span className="grid size-8 place-items-center rounded-xl bg-white/[0.06] border border-white/[0.09] text-primary">
                  <Cat className="size-4.5" strokeWidth={2} />
                </span>
                <span className="text-sm font-semibold text-foreground truncate">
                  {isZh ? (current?.name ?? "系統總覽") : (current?.sub ?? "Overview")}
                </span>
              </Link>
            ) : (
              <>
                <div className="flex items-center gap-2 text-t3 min-w-0 shrink-0">
                  <Link
                    to="/"
                    className="text-muted-foreground hover:text-foreground transition-colors"
                  >
                    {t("workspace_trail")}
                  </Link>
                  <span className="text-white/20">/</span>
                  <span className="font-semibold text-foreground truncate">
                    {isZh ? (current?.name ?? "系統總覽") : (current?.sub ?? "Overview")}
                  </span>
                </div>

                {/* Sentrix 同款圓角膠囊全域搜尋入口 */}
                <button
                  type="button"
                  onClick={openCommandPalette}
                  className="hidden md:flex h-9 w-56 lg:w-64 items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.04] px-3.5 text-t3 text-muted-foreground transition-colors hover:border-white/[0.16] hover:bg-white/[0.07] hover:text-foreground cursor-pointer"
                >
                  <Search className="size-3.5 shrink-0" />
                  <span className="flex-1 truncate text-left">
                    {isZh ? "搜尋策略、頁面或指令..." : "Search strategies, pages..."}
                  </span>
                  <kbd className="rounded bg-white/[0.07] px-1.5 py-0.5 font-mono text-t1 text-muted-foreground">
                    /
                  </kbd>
                </button>
              </>
            )}

            {/* 異常警示條（正常時不佔空間，僅有異常或待恢復命令時浮出） */}
            <div className="hidden lg:flex items-center min-w-0 overflow-hidden">
              <SimulationStatusStrip />
            </div>
          </div>

          {/* 右側控制群：嚴格 36px 等高、乾淨直覺 */}
          <div className="flex items-center gap-1.5 shrink-0">
            {isMobile && (
              <button
                type="button"
                onClick={openCommandPalette}
                aria-label={isZh ? "搜尋" : "Search"}
                className="grid size-9 place-items-center rounded-full text-muted-foreground hover:bg-white/[0.08] hover:text-foreground cursor-pointer"
              >
                <Search className="size-[18px]" strokeWidth={1.75} />
              </button>
            )}
            {dashboardTools ?? (current?.to === "/" ? <CardManagerDropdown /> : null)}
            <PreferencesPopover />
            <ModeSelector />
          </div>
        </header>

        <main className={cn("w-full min-w-0 p-3 lg:p-4", isMobile && "pb-24")}>
          {children}
        </main>
      </div>

      {/* ==================== 行動端底部毛玻璃導覽列（對標 Sentrix 390px 手機版） ==================== */}
      {isMobile && (
        <>
          <nav
            aria-label={isZh ? "行動版導覽" : "Mobile navigation"}
            className="fixed inset-x-0 bottom-0 z-40 border-t border-white/[0.08] bg-sidebar/95 backdrop-blur-xl pb-[env(safe-area-inset-bottom)]"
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
                className="relative z-10 max-h-[82dvh] overflow-y-auto overscroll-contain rounded-t-2xl border-t border-white/[0.12] bg-popover px-4 pt-3 pb-6 shadow-2xl space-y-4"
              >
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
                    className="grid size-9 place-items-center rounded-full bg-white/[0.07] text-muted-foreground hover:text-foreground cursor-pointer"
                  >
                    <X className="size-4" />
                  </button>
                </div>

                {NAV_GROUPS.map((group) => {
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

                <div className="border-t border-white/[0.08] pt-3">
                  <AccountMenu isFolded={false} />
                </div>
              </div>
            </div>
          )}
        </>
      )}

      {/* 全域快捷指令台 (Ctrl + K / /) */}
      <CommandPalette />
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
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-white/[0.07] bg-surface px-3.5 py-2 text-xs">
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
