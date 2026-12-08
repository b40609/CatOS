import React, { useState, useRef } from "react";
import {
  CalendarDays,
  CandlestickChart,
  Cat,
  ChevronDown,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  History,
  Layers,
  LayoutDashboard,
  Radar,
  Repeat2,
  Settings,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Telescope,
  type LucideIcon,
} from "lucide-react";
import { useRouter } from "@/lib/router";
import {
  V2_SIDEBAR_COLLAPSE_THRESHOLD,
  V2_SIDEBAR_DEFAULT_WIDTH,
  V2_SIDEBAR_FOLDED_WIDTH,
  V2_SIDEBAR_MAX_WIDTH,
  V2_SIDEBAR_MIN_WIDTH,
  useV2WorkspaceStore,
} from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";

export interface V2NavItem {
  to: string;
  labelZh: string;
  labelEn: string;
  icon: LucideIcon;
}

export interface V2NavGroup {
  key: string;
  titleZh: string;
  titleEn: string;
  items: V2NavItem[];
}

export const V2_NAV_GROUPS: V2NavGroup[] = [
  {
    key: "execution",
    titleZh: "交易執行",
    titleEn: "Execution",
    items: [
      { to: "/performance", labelZh: "交易績效", labelEn: "Performance", icon: CalendarDays },
      { to: "/risk", labelZh: "帳戶風控系統", labelEn: "Risk Control", icon: ShieldCheck },
    ],
  },
  {
    key: "research",
    titleZh: "策略研發",
    titleEn: "Strategy R&D",
    items: [
      { to: "/strategies", labelZh: "策略中心", labelEn: "Strategies", icon: Layers },
      { to: "/backtest", labelZh: "歷史回測", labelEn: "Backtest", icon: History },
      { to: "/optimization", labelZh: "參數優化", labelEn: "Optimization", icon: Settings2 },
      { to: "/validation", labelZh: "滾動驗證", labelEn: "Validation", icon: Repeat2 },
    ],
  },
  {
    key: "market",
    titleZh: "行情看盤",
    titleEn: "Market Watch",
    items: [
      { to: "/pro-chart", labelZh: "專業圖表", labelEn: "Pro Chart", icon: CandlestickChart },
      { to: "/radar", labelZh: "行情雷達", labelEn: "Market Radar", icon: Radar },
      { to: "/intel-hub", labelZh: "即時市場情報", labelEn: "Live Intel", icon: Telescope },
    ],
  },
];

function isV2NavItemActive(itemTo: string, currentPath: string): boolean {
  if (currentPath === itemTo) return true;
  if (itemTo === "/performance" && currentPath === "/review") return true;
  if (itemTo === "/risk" && (currentPath === "/live" || currentPath === "/logs")) return true;
  if (
    itemTo === "/strategies" &&
    (currentPath === "/demo-bot" || currentPath === "/bots" || currentPath.startsWith("/strategy/"))
  ) {
    return true;
  }
  if (itemTo === "/radar" && currentPath === "/markets") return true;
  if (
    itemTo === "/intel-hub" &&
    (currentPath === "/macro" || currentPath === "/derivatives" || currentPath === "/us-stocks")
  ) {
    return true;
  }
  return false;
}

/**
 * 需求 2：可收合、自由調整寬度、點兩下回預設寬度(240px)、清晰分頁分類的左側邊欄
 */
export function V2Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { path, navigate } = useRouter();
  const collapsed = useV2WorkspaceStore((s) => s.sidebarCollapsed);
  const width = useV2WorkspaceStore((s) => s.sidebarWidth);
  const openGroups = useV2WorkspaceStore((s) => s.openGroups);
  const setCollapsed = useV2WorkspaceStore((s) => s.setSidebarCollapsed);
  const toggleCollapsed = useV2WorkspaceStore((s) => s.toggleSidebarCollapsed);
  const setWidth = useV2WorkspaceStore((s) => s.setSidebarWidth);
  const resetWidth = useV2WorkspaceStore((s) => s.resetSidebarWidth);
  const toggleGroup = useV2WorkspaceStore((s) => s.toggleGroup);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);

  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const [resizing, setResizing] = useState(false);
  const dragStartRef = useRef<{ x: number; startW: number; wasCollapsed: boolean } | null>(null);

  const onResizerPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setResizing(true);
    dragStartRef.current = {
      x: e.clientX,
      startW: collapsed ? V2_SIDEBAR_FOLDED_WIDTH : width,
      wasCollapsed: collapsed,
    };
  };

  const onResizerPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!resizing || !dragStartRef.current) return;
    const rawW = dragStartRef.current.startW + (e.clientX - dragStartRef.current.x);
    if (rawW < V2_SIDEBAR_COLLAPSE_THRESHOLD) {
      if (!collapsed) setCollapsed(true);
      return;
    }
    if (collapsed) setCollapsed(false);
    setWidth(Math.max(V2_SIDEBAR_MIN_WIDTH, Math.min(V2_SIDEBAR_MAX_WIDTH, rawW)));
  };

  const onResizerPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!resizing) return;
    setResizing(false);
    dragStartRef.current = null;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {}
  };

  const handleNav = (to: string) => {
    navigate(to);
    onNavigate?.();
  };

  const currentWidth = collapsed ? V2_SIDEBAR_FOLDED_WIDTH : width;

  return (
    <aside
      aria-label={isZh ? "主導覽側邊欄" : "Primary Sidebar"}
      className="relative flex h-full shrink-0 flex-col select-none"
      style={{
        width: `${currentWidth}px`,
        background: "var(--v2-sidebar)",
        borderRight: "1px solid var(--v2-border)",
        transition: resizing ? "none" : "width 180ms cubic-bezier(0.22, 1, 0.36, 1)",
      }}
    >
      {/* 右緣拖曳調整寬度手把（拖曳自由調寬；點兩下直接回預設 240px） */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="調整側邊欄寬度（點兩下回預設尺寸）"
        title={isZh ? `拖曳調整寬度 · 點兩下回預設 (${V2_SIDEBAR_DEFAULT_WIDTH}px)` : `Drag to resize · Double-click to reset (${V2_SIDEBAR_DEFAULT_WIDTH}px)`}
        onPointerDown={onResizerPointerDown}
        onPointerMove={onResizerPointerMove}
        onPointerUp={onResizerPointerUp}
        onPointerCancel={onResizerPointerUp}
        onDoubleClick={resetWidth}
        className="group absolute top-0 -right-[4px] bottom-0 z-30 w-[8px] cursor-col-resize touch-none"
      >
        <div
          className="absolute inset-y-0 left-[3px] w-[2px] transition-colors"
          style={{
            background: resizing ? "var(--v2-accent)" : undefined,
          }}
        />
        <div className="absolute inset-y-0 left-[3px] w-[2px] bg-transparent group-hover:bg-primary/65 transition-colors" />
      </div>

      {/* 頂部品牌 + 收合鍵 */}
      <div
        className="flex h-13 shrink-0 items-center justify-between px-3"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <button
          type="button"
          onClick={() => handleNav("/")}
          className="flex items-center gap-2.5 min-w-0 cursor-pointer"
          title="CatOS 帳戶總覽"
        >
          <span
            className="grid size-7 shrink-0 place-items-center rounded-md"
            style={{
              background: "var(--v2-accent-soft)",
              border: "1px solid var(--v2-accent-ring)",
              color: "var(--v2-accent)",
            }}
          >
            <Cat className="size-4" strokeWidth={2} />
          </span>
          {!collapsed && (
            <span className="v2-display text-sm font-semibold tracking-tight text-foreground truncate">
              CatOS
            </span>
          )}
        </button>

        {!collapsed && (
          <button
            type="button"
            onClick={toggleCollapsed}
            title={isZh ? "收合側邊欄" : "Collapse sidebar"}
            aria-label={isZh ? "收合側邊欄" : "Collapse sidebar"}
            className="grid size-7 shrink-0 place-items-center rounded text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
          >
            <ChevronsLeft className="size-4" />
          </button>
        )}
      </div>

      {/* 導覽區 */}
      <nav className="v2-scroll flex-1 min-h-0 overflow-y-auto overflow-x-hidden px-2 py-2.5 space-y-3">
        {/* 總覽單獨置頂 */}
        <button
          type="button"
          onClick={() => handleNav("/")}
          title={collapsed ? (isZh ? "帳戶總覽" : "Overview") : undefined}
          className="flex h-9 w-full items-center gap-2.5 rounded-md px-2.5 text-t3 transition-colors cursor-pointer"
          style={{
            justifyContent: collapsed ? "center" : "flex-start",
            background: path === "/" ? "var(--v2-accent-soft)" : "transparent",
            color: path === "/" ? "var(--v2-fg)" : "var(--v2-muted)",
            border: path === "/" ? "1px solid var(--v2-accent-ring)" : "1px solid transparent",
            fontWeight: path === "/" ? 600 : 500,
          }}
        >
          <LayoutDashboard
            className="size-4 shrink-0"
            style={{ color: path === "/" ? "var(--v2-accent)" : undefined }}
          />
          {!collapsed && <span className="truncate">{isZh ? "帳戶總覽" : "Overview"}</span>}
        </button>

        {/* 分頁分類群組 */}
        {V2_NAV_GROUPS.map((group) => {
          const isOpen = Boolean(openGroups[group.key]);
          return (
            <div key={group.key} className="space-y-0.5">
              {!collapsed ? (
                <button
                  type="button"
                  onClick={() => toggleGroup(group.key)}
                  aria-expanded={isOpen}
                  className="flex h-7 w-full items-center justify-between px-2 text-t1 font-medium text-muted-foreground/85 hover:text-foreground transition-colors cursor-pointer"
                >
                  <span className="truncate tracking-wide">
                    {isZh ? group.titleZh : group.titleEn}
                  </span>
                  {isOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
                </button>
              ) : (
                <div className="my-1.5 mx-2" style={{ borderTop: "1px solid var(--v2-border)" }} />
              )}

              {(collapsed || isOpen) && (
                <div className="space-y-0.5">
                  {group.items.map((item) => {
                    const Icon = item.icon;
                    const active = isV2NavItemActive(item.to, path);
                    return (
                      <button
                        key={item.to}
                        type="button"
                        onClick={() => handleNav(item.to)}
                        title={collapsed ? (isZh ? item.labelZh : item.labelEn) : undefined}
                        className="flex h-8.5 w-full items-center gap-2.5 rounded-md px-2.5 text-t3 transition-colors cursor-pointer"
                        style={{
                          justifyContent: collapsed ? "center" : "flex-start",
                          background: active ? "rgba(244, 236, 220, 0.08)" : "transparent",
                          color: active ? "var(--v2-fg)" : "var(--v2-muted)",
                          fontWeight: active ? 600 : 400,
                        }}
                      >
                        <Icon
                          className="size-4 shrink-0"
                          strokeWidth={active ? 2 : 1.7}
                          style={{ color: active ? "var(--v2-accent)" : undefined }}
                        />
                        {!collapsed && (
                          <span className="min-w-0 flex-1 truncate text-left">
                            {isZh ? item.labelZh : item.labelEn}
                          </span>
                        )}
                        {!collapsed && active && (
                          <span className="size-1.5 rounded-full shrink-0" style={{ background: "var(--v2-accent)" }} />
                        )}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </nav>

      {/* 底部：展開鈕（收合時）＋ 系統設定 ＋ 外觀個人化抽屜 */}
      <div
        className="shrink-0 p-2 space-y-1"
        style={{ borderTop: "1px solid var(--v2-border)" }}
      >
        {collapsed && (
          <button
            type="button"
            onClick={toggleCollapsed}
            title={isZh ? "展開側邊欄" : "Expand sidebar"}
            aria-label={isZh ? "展開側邊欄" : "Expand sidebar"}
            className="flex h-8.5 w-full items-center justify-center rounded-md text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
          >
            <ChevronsRight className="size-4" />
          </button>
        )}

        <button
          type="button"
          onClick={() => handleNav("/settings")}
          title={collapsed ? (isZh ? "系統設定" : "Settings") : undefined}
          className="flex h-9 w-full items-center gap-2.5 rounded-md px-2.5 text-t3 transition-colors cursor-pointer"
          style={{
            justifyContent: collapsed ? "center" : "flex-start",
            background: path === "/settings" ? "rgba(244, 236, 220, 0.08)" : "transparent",
            color: path === "/settings" ? "var(--v2-fg)" : "var(--v2-muted)",
            fontWeight: path === "/settings" ? 600 : 400,
          }}
        >
          <Settings
            className="size-4 shrink-0"
            style={{ color: path === "/settings" ? "var(--v2-accent)" : undefined }}
          />
          {!collapsed && <span className="truncate">{isZh ? "系統設定" : "Settings"}</span>}
        </button>

        <button
          type="button"
          onClick={() => setPersonalizationOpen(true)}
          title={collapsed ? (isZh ? "外觀個人化" : "Appearance") : undefined}
          className="flex h-9 w-full items-center gap-2.5 rounded-md px-2.5 text-t3 text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
          style={{ justifyContent: collapsed ? "center" : "flex-start" }}
        >
          <SlidersHorizontal className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
          {!collapsed && <span className="truncate">{isZh ? "外觀個人化" : "Appearance"}</span>}
        </button>
      </div>
    </aside>
  );
}
