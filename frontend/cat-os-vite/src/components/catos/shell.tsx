import { Link, useRouterState } from "@tanstack/react-router";
import {
  Activity,
  ArrowLeftRight,
  BarChart3,
  Bot,
  Building2,
  CandlestickChart,
  Cat,
  ChevronRight,
  FlaskConical,
  Globe,
  LayoutDashboard,
  LayoutGrid,
  Lock,
  Microscope,
  MoreHorizontal,
  Newspaper,
  PanelLeftClose,
  PanelLeftOpen,
  Radar,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Users,
  Wallet,
  X,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { useI18n } from "@/lib/i18n";
import { usePersonalOs } from "@/state/personalOsStore";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { instancesApi } from "@/adapters/strategy-instances-adapter";
import { CardManagerDropdown } from "@/components/catos/card-manager-dropdown";
import { ControlCenterPopover } from "@/components/catos/control-center-popover";
import { NotificationsPopover } from "@/components/catos/notifications-popover";
import { AccountMenu } from "@/components/catos/account-menu";
import { CommandPalette } from "@/components/catos/command-palette";
import { CatAvatar } from "@/components/catos/cat-avatar";
import { PersonalOsModal } from "@/components/catos/personal-os-modal";
import { OsStatusBar } from "@/components/catos/os-status-bar";
import { cn } from "@/lib/utils";
import { useIsMobile } from "@/hooks/use-mobile";
import {
  COLLAPSE_THRESHOLD,
  EXPAND_THRESHOLD,
  FOLDED_SIDEBAR_WIDTH,
  MAX_SIDEBAR_WIDTH,
  MIN_SIDEBAR_WIDTH,
  useSidebarStore,
} from "@/state/sidebarStore";
import pkg from "../../../package.json";

interface NavigationItem {
  to: string;
  name: string;
  sub: string;
  short: string;
  icon: LucideIcon;
  match?: (pathname: string) => boolean;
}

interface NavigationGroup {
  key: string;
  titleMono: string;
  titleZh: string;
  items: NavigationItem[];
}

/**
 * 2026-12-03 CatOS 7777 雙語精密側欄架構：
 * - 單層直達（Icon ＋ 中文名 ＋ 英文副標），杜絕多層折疊文字海
 * - 每個大領域的子頁面統一收納於該頁頂部的 CatSubTabs 微圓角切換軌
 */
const NAV_GROUPS: NavigationGroup[] = [
  {
    key: "overview",
    titleMono: "OVERVIEW",
    titleZh: "總覽",
    items: [
      {
        to: "/",
        name: "系統總覽",
        sub: "DASHBOARD",
        short: "總覽",
        icon: LayoutDashboard,
        match: (p) => p === "/",
      },
    ],
  },
  {
    key: "trading",
    titleMono: "TRADING",
    titleZh: "交易與帳戶",
    items: [
      {
        to: "/strategies",
        name: "策略中心",
        sub: "STRATEGIES",
        short: "策略",
        icon: Bot,
        match: (p) => p === "/strategies" || p.startsWith("/strategy/") || p === "/demo-bot" || p === "/bots",
      },
      {
        to: "/account",
        name: "帳戶與執行",
        sub: "ACCOUNT",
        short: "帳戶",
        icon: Wallet,
        match: (p) => p === "/account",
      },
      {
        to: "/risk",
        name: "風控與實盤",
        sub: "RISK & LIVE",
        short: "風控",
        icon: ShieldCheck,
        match: (p) => p === "/risk" || p === "/live",
      },
    ],
  },
  {
    key: "market",
    titleMono: "MARKET & INTEL",
    titleZh: "市場與情報",
    items: [
      { to: "/pro-chart", name: "專業圖表", sub: "PRO CHART", short: "圖表", icon: CandlestickChart },
      { to: "/markets", name: "行情總覽", sub: "MARKETS", short: "行情", icon: BarChart3 },
      { to: "/radar", name: "異動雷達", sub: "RADAR", short: "雷達", icon: Radar },
      { to: "/derivatives", name: "衍生品", sub: "DERIVATIVES", short: "衍生", icon: Activity },
      { to: "/flows", name: "資金流", sub: "CAPITAL FLOW", short: "資金", icon: ArrowLeftRight },
      { to: "/us-stocks", name: "美股市場", sub: "US EQUITIES", short: "美股", icon: Building2 },
      { to: "/macro", name: "宏觀總經", sub: "MACRO", short: "宏觀", icon: Globe },
      { to: "/news", name: "資訊早報", sub: "INTEL FEED", short: "資訊", icon: Newspaper },
      { to: "/copy", name: "鏈上鏡像", sub: "ON-CHAIN MIRROR", short: "鏡像", icon: Users },
    ],
  },
  {
    key: "quant",
    titleMono: "QUANT LAB",
    titleZh: "量化研發",
    items: [
      {
        to: "/backtest",
        name: "回測與驗證",
        sub: "BACKTEST LAB",
        short: "回測",
        icon: FlaskConical,
        match: (p) => p === "/backtest" || p === "/optimization" || p === "/validation" || p === "/review",
      },
      {
        to: "/research-lab",
        name: "研究與工具",
        sub: "RESEARCH LAB",
        short: "研究",
        icon: Microscope,
        match: (p) => p === "/research-lab" || p === "/ai-lab" || p === "/bot-studio" || p === "/intel-hub",
      },
    ],
  },
  {
    key: "system",
    titleMono: "SYSTEM",
    titleZh: "系統",
    items: [
      {
        to: "/settings",
        name: "系統與日誌",
        sub: "SETTINGS & LOGS",
        short: "系統",
        icon: Settings2,
        match: (p) => p === "/settings" || p === "/logs",
      },
    ],
  },
];

const EXTRA_BREADCRUMBS: Record<string, { name: string; sub: string }> = {
  "/optimization": { name: "參數優化", sub: "OPTIMIZATION" },
  "/validation": { name: "滾動驗證", sub: "WALK-FORWARD" },
  "/review": { name: "策略覆盤", sub: "STRATEGY REVIEW" },
  "/ai-lab": { name: "AI 結構審查", sub: "AI ANALYSIS" },
  "/bot-studio": { name: "機器人工作室", sub: "BOT STUDIO" },
  "/intel-hub": { name: "情報中樞", sub: "INTEL HUB" },
  "/live": { name: "實盤閘門", sub: "LIVE GATE" },
  "/logs": { name: "系統日誌", sub: "SYSTEM LOGS" },
  "/demo-bot": { name: "單幣 Bot（進階）", sub: "SINGLE BOT" },
  "/bots": { name: "本機重播模擬", sub: "LOCAL SIM" },
};

const ALL_NAV_ITEMS = NAV_GROUPS.flatMap((g) => g.items);

const MOBILE_PRIMARY_TABS: {
  to: string;
  labelZh: string;
  labelEn: string;
  icon: LucideIcon;
}[] = [
  { to: "/", labelZh: "總覽", labelEn: "Home", icon: LayoutDashboard },
  { to: "/strategies", labelZh: "策略", labelEn: "Strategies", icon: Bot },
  { to: "/account", labelZh: "帳戶", labelEn: "Account", icon: Wallet },
  { to: "/pro-chart", labelZh: "圖表", labelEn: "Chart", icon: CandlestickChart },
];

export function AppShell({ children, dashboardTools }: { children: ReactNode; dashboardTools?: ReactNode }) {
  const {
    collapsed,
    sidebarWidth,
    setCollapsed,
    setSidebarWidth,
    resetSidebarWidth,
    toggleCollapsed,
  } = useSidebarStore();

  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const { language } = useI18n();
  const isZh = language === "zh-TW";
  const isMobile = useIsMobile();

  const {
    interfaceMode,
    overviewLayout,
    showStatusBar,
    pinnedTopControls,
    liteModules,
    avatarId,
    customAvatarUrl,
    displayName,
    traderBadge,
    setOverviewLayout,
  } = usePersonalOs();
  const { enabled: showcaseEnabled, toggle: toggleShowcase, setEnabled: setShowcaseEnabled } = useShowcaseMode();

  const [isResizing, setIsResizing] = useState(false);
  const [mobileMoreOpen, setMobileMoreOpen] = useState(false);
  const [profileModalOpen, setProfileModalOpen] = useState(false);
  const [pinRefreshBusy, setPinRefreshBusy] = useState(false);

  const visibleGroups = useMemo(() => {
    if (interfaceMode === "pro") return NAV_GROUPS;
    return NAV_GROUPS.map((g) => ({
      ...g,
      items: g.items.filter((it) => {
        if (g.key === "overview" || g.key === "trading" || g.key === "system") return true;
        return liteModules[it.to] !== false;
      }),
    })).filter((g) => g.items.length > 0);
  }, [interfaceMode, liteModules]);

  const currentMeta = useMemo(() => {
    if (pathname.startsWith("/strategy/")) {
      return { name: "策略詳情", sub: "STRATEGY DETAIL" };
    }
    if (EXTRA_BREADCRUMBS[pathname]) {
      return EXTRA_BREADCRUMBS[pathname];
    }
    const found = ALL_NAV_ITEMS.find((it) => (it.match ? it.match(pathname) : it.to === pathname));
    return found ? { name: found.name, sub: found.sub } : { name: "系統總覽", sub: "DASHBOARD" };
  }, [pathname]);

  const effectiveCollapsed = collapsed;
  const effectiveWidth = isMobile ? 0 : effectiveCollapsed ? FOLDED_SIDEBAR_WIDTH : sidebarWidth;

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
      const rawTarget = startW + (moveEvent.clientX - startX);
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
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
        const target = e.target as HTMLElement | null;
        if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)) {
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

  const isItemActive = (item: NavigationItem) =>
    item.match ? item.match(pathname) : pathname === item.to;

  return (
    <div className="min-h-[100dvh] overflow-x-clip bg-background text-foreground antialiased selection:bg-primary/20 selection:text-primary">
      {/* 桌機左側 7777 雙語＋Icon 精密側邊欄 */}
      {!isMobile && (
        <aside
          style={{ width: effectiveWidth }}
          className={cn(
            "fixed inset-y-0 left-0 z-30 flex flex-col border-r border-sidebar-border bg-sidebar select-none",
            !isResizing && "transition-[width] duration-200",
          )}
        >
          {/* 可拖曳寬度分隔條 */}
          <div
            className="sidebar-resizer absolute top-0 -right-[5px] bottom-0 z-40 flex w-[10px] cursor-col-resize items-center justify-center touch-none group"
            onPointerDown={handleResizerPointerDown}
            onDoubleClick={() => {
              collapsedRef.current = false;
              resetSidebarWidth();
            }}
            title={effectiveCollapsed ? "雙擊或向右拖移展開側邊欄" : "拖移調整寬度 · 雙擊重設"}
            role="separator"
            aria-orientation="vertical"
          >
            <div
              className={cn(
                "pointer-events-none absolute inset-y-0 left-[4px] w-[2px] transition-colors",
                isResizing ? "bg-primary" : "bg-transparent group-hover:bg-primary/60",
              )}
            />
          </div>

          {/* 頂部 Logo 區 */}
          <div
            className={cn(
              "flex h-12 shrink-0 items-center border-b border-sidebar-border/70",
              effectiveCollapsed ? "justify-center px-0" : "justify-between px-3",
            )}
          >
            <Link
              to="/"
              className={cn("flex items-center min-w-0", effectiveCollapsed ? "justify-center" : "gap-2.5")}
              title="CatOS Quant OS"
            >
              <span className="grid size-7 shrink-0 place-items-center rounded-md bg-primary text-primary-foreground shadow-xs">
                <Cat className="size-4" strokeWidth={2.1} />
              </span>
              {!effectiveCollapsed && (
                <div className="flex items-baseline gap-1.5 min-w-0">
                  <span className="text-base font-semibold tracking-tight text-foreground">
                    catOS<span className="text-primary">.</span>
                  </span>
                  <span className="font-mono text-t1 text-muted-foreground/70">v{pkg.version}</span>
                </div>
              )}
            </Link>
            {!effectiveCollapsed && (
              <button
                type="button"
                onClick={toggleCollapsed}
                title="收合側邊欄 (Ctrl+B)"
                aria-label="收合側邊欄"
                className="grid size-7 place-items-center rounded-md text-muted-foreground hover:bg-white/[0.06] hover:text-foreground transition-colors cursor-pointer"
              >
                <PanelLeftClose className="size-4" />
              </button>
            )}
          </div>

          {/* 單層直達雙語＋Icon 導覽列 */}
          <nav
            aria-label="Main navigation"
            className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-2 py-2 space-y-2.5 [overscroll-behavior:contain] [-webkit-overflow-scrolling:touch]"
          >
            {visibleGroups.map((group) => (
              <div key={group.key} className="space-y-0.5">
                {!effectiveCollapsed && (
                  <p className="mb-1 px-2.5 pt-1 font-mono text-t1 font-semibold uppercase tracking-wider text-muted-foreground/55 truncate">
                    {group.titleMono}
                  </p>
                )}
                <div className="space-y-0.5">
                  {group.items.map((item) => {
                    const Icon = item.icon;
                    const active = isItemActive(item);
                    return (
                      <Link
                        key={item.to}
                        to={item.to}
                        title={`${item.name} · ${item.sub}`}
                        className={cn(
                          "group relative transition-colors border",
                          effectiveCollapsed
                            ? "mx-auto my-0.5 flex size-10 items-center justify-center rounded-md"
                            : "flex min-h-[42px] items-center gap-2.5 rounded-md px-2.5 py-1.5",
                          active
                            ? "border-primary/45 bg-primary/12 text-foreground shadow-xs"
                            : "border-transparent text-muted-foreground hover:bg-white/[0.04] hover:text-foreground",
                        )}
                      >
                        <span className="relative flex size-5 shrink-0 items-center justify-center">
                          <Icon
                            className={cn(
                              "size-4 shrink-0 transition-colors",
                              active ? "text-primary" : "text-muted-foreground group-hover:text-foreground",
                            )}
                            strokeWidth={1.8}
                          />
                        </span>
                        {!effectiveCollapsed && (
                          <div className="flex min-w-0 flex-1 flex-col leading-tight">
                            <span
                              className={cn(
                                "truncate text-t3 tracking-wide",
                                active ? "font-semibold text-primary" : "font-medium text-foreground/90",
                              )}
                            >
                              {isZh ? item.name : item.sub}
                            </span>
                            <span className="mt-0.5 truncate font-mono text-t1 font-medium uppercase tracking-wider text-muted-foreground/75">
                              {isZh ? item.sub : item.name}
                            </span>
                          </div>
                        )}
                      </Link>
                    );
                  })}
                </div>
              </div>
            ))}
          </nav>

          {/* 側欄底部個人檔案條 */}
          <div className="shrink-0 border-t border-sidebar-border/70 p-2">
            {effectiveCollapsed ? (
              <button
                type="button"
                onClick={toggleCollapsed}
                title="展開側邊欄 (Ctrl+B)"
                aria-label="展開側邊欄"
                className="mx-auto grid size-9 place-items-center rounded-md border border-transparent text-muted-foreground hover:border-border hover:bg-white/[0.05] hover:text-foreground transition-colors cursor-pointer"
              >
                <PanelLeftOpen className="size-4" />
              </button>
            ) : (
              <button
                type="button"
                onClick={() => setProfileModalOpen(true)}
                className="flex w-full items-center gap-2.5 rounded-md border border-transparent px-2 py-1.5 text-left transition-colors hover:border-border hover:bg-white/[0.04] cursor-pointer"
              >
                <CatAvatar avatarId={avatarId} customUrl={customAvatarUrl} size="sm" />
                <div className="min-w-0 flex-1 leading-tight">
                  <div className="truncate text-t3 font-semibold text-foreground">{displayName || "CatOS"}</div>
                  <div className="truncate font-mono text-t1 uppercase tracking-wider text-muted-foreground">
                    {traderBadge || "QUANT OS"}
                  </div>
                </div>
              </button>
            )}
          </div>
        </aside>
      )}

      {/* 右側主區 */}
      <div
        style={{ paddingLeft: effectiveWidth }}
        className={cn("min-w-0 flex min-h-[100dvh] flex-col", !isResizing && "transition-[padding-left] duration-200")}
      >
        {/* 精簡作業系統頂列（無 ModeSelector、無精簡/多窗藥丸） */}
        <header className="sticky top-0 z-40 flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border bg-background/95 px-3 backdrop-blur lg:px-5">
          <div className="flex items-center gap-2 min-w-0">
            {isMobile && (
              <Link to="/" className="grid size-7 shrink-0 place-items-center rounded-md bg-primary text-primary-foreground">
                <Cat className="size-4" strokeWidth={2.1} />
              </Link>
            )}
            <div className="flex items-center gap-1.5 min-w-0">
              <span className="hidden sm:inline font-mono text-t1 uppercase tracking-wider text-muted-foreground/60">
                CATOS /
              </span>
              <span className="truncate text-t4 font-semibold text-foreground">{currentMeta.name}</span>
              <span className="hidden lg:inline font-mono text-t1 uppercase tracking-wider text-muted-foreground/70">
                {currentMeta.sub}
              </span>
            </div>
          </div>

          {/* 中央快捷搜尋條（7777 微圓角風格） */}
          <button
            type="button"
            onClick={openCommandPalette}
            className="hidden md:flex h-8 w-56 lg:w-72 items-center justify-between gap-2 rounded-md border border-border bg-surface px-2.5 text-t2 text-muted-foreground hover:border-primary/45 hover:text-foreground transition-colors cursor-pointer"
          >
            <span className="flex items-center gap-1.5 truncate">
              <Search className="size-3.5 shrink-0" />
              <span className="truncate">{isZh ? "搜尋模組、策略、幣種…" : "Search modules, strategies..."}</span>
            </span>
            <kbd className="rounded border border-border bg-background px-1.5 py-0.5 font-mono text-t1 text-muted-foreground">
              Ctrl K
            </kbd>
          </button>

          {/* 右側：唯讀環境遙測 + 使用者自訂釘選 + 多窗工具 + 控制中心/通知/帳號 */}
          <div className="flex items-center gap-1.5 shrink-0">
            <Link
              to="/account"
              title="檢視 OKX 模擬盤帳戶與每日排程狀態（實盤維持程式層硬鎖）"
              className="hidden sm:inline-flex h-8 items-center gap-2 rounded-md border border-border bg-surface px-2.5 font-mono text-t1 text-foreground/90 hover:border-primary/45 transition-colors"
            >
              <span className="size-1.5 rounded-xs bg-ok shrink-0" />
              <span>OKX DEMO</span>
              <span className="text-border">|</span>
              <span className="inline-flex items-center gap-1 text-muted-foreground">
                <Lock className="size-3" />
                LIVE
              </span>
            </Link>

            {/* 使用者在 CatOS 控制中心主動釘選的頂列快捷 */}
            {pinnedTopControls.length > 0 && (
              <div className="hidden lg:flex items-center gap-1 border-l border-border/80 pl-1.5">
                {pinnedTopControls.includes("refresh") && (
                  <button
                    type="button"
                    disabled={pinRefreshBusy}
                    title="刷新 OKX 模擬盤帳戶快照"
                    onClick={async () => {
                      setPinRefreshBusy(true);
                      try {
                        await instancesApi.refreshAccount();
                        toast.success("已更新帳戶快照");
                      } catch (e) {
                        toast.error((e as Error).message);
                      } finally {
                        setPinRefreshBusy(false);
                      }
                    }}
                    className="grid size-8 place-items-center rounded-md border border-border bg-surface text-muted-foreground hover:border-primary/45 hover:text-foreground cursor-pointer disabled:opacity-50"
                  >
                    <RefreshCw className={cn("size-3.5", pinRefreshBusy && "animate-spin")} />
                  </button>
                )}
                {pinnedTopControls.includes("layout") && (
                  <button
                    type="button"
                    title={overviewLayout === "focus" ? "切換至多窗工作台" : "切換至流式聚焦桌面"}
                    onClick={() => setOverviewLayout(overviewLayout === "focus" ? "workspace" : "focus")}
                    className="grid size-8 place-items-center rounded-md border border-border bg-surface text-muted-foreground hover:border-primary/45 hover:text-primary cursor-pointer"
                  >
                    {overviewLayout === "focus" ? <LayoutGrid className="size-3.5" /> : <Sparkles className="size-3.5" />}
                  </button>
                )}
                {pinnedTopControls.includes("showcase") && (
                  <button
                    type="button"
                    title="切換介面預覽假資料模式"
                    onClick={toggleShowcase}
                    className={cn(
                      "grid size-8 place-items-center rounded-md border cursor-pointer transition-colors",
                      showcaseEnabled
                        ? "border-primary/50 bg-primary/15 text-primary"
                        : "border-border bg-surface text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <FlaskConical className="size-3.5" />
                  </button>
                )}
              </div>
            )}

            {dashboardTools && (
              <div className="hidden md:flex items-center gap-1.5 border-l border-border/80 pl-1.5">
                {dashboardTools}
              </div>
            )}

            <div className="flex items-center gap-1 border-l border-border/80 pl-1.5">
              <ControlCenterPopover />
              <NotificationsPopover />
              <AccountMenu />
            </div>
          </div>
        </header>

        {/* 展示預覽模式橫幅（僅使用者手動打開預覽假資料時顯示） */}
        {showcaseEnabled && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-primary/35 bg-primary/10 px-4 py-1.5 text-t2 text-foreground">
            <span className="font-mono">
              介面預覽假資料模式啟用中（不影響本機帳本與 OKX 模擬盤）
            </span>
            <button
              type="button"
              onClick={() => setShowcaseEnabled(false)}
              className="rounded border border-primary/50 bg-primary/15 px-2 py-0.5 font-mono text-t1 font-semibold text-primary hover:bg-primary/25 cursor-pointer"
            >
              切回本機真實帳本
            </button>
          </div>
        )}

        {/* 頁面主內容 */}
        <main
          className={cn(
            "min-w-0 flex-1 px-3 py-3 lg:px-5 lg:py-4",
            isMobile ? "pb-20" : showStatusBar && "pb-10",
          )}
        >
          {children}
        </main>

        {/* 桌機底部 26px OS 狀態列 */}
        {!isMobile && <OsStatusBar leftOffset={effectiveWidth} />}
      </div>

      {/* 手機端底部 4+1 導覽列 */}
      {isMobile && (
        <>
          <nav
            aria-label="Mobile navigation"
            className="fixed inset-x-0 bottom-0 z-40 grid h-14 grid-cols-5 border-t border-border bg-sidebar/98 backdrop-blur"
          >
            {MOBILE_PRIMARY_TABS.map((tab) => {
              const Icon = tab.icon;
              const active = pathname === tab.to || (tab.to === "/strategies" && pathname.startsWith("/strategy/"));
              return (
                <Link
                  key={tab.to}
                  to={tab.to}
                  className={cn(
                    "flex min-h-[44px] flex-col items-center justify-center gap-0.5 text-t1 transition-colors",
                    active ? "text-primary font-semibold" : "text-muted-foreground",
                  )}
                >
                  <Icon className="size-4" />
                  <span>{isZh ? tab.labelZh : tab.labelEn}</span>
                </Link>
              );
            })}
            <button
              type="button"
              onClick={() => setMobileMoreOpen(true)}
              className={cn(
                "flex min-h-[44px] flex-col items-center justify-center gap-0.5 text-t1 transition-colors cursor-pointer",
                mobileMoreOpen ? "text-primary font-semibold" : "text-muted-foreground",
              )}
            >
              <MoreHorizontal className="size-4" />
              <span>{isZh ? "更多" : "More"}</span>
            </button>
          </nav>

          {/* 手機端全部模組抽屜 */}
          {mobileMoreOpen && (
            <div className="fixed inset-0 z-50 flex flex-col bg-background/98 backdrop-blur">
              <div className="flex h-12 shrink-0 items-center justify-between border-b border-border px-4">
                <span className="font-mono text-t3 font-semibold uppercase tracking-wider text-foreground">
                  CATOS · 全部模組
                </span>
                <button
                  type="button"
                  onClick={() => setMobileMoreOpen(false)}
                  aria-label="關閉選單"
                  className="grid size-9 place-items-center rounded-md border border-border bg-surface text-foreground"
                >
                  <X className="size-4" />
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto p-3 space-y-4 [overscroll-behavior:contain] [-webkit-overflow-scrolling:touch]">
                {visibleGroups.map((group) => (
                  <div key={group.key} className="space-y-1.5">
                    <div className="px-1 font-mono text-t1 font-semibold uppercase tracking-wider text-muted-foreground">
                      {group.titleMono} · {group.titleZh}
                    </div>
                    <div className="grid grid-cols-1 gap-1.5">
                      {group.items.map((item) => {
                        const Icon = item.icon;
                        const active = isItemActive(item);
                        return (
                          <Link
                            key={item.to}
                            to={item.to}
                            onClick={() => setMobileMoreOpen(false)}
                            className={cn(
                              "flex min-h-[46px] items-center justify-between rounded-md border px-3 py-2 transition-colors",
                              active
                                ? "border-primary/50 bg-primary/12 text-primary"
                                : "border-border/70 bg-surface text-foreground",
                            )}
                          >
                            <div className="flex items-center gap-2.5 min-w-0">
                              <Icon className="size-4 shrink-0" />
                              <div className="min-w-0 leading-tight">
                                <div className="truncate text-t3 font-semibold">{item.name}</div>
                                <div className="truncate font-mono text-t1 text-muted-foreground">{item.sub}</div>
                              </div>
                            </div>
                            <ChevronRight className="size-4 text-muted-foreground shrink-0" />
                          </Link>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}

      {/* 個人化作業系統設定彈窗 */}
      <PersonalOsModal isOpen={profileModalOpen} onClose={() => setProfileModalOpen(false)} />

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
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2.5 rounded-md border border-border bg-surface px-4 py-2.5 text-xs">
      <div className="flex items-center gap-2.5 min-w-0">
        <span className="shrink-0 rounded border border-primary/40 bg-primary/12 px-2 py-0.5 font-mono text-t1 font-semibold uppercase tracking-wider text-primary">
          {code}
        </span>
        <span className="truncate text-sm font-semibold text-foreground">{title}</span>
        {desc && <span className="hidden truncate text-t2 text-muted-foreground md:inline">· {desc}</span>}
      </div>
      {right && <div className="flex items-center gap-1.5 shrink-0">{right}</div>}
    </div>
  );
}

export function Panel({
  title,
  meta,
  className,
  children,
}: {
  title: ReactNode;
  meta?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={cn("panel flex min-w-0 flex-col overflow-hidden rounded-md", className)}>
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border/80 px-4 py-2.5">
        <div className="flex items-center gap-2">
          <h2 className="text-t4 font-semibold tracking-tight text-foreground">{title}</h2>
        </div>
        {meta}
      </header>
      <div className="min-w-0 flex-1 flex flex-col overflow-hidden p-3.5">{children}</div>
    </section>
  );
}

export { CardManagerDropdown };
