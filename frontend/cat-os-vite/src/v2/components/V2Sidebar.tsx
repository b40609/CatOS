import React, { useState, useRef } from "react";
import {
  CalendarDays,
  CandlestickChart,
  Cat,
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
  Telescope,
  type LucideIcon,
} from "lucide-react";
import { isPrimaryMousePress, useRouter } from "@/lib/router";
import { prefetchRoute } from "@/lib/route-prefetch";
import { notifySidebarAnimating, setSidebarDragging } from "@/lib/sidebar-motion";
import {
  V2_SIDEBAR_COLLAPSE_THRESHOLD,
  V2_SIDEBAR_DEFAULT_WIDTH,
  V2_SIDEBAR_FOLDED_WIDTH,
  V2_SIDEBAR_MAX_WIDTH,
  V2_SIDEBAR_MIN_WIDTH,
  useV2WorkspaceStore,
} from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { V2Tooltip } from "./V2Tooltip";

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
    (currentPath === "/intel-v2" ||
      currentPath.startsWith("/intel-v2/") ||
      currentPath === "/macro" ||
      currentPath === "/derivatives" ||
      currentPath === "/us-stocks")
  ) {
    return true;
  }
  return false;
}

/**
 * Swiss Noir 現代終端側邊欄（A1 無縫純黑 / A2 圓角浮島卡片雙模式即時切換）
 * - 全項目統一無框中性微亮選中態（前導圖標單一點亮輔色）、9 子項常駐直覺分組
 * - 完整保留收合、拖曳調寬、雙擊重設、V2Tooltip 與單一「設定中心」入口
 */
export function V2Sidebar({
  onNavigate,
  inDrawer = false,
}: {
  onNavigate?: () => void;
  inDrawer?: boolean;
}) {
  const { path, navigate } = useRouter();
  const collapsed = useV2WorkspaceStore((s) => s.sidebarCollapsed);
  const width = useV2WorkspaceStore((s) => s.sidebarWidth);
  const settingsModalOpen = useV2WorkspaceStore((s) => s.settingsModalOpen);
  const setCollapsed = useV2WorkspaceStore((s) => s.setSidebarCollapsed);
  const toggleCollapsedRaw = useV2WorkspaceStore((s) => s.toggleSidebarCollapsed);
  const toggleCollapsed = () => {
    notifySidebarAnimating();
    toggleCollapsedRaw();
  };
  const setWidth = useV2WorkspaceStore((s) => s.setSidebarWidth);
  const resetWidth = useV2WorkspaceStore((s) => s.resetSidebarWidth);
  const openSettingsModal = useV2WorkspaceStore((s) => s.openSettingsModal);

  const lang = useV2ThemeStore((s) => s.config.language);
  const sidebarStyle = useV2ThemeStore((s) => s.config.sidebarStyle);
  const isZh = lang !== "en";
  const isFloating = !inDrawer && sidebarStyle === "floating";
  const isCompact = collapsed && !inDrawer;

  const [resizing, setResizing] = useState(false);
  const dragStartRef = useRef<{ x: number; startW: number; wasCollapsed: boolean } | null>(null);

  const onResizerPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setResizing(true);
    setSidebarDragging(true);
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
    setSidebarDragging(false);
    dragStartRef.current = null;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {}
  };

  const handleNav = (to: string) => {
    navigate(to);
    onNavigate?.();
  };

  const handleOpenSettings = () => {
    openSettingsModal("connection");
    onNavigate?.();
  };

  const currentWidth = isCompact ? V2_SIDEBAR_FOLDED_WIDTH : width;
  const settingsActive = path === "/settings" || settingsModalOpen;

  const renderNavRow = (item: {
    key: string;
    to?: string;
    label: string;
    desc?: string;
    shortcut?: string;
    icon: LucideIcon;
    active: boolean;
    onClick: () => void;
    alwaysTooltip?: boolean;
  }) => {
    const Icon = item.icon;
    return (
      <V2Tooltip
        key={item.key}
        label={item.label}
        desc={item.desc}
        shortcut={item.shortcut}
        disabled={!isCompact && !item.alwaysTooltip}
        side="right"
      >
        <button
          type="button"
          onPointerEnter={item.to ? () => prefetchRoute(item.to!) : undefined}
          onFocus={item.to ? () => prefetchRoute(item.to!) : undefined}
          onPointerDown={(e) => {
            if (item.to) prefetchRoute(item.to);
            if (item.to && !item.active && isPrimaryMousePress(e)) {
              item.onClick();
            }
          }}
          onClick={item.onClick}
          aria-current={item.active ? "page" : undefined}
          className={`flex h-8.5 w-full items-center gap-2.5 rounded-[9px] px-2.5 text-t3 transition-colors cursor-pointer ${
            item.active
              ? "text-foreground font-medium"
              : "text-muted-foreground hover:text-foreground hover:bg-white/[0.045] font-normal"
          }`}
          style={{
            justifyContent: isCompact ? "center" : "flex-start",
            background: item.active ? "rgba(255, 255, 255, 0.085)" : undefined,
            boxShadow: item.active ? "inset 0 1px 0 rgba(255, 255, 255, 0.06)" : undefined,
          }}
        >
          <Icon
            className="size-4 shrink-0 transition-colors"
            strokeWidth={item.active ? 2 : 1.65}
            style={{ color: item.active ? "var(--v2-accent)" : undefined }}
          />
          {!isCompact && <span className="min-w-0 flex-1 truncate text-left">{item.label}</span>}
        </button>
      </V2Tooltip>
    );
  };

  return (
    <aside
      aria-label={isZh ? "主導覽側邊欄" : "Primary Sidebar"}
      data-sidebar-style={isFloating ? "floating" : "seamless"}
      className="relative flex h-full shrink-0 flex-col select-none overflow-hidden"
      style={{
        width: `${currentWidth}px`,
        background: isFloating ? "var(--v2-leaf-bg)" : "var(--v2-shell-sidebar-bg, var(--v2-bg))",
        borderTop: isFloating ? "1px solid var(--v2-leaf-border)" : "none",
        borderRight: isFloating
          ? "1px solid var(--v2-leaf-border)"
          : "1px solid rgba(255, 255, 255, 0.045)",
        borderBottom: isFloating ? "1px solid var(--v2-leaf-border)" : "none",
        borderLeft: isFloating ? "1px solid var(--v2-leaf-border)" : "none",
        borderRadius: isFloating ? "var(--v2-radius, 12px)" : "0px",
        boxShadow: isFloating ? "var(--v2-leaf-shadow, none)" : "none",
        WebkitBackdropFilter: isFloating
          ? "var(--v2-leaf-blur, none)"
          : "var(--v2-shell-chrome-blur, none)",
        backdropFilter: isFloating
          ? "var(--v2-leaf-blur, none)"
          : "var(--v2-shell-chrome-blur, none)",
        transition: resizing
          ? "none"
          : "width 180ms cubic-bezier(0.22, 1, 0.36, 1), background-color 160ms ease, border-color 160ms ease",
      }}
    >
      {/* 右緣寬度手把 */}
      {!inDrawer && (
        <V2Tooltip label={`拖曳調整寬度 · 雙擊重設 (${V2_SIDEBAR_DEFAULT_WIDTH}px)`} side="right">
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="調整側邊欄寬度"
            onPointerDown={onResizerPointerDown}
            onPointerMove={onResizerPointerMove}
            onPointerUp={onResizerPointerUp}
            onPointerCancel={onResizerPointerUp}
            onDoubleClick={resetWidth}
            className="group absolute top-2 -right-[4px] bottom-2 z-30 w-[8px] cursor-col-resize touch-none"
          >
            <div
              className="absolute inset-y-0 left-[3px] w-[2px] rounded-full transition-colors"
              style={{ background: resizing ? "var(--v2-accent)" : undefined }}
            />
            <div className="absolute inset-y-0 left-[3px] w-[2px] rounded-full bg-transparent group-hover:bg-primary/55 transition-colors" />
          </div>
        </V2Tooltip>
      )}

      {/* 頂部品牌區（與右側頂欄 h-12 齊高，取消老派十字切線與亮金重框） */}
      <div
        className={`flex h-12 shrink-0 items-center ${
          isCompact ? "justify-center px-2" : "justify-between px-3"
        }`}
      >
        <V2Tooltip label="CatOS 帳戶總覽" disabled={!isCompact} side="right">
          <button
            type="button"
            onClick={() => handleNav("/")}
            className="flex items-center gap-2.5 min-w-0 cursor-pointer group"
          >
            <span
              className="grid size-7 shrink-0 place-items-center rounded-[8px] transition-colors group-hover:border-white/20"
              style={{
                background: "rgba(255, 255, 255, 0.04)",
                border: "1px solid rgba(255, 255, 255, 0.09)",
                color: "var(--v2-fg)",
              }}
            >
              <Cat className="size-3.5" strokeWidth={1.9} />
            </span>
            {!isCompact && (
              <span className="v2-display text-t4 font-semibold tracking-tight text-foreground truncate">
                CatOS
              </span>
            )}
          </button>
        </V2Tooltip>

        {!isCompact && !inDrawer && (
          <V2Tooltip label={isZh ? "收合側邊欄" : "Collapse sidebar"} shortcut="Ctrl+B" side="right">
            <button
              type="button"
              onClick={toggleCollapsed}
              aria-label={isZh ? "收合側邊欄" : "Collapse sidebar"}
              className="grid size-7 shrink-0 place-items-center rounded-[8px] text-muted-foreground/75 v2-icon-hover transition-colors cursor-pointer"
            >
              <ChevronsLeft className="size-4" />
            </button>
          </V2Tooltip>
        )}
      </div>

      {/* 導覽區：9 子項常駐直覺分組、零手風琴箭頭、全站統一選中態 */}
      <nav className="v2-scroll flex-1 min-h-0 overflow-y-auto overflow-x-hidden px-2 pt-1 pb-3">
        {renderNavRow({
          key: "/",
          to: "/",
          label: isZh ? "帳戶總覽" : "Overview",
          icon: LayoutDashboard,
          active: path === "/",
          onClick: () => handleNav("/"),
        })}

        {V2_NAV_GROUPS.map((group) => (
          <div
            key={group.key}
            className={isCompact ? "mt-2 pt-2 border-t border-white/[0.05] space-y-0.5" : "mt-4"}
          >
            {!isCompact && (
              <div className="px-2.5 pb-1 text-t1 font-medium tracking-wider text-muted-foreground/50 select-none">
                {isZh ? group.titleZh : group.titleEn}
              </div>
            )}
            <div className="space-y-0.5">
              {group.items.map((item) =>
                renderNavRow({
                  key: item.to,
                  to: item.to,
                  label: isZh ? item.labelZh : item.labelEn,
                  icon: item.icon,
                  active: isV2NavItemActive(item.to, path),
                  onClick: () => handleNav(item.to),
                })
              )}
            </div>
          </div>
        ))}
      </nav>

      {/* 底部：單一「設定中心」（與上方導覽 100% 同語彙，零重複亮金入口） */}
      <div
        className="shrink-0 p-2 space-y-0.5"
        style={{ borderTop: "1px solid rgba(255, 255, 255, 0.05)" }}
      >
        {isCompact && (
          <V2Tooltip label={isZh ? "展開側邊欄" : "Expand sidebar"} shortcut="Ctrl+B" side="right">
            <button
              type="button"
              onClick={toggleCollapsed}
              aria-label={isZh ? "展開側邊欄" : "Expand sidebar"}
              className="flex h-8.5 w-full items-center justify-center rounded-[9px] text-muted-foreground/75 v2-icon-hover transition-colors cursor-pointer"
            >
              <ChevronsRight className="size-4" />
            </button>
          </V2Tooltip>
        )}

        {renderNavRow({
          key: "__settings__",
          label: isZh ? "設定中心" : "Settings",
          desc: isZh ? "連線環境 · 風控基準 · 守護排程 · MCP · 外觀" : "System, risk, watchdogs, MCP & look",
          shortcut: "Ctrl+,",
          icon: Settings,
          active: settingsActive,
          onClick: handleOpenSettings,
          alwaysTooltip: true,
        })}
      </div>
    </aside>
  );
}
