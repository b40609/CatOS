import { Suspense, lazy, useEffect, useState, type ReactNode } from "react";
import {
  Bell,
  CandlestickChart,
  Layers,
  LayoutDashboard,
  LayoutGrid,
  Menu,
  Search,
  Settings,
  Telescope,
  X,
} from "lucide-react";
import { useRouter } from "@/lib/router";
import { createGoChordTracker } from "@/lib/keyboard-shortcuts";
import { notifySidebarAnimating } from "@/lib/sidebar-motion";
import { useIsMobile } from "@/hooks/use-mobile";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2Sidebar } from "./V2Sidebar";
import { ModeCapsule } from "./ModeCapsule";
import { useNotificationAlertBadge } from "@/v2/hooks/useNotificationAlertBadge";
import { V2IconButton, V2Tooltip } from "./V2Tooltip";

const LazyPersonalizationDrawer = lazy(() =>
  import("./PersonalizationDrawer").then((m) => ({ default: m.PersonalizationDrawer })),
);
const LazyV2NotificationCenter = lazy(() =>
  import("./V2NotificationCenter").then((m) => ({ default: m.V2NotificationCenter })),
);
const LazyV2CommandPalette = lazy(() =>
  import("./V2CommandPalette").then((m) => ({ default: m.V2CommandPalette })),
);

interface V2ShellProps {
  children: ReactNode;
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.tagName === "INPUT" ||
    target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT" ||
    target.isContentEditable
  );
}

export function V2Shell({ children }: V2ShellProps) {
  const { path, navigate } = useRouter();
  const isMobile = useIsMobile();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const mobileMenuPresence = usePresence(mobileMenuOpen, 180);

  const editMode = useV2WorkspaceStore((s) => s.editMode);
  const setEditMode = useV2WorkspaceStore((s) => s.setEditMode);
  const personalizationOpen = useV2WorkspaceStore((s) => s.personalizationOpen);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const settingsModalOpen = useV2WorkspaceStore((s) => s.settingsModalOpen);
  const setSettingsModalOpen = useV2WorkspaceStore((s) => s.setSettingsModalOpen);
  const openSettingsModal = useV2WorkspaceStore((s) => s.openSettingsModal);
  const notificationsOpen = useV2WorkspaceStore((s) => s.notificationsOpen);
  const setNotificationsOpen = useV2WorkspaceStore((s) => s.setNotificationsOpen);
  const commandPaletteOpen = useV2WorkspaceStore((s) => s.commandPaletteOpen);
  const setCommandPaletteOpen = useV2WorkspaceStore((s) => s.setCommandPaletteOpen);
  const toggleSidebarCollapsed = useV2WorkspaceStore((s) => s.toggleSidebarCollapsed);

  const [settingsEverOpened, setSettingsEverOpened] = useState(false);
  const [notifEverOpened, setNotifEverOpened] = useState(false);
  const [cmdEverOpened, setCmdEverOpened] = useState(false);
  useEffect(() => {
    if (settingsModalOpen || personalizationOpen) setSettingsEverOpened(true);
  }, [settingsModalOpen, personalizationOpen]);
  useEffect(() => {
    if (notificationsOpen) setNotifEverOpened(true);
  }, [notificationsOpen]);
  useEffect(() => {
    if (commandPaletteOpen) setCmdEverOpened(true);
  }, [commandPaletteOpen]);

  const alertBadge = useNotificationAlertBadge();
  const themeCfg = useV2ThemeStore((s) => s.config);
  const isZh = themeCfg.language !== "en";
  const isDashboard = path === "/";
  const isDesktopDashboard = isDashboard && !isMobile;
  const isFloatingSidebar = !isMobile && themeCfg.sidebarStyle === "floating";
  const settingsActive = settingsModalOpen || path === "/settings";
  const badgeCutoutShadow = "0 0 0 2px var(--v2-shell-topbar-bg, var(--v2-bg))";

  const notifTooltip = (() => {
    if (alertBadge.display.mode === "count") {
      if (alertBadge.scope === "critical") {
        return isZh
          ? `通知與告警（${alertBadge.display.count} 項致命告警）`
          : `Critical alerts (${alertBadge.display.count})`;
      }
      if (alertBadge.scope === "all" && alertBadge.intelCardCount > 0) {
        return isZh
          ? `通知與告警（告警 ${alertBadge.badgeCount} · 異動 ${alertBadge.intelCardCount}）`
          : `Alerts (${alertBadge.badgeCount}) · Signals (${alertBadge.intelCardCount})`;
      }
      return isZh
        ? `通知與告警（${alertBadge.display.count} 項待注意）`
        : `Alerts (${alertBadge.display.count})`;
    }
    if (alertBadge.display.mode === "dot") {
      return isZh
        ? `通知與告警（${alertBadge.warnCount} 項警告）`
        : `Warnings (${alertBadge.warnCount})`;
    }
    return isZh ? "通知與告警" : "Notifications & Alerts";
  })();

  // 切換頁時自動關閉手機側選單
  useEffect(() => {
    setMobileMenuOpen(false);
  }, [path]);

  // 全域 OS 鍵盤快捷鍵：Ctrl+K / / 命令面板、Ctrl+, 設定、Ctrl+B 側欄、G 雙鍵直達、Esc 逐層關閉
  useEffect(() => {
    const chordTracker = createGoChordTracker();
    const onKeyDown = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;

      if (mod && e.key.toLowerCase() === "k") {
        chordTracker.reset();
        e.preventDefault();
        const curr = useV2WorkspaceStore.getState().commandPaletteOpen;
        setCommandPaletteOpen(!curr);
        return;
      }

      if (mod && e.key === ",") {
        chordTracker.reset();
        e.preventDefault();
        const st = useV2WorkspaceStore.getState();
        if (st.settingsModalOpen) {
          setSettingsModalOpen(false);
        } else {
          openSettingsModal("connection");
        }
        return;
      }

      if (mod && e.key.toLowerCase() === "b") {
        chordTracker.reset();
        if (isEditableTarget(e.target)) return;
        e.preventDefault();
        notifySidebarAnimating();
        toggleSidebarCollapsed();
        return;
      }

      if (!mod && !e.altKey && e.key === "/" && !isEditableTarget(e.target)) {
        chordTracker.reset();
        e.preventDefault();
        setCommandPaletteOpen(true);
        return;
      }

      if (e.key === "Escape") {
        chordTracker.reset();
        const st = useV2WorkspaceStore.getState();
        if (st.commandPaletteOpen) {
          e.preventDefault();
          setCommandPaletteOpen(false);
        } else if (st.settingsModalOpen) {
          e.preventDefault();
          setSettingsModalOpen(false);
        } else if (st.personalizationOpen) {
          e.preventDefault();
          setPersonalizationOpen(false);
        } else if (st.notificationsOpen) {
          e.preventDefault();
          setNotificationsOpen(false);
        } else if (st.editMode) {
          e.preventDefault();
          setEditMode(false);
        } else if (mobileMenuOpen) {
          e.preventDefault();
          setMobileMenuOpen(false);
        }
        return;
      }

      const st = useV2WorkspaceStore.getState();
      const anyOverlayOpen =
        st.commandPaletteOpen ||
        st.settingsModalOpen ||
        st.personalizationOpen ||
        st.notificationsOpen ||
        mobileMenuOpen;
      const chordRoute = chordTracker.handleKeyDown(e, Date.now(), anyOverlayOpen);
      if (chordRoute) {
        e.preventDefault();
        navigate(chordRoute);
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    mobileMenuOpen,
    navigate,
    openSettingsModal,
    setCommandPaletteOpen,
    setEditMode,
    setNotificationsOpen,
    setPersonalizationOpen,
    setSettingsModalOpen,
    toggleSidebarCollapsed,
  ]);

  return (
    <div
      data-surface-material={themeCfg.material}
      className="v2-shell-root fixed inset-0 flex overflow-hidden"
      style={{ background: "var(--v2-bg)", color: "var(--v2-fg)" }}
    >
      {/* OS 環境桌布底層 */}
      {themeCfg.wallpaper === "silver-mist" && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-0 z-0 transition-opacity duration-300"
          style={{
            opacity: Math.max(0.18, Math.min(1, themeCfg.wallpaperOpacity / 36)),
            filter: themeCfg.wallpaperBlur > 0 ? `blur(${themeCfg.wallpaperBlur}px)` : undefined,
            background:
              "radial-gradient(ellipse 58% 50% at 16% 14%, rgba(226, 232, 240, 0.22), transparent 62%), radial-gradient(ellipse 52% 46% at 86% 20%, rgba(203, 213, 225, 0.16), transparent 60%), radial-gradient(ellipse 56% 48% at 54% 92%, rgba(241, 245, 249, 0.14), transparent 62%), linear-gradient(125deg, transparent 28%, rgba(255, 255, 255, 0.04) 48%, transparent 68%)",
          }}
        />
      )}
      {themeCfg.wallpaper === "ambient-aura" && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-0 z-0 transition-opacity duration-300"
          style={{
            opacity: Math.max(0.2, Math.min(1, themeCfg.wallpaperOpacity / 32)),
            filter: themeCfg.wallpaperBlur > 0 ? `blur(${themeCfg.wallpaperBlur}px)` : undefined,
            background:
              "radial-gradient(ellipse 60% 52% at 15% 14%, rgba(78, 146, 232, 0.26), transparent 62%), radial-gradient(ellipse 52% 46% at 86% 18%, rgba(218, 182, 114, 0.19), transparent 60%), radial-gradient(ellipse 54% 48% at 62% 92%, rgba(36, 204, 142, 0.17), transparent 62%)",
          }}
        />
      )}
      {themeCfg.wallpaper === "swiss-grid" && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-0 z-0"
          style={{
            opacity: themeCfg.wallpaperOpacity / 100,
            backgroundImage:
              "linear-gradient(rgba(244,236,220,0.09) 1px, transparent 1px), linear-gradient(90deg, rgba(244,236,220,0.09) 1px, transparent 1px)",
            backgroundSize: "32px 32px",
          }}
        />
      )}
      {themeCfg.wallpaper === "custom-image" && themeCfg.wallpaperUrl && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-0 z-0 bg-cover bg-center"
          style={{
            backgroundImage: `url(${themeCfg.wallpaperUrl})`,
            opacity: themeCfg.wallpaperOpacity / 100,
            filter: themeCfg.wallpaperBlur > 0 ? `blur(${themeCfg.wallpaperBlur}px)` : undefined,
          }}
        />
      )}

      {/* 桌機左側邊欄（A1 無縫純黑 / A2 6px 縫隙圓角浮島卡） */}
      {!isMobile && (
        <div
          className={`v2-sidebar-shell relative z-10 h-full shrink-0 ${
            isFloatingSidebar ? "p-1.5 pr-0" : ""
          }`}
        >
          <V2Sidebar />
        </div>
      )}

      {/* 手機側滑選單抽屜（含平滑進出場動畫） */}
      {isMobile && mobileMenuPresence.mounted && (
        <div className="fixed inset-0 z-50 flex">
          <div
            data-state={mobileMenuPresence.state}
            className="v2-backdrop absolute inset-0 bg-black/65"
            onClick={() => setMobileMenuOpen(false)}
          />
          <div
            data-state={mobileMenuPresence.state}
            className="v2-drawer-left-surface relative z-10 h-full"
          >
            <V2Sidebar inDrawer onNavigate={() => setMobileMenuOpen(false)} />
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              aria-label="關閉選單"
              className="absolute top-2.5 -right-11 grid size-9 place-items-center rounded-full bg-black/80 text-foreground"
              style={{ border: "1px solid var(--v2-border-strong)" }}
            >
              <X className="size-4" />
            </button>
          </div>
        </div>
      )}

      {/* 右側主區 */}
      <div className="relative z-10 flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* 極簡頂欄：與側欄頂部 h-12 齊高、全 9px 精密圓角、零老派十字切線 */}
        <header
          className={`v2-topbar flex h-12 shrink-0 items-center justify-between gap-2 ${
            isFloatingSidebar ? "px-2 sm:px-2.5 pt-1" : "px-3 sm:px-4"
          }`}
          style={{
            background: isFloatingSidebar
              ? "transparent"
              : "var(--v2-shell-topbar-bg, var(--v2-bg))",
            WebkitBackdropFilter: isFloatingSidebar ? "none" : "var(--v2-shell-chrome-blur, none)",
            backdropFilter: isFloatingSidebar ? "none" : "var(--v2-shell-chrome-blur, none)",
            borderBottom: isFloatingSidebar
              ? "1px solid transparent"
              : "1px solid rgba(255, 255, 255, 0.045)",
          }}
        >
          <div className="flex items-center gap-2 min-w-0">
            {isMobile && (
              <button
                type="button"
                onClick={() => setMobileMenuOpen(true)}
                aria-label="開啟導覽選單"
                className="grid size-8.5 shrink-0 place-items-center rounded-[9px] text-muted-foreground hover:text-foreground hover:bg-white/[0.06] transition-colors cursor-pointer"
              >
                <Menu className="size-5" />
              </button>
            )}
            <ModeCapsule />

            {!isMobile && (
              <V2Tooltip label="快速搜尋與指令" shortcut="Ctrl+K" side="bottom">
                <button
                  type="button"
                  onClick={() => setCommandPaletteOpen(true)}
                  aria-label="快速搜尋與指令"
                  className="hidden md:inline-flex h-8 w-48 lg:w-56 items-center gap-2 rounded-[9px] px-2.5 text-t2 text-muted-foreground transition-colors hover:text-foreground hover:bg-white/[0.055] cursor-pointer"
                  style={{
                    background: "rgba(255, 255, 255, 0.03)",
                    border: "1px solid rgba(255, 255, 255, 0.065)",
                  }}
                >
                  <Search className="size-3.5 shrink-0 opacity-75" />
                  <span className="flex-1 truncate text-left">
                    {isZh ? "搜尋頁面或指令…" : "Search…"}
                  </span>
                  <kbd
                    className="v2-num rounded-[5px] px-1.5 py-0.5 text-t1 text-muted-foreground"
                    style={{ background: "rgba(255, 255, 255, 0.065)" }}
                  >
                    Ctrl+K
                  </kbd>
                </button>
              </V2Tooltip>
            )}
          </div>

          <div className="flex items-center gap-1.5 shrink-0 pr-0.5">
            {isMobile && (
              <V2IconButton
                tooltip={isZh ? "搜尋指令" : "Command"}
                onClick={() => setCommandPaletteOpen(true)}
                className="v2-icon-hover touch-hit"
              >
                <Search className="size-4" />
              </V2IconButton>
            )}

            {/* 總覽專屬：桌機多窗版面與卡片（加上明確文字標籤，避免與全域設定混淆） */}
            {isDashboard && !isMobile && (
              <V2Tooltip
                label={isZh ? "總覽版面與卡片" : "Dashboard Layout"}
                desc={isZh ? "增減總覽卡片、切換預設佈局（與外觀主題獨立）" : "Toggle cards and layout presets"}
                shortcut="Alt+M"
                side="bottom"
              >
                <button
                  type="button"
                  data-layout-trigger
                  aria-expanded={editMode}
                  aria-label={isZh ? "總覽版面與卡片" : "Dashboard Layout"}
                  onClick={() => setEditMode(!editMode)}
                  className="inline-flex h-8 items-center gap-1.5 rounded-[9px] px-2.5 text-t2 font-medium transition-colors cursor-pointer"
                  style={{
                    background: editMode ? "rgba(255, 255, 255, 0.095)" : "rgba(255, 255, 255, 0.03)",
                    border: editMode ? "1px solid var(--v2-accent-ring)" : "1px solid rgba(255, 255, 255, 0.065)",
                    color: editMode ? "var(--v2-accent)" : "var(--v2-muted)",
                  }}
                >
                  <LayoutGrid className="size-3.5 shrink-0" />
                  <span>{isZh ? "版面" : "Layout"}</span>
                </button>
              </V2Tooltip>
            )}

            {/* 桌機頂欄單一設定中心入口（移至右上角與鈴鐺並排；手機由底欄第 5 槽承接避免雙入口與窄屏擁擠） */}
            {!isMobile && (
              <V2IconButton
                data-settings-trigger
                active={settingsActive}
                tooltip={isZh ? "設定中心" : "Settings"}
                tooltipDesc={
                  isZh
                    ? "連線環境 · 風控基準 · 守護排程與徽章 · MCP · 外觀"
                    : "System, risk, watchdogs, badges, MCP & look"
                }
                shortcut="Ctrl+,"
                onClick={() => {
                  if (settingsModalOpen) setSettingsModalOpen(false);
                  else openSettingsModal("connection");
                }}
                className="v2-icon-hover"
              >
                <Settings className="size-[18px]" strokeWidth={1.75} />
              </V2IconButton>
            )}

            {/* 系統告警與通知中心（預設僅對致命告警顯示紅底白字數字章、一般警告顯示琥珀微點，可於設定中心切換範圍） */}
            <V2IconButton
              data-notifications-trigger
              active={notificationsOpen}
              tooltip={notifTooltip}
              onClick={() => setNotificationsOpen(!notificationsOpen)}
              className="v2-icon-hover touch-hit"
            >
              <Bell className="size-[18px]" strokeWidth={1.75} />
              {alertBadge.display.mode === "count" && (
                <span
                  data-testid="notif-alert-badge"
                  data-badge-scope={alertBadge.scope}
                  className="v2-num pointer-events-none absolute -top-0.5 -right-0.5 flex h-[18px] min-w-[18px] items-center justify-center rounded-full px-1 text-t1 font-bold leading-none"
                  style={{
                    background: "var(--bad)",
                    color: "#ffffff",
                    boxShadow: badgeCutoutShadow,
                  }}
                >
                  {alertBadge.display.label}
                </span>
              )}
              {alertBadge.display.mode === "dot" && (
                <span
                  data-testid="notif-alert-dot"
                  data-badge-scope={alertBadge.scope}
                  className="pointer-events-none absolute top-1 right-1 size-2 rounded-full"
                  style={{
                    background: "var(--v2-warn)",
                    boxShadow: badgeCutoutShadow,
                  }}
                />
              )}
            </V2IconButton>
          </div>
        </header>

        {/* 主內容容器 */}
        <main
          data-seam-axis={isDesktopDashboard ? "1B" : undefined}
          className={
            isDesktopDashboard
              ? "flex flex-1 min-h-0 flex-col overflow-hidden p-1.5"
              : "v2-scroll flex-1 min-h-0 overflow-y-auto overflow-x-hidden px-3 py-3 sm:px-5 sm:py-4"
          }
          style={{
            paddingBottom: isMobile ? "calc(68px + var(--safe-bottom))" : undefined,
          }}
        >
          {children}
        </main>

        {/* 手機 5 區底欄 */}
        {isMobile && (
          <nav
            aria-label="行動端主導覽"
            className="fixed right-0 bottom-0 left-0 z-40 grid grid-cols-5"
            style={{
              background: "var(--v2-sidebar)",
              borderTop: "1px solid var(--v2-border)",
              paddingBottom: "var(--safe-bottom)",
            }}
          >
            {(
              [
                { to: "/", label: isZh ? "總覽" : "Home", icon: LayoutDashboard },
                { to: "/strategies", label: isZh ? "策略" : "Bots", icon: Layers },
                { to: "/pro-chart", label: isZh ? "圖表" : "Chart", icon: CandlestickChart },
                { to: "/intel-hub", label: isZh ? "情報" : "Intel", icon: Telescope },
                { to: "__settings__", label: isZh ? "設定" : "Settings", icon: Settings },
              ] as const
            ).map((item) => {
              const Icon = item.icon;
              const active =
                item.to === "__settings__"
                  ? settingsModalOpen || path === "/settings"
                  : item.to === "/intel-hub"
                  ? path === "/intel-hub" || path === "/intel-v2" || path.startsWith("/intel-v2/")
                  : path === item.to;
              return (
                <button
                  key={item.to}
                  type="button"
                  onClick={() => {
                    if (item.to === "__settings__") openSettingsModal("connection");
                    else navigate(item.to);
                  }}
                  className="flex min-h-[52px] flex-col items-center justify-center gap-0.5 text-t1 transition-colors cursor-pointer"
                  style={{ color: active ? "var(--v2-accent)" : "var(--v2-muted)" }}
                >
                  <Icon className="size-4.5" strokeWidth={active ? 2 : 1.7} />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>
        )}
      </div>

      {/* 全域浮層與命令面板（按需懶載入，單一互斥管理） */}
      {(settingsEverOpened || settingsModalOpen || personalizationOpen) && (
        <Suspense fallback={null}>
          <LazyPersonalizationDrawer />
        </Suspense>
      )}
      {(notifEverOpened || notificationsOpen) && (
        <Suspense fallback={null}>
          <LazyV2NotificationCenter />
        </Suspense>
      )}
      {(cmdEverOpened || commandPaletteOpen) && (
        <Suspense fallback={null}>
          <LazyV2CommandPalette />
        </Suspense>
      )}
    </div>
  );
}
