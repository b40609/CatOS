import { useEffect, useState, type ReactNode } from "react";
import {
  Bell,
  CandlestickChart,
  Layers,
  LayoutDashboard,
  LayoutGrid,
  Menu,
  Search,
  SlidersHorizontal,
  Telescope,
  X,
} from "lucide-react";
import { useRouter } from "@/lib/router";
import { useIsMobile } from "@/hooks/use-mobile";
import { useCatStore } from "@/state/catStore";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2Sidebar } from "./V2Sidebar";
import { ModeCapsule } from "./ModeCapsule";
import { PersonalizationDrawer } from "./PersonalizationDrawer";
import { V2NotificationCenter } from "./V2NotificationCenter";
import { V2CommandPalette } from "./V2CommandPalette";
import { V2IconButton, V2Tooltip } from "./V2Tooltip";
import { APPEARANCE_MODE_META } from "./AppearanceControls";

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

  const appearanceMode = useV2WorkspaceStore((s) => s.appearanceMode);
  const editMode = useV2WorkspaceStore((s) => s.editMode);
  const setEditMode = useV2WorkspaceStore((s) => s.setEditMode);
  const personalizationOpen = useV2WorkspaceStore((s) => s.personalizationOpen);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const settingsModalOpen = useV2WorkspaceStore((s) => s.settingsModalOpen);
  const setSettingsModalOpen = useV2WorkspaceStore((s) => s.setSettingsModalOpen);
  const openSettingsModal = useV2WorkspaceStore((s) => s.openSettingsModal);
  const notificationsOpen = useV2WorkspaceStore((s) => s.notificationsOpen);
  const setNotificationsOpen = useV2WorkspaceStore((s) => s.setNotificationsOpen);
  const setCommandPaletteOpen = useV2WorkspaceStore((s) => s.setCommandPaletteOpen);
  const toggleSidebarCollapsed = useV2WorkspaceStore((s) => s.toggleSidebarCollapsed);

  const killSwitch = useCatStore((s) => s.killSwitch);
  const themeCfg = useV2ThemeStore((s) => s.config);
  const isZh = themeCfg.language !== "en";
  const isDashboard = path === "/";
  const isDesktopDashboard = isDashboard && !isMobile;

  // 切換頁時自動關閉手機側選單
  useEffect(() => {
    setMobileMenuOpen(false);
  }, [path]);

  // 全域 OS 鍵盤快捷鍵：Ctrl+K / / 命令面板、Ctrl+, 設定、Ctrl+B 側欄、Esc 逐層關閉
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;

      if (mod && e.key.toLowerCase() === "k") {
        e.preventDefault();
        const curr = useV2WorkspaceStore.getState().commandPaletteOpen;
        setCommandPaletteOpen(!curr);
        return;
      }

      if (mod && e.key === ",") {
        e.preventDefault();
        const st = useV2WorkspaceStore.getState();
        if (st.appearanceMode === "D") {
          st.closeAllOverlays();
          navigate("/settings");
        } else if (st.settingsModalOpen) {
          setSettingsModalOpen(false);
        } else {
          openSettingsModal("surface");
        }
        return;
      }

      if (mod && e.key.toLowerCase() === "b") {
        if (isEditableTarget(e.target)) return;
        e.preventDefault();
        toggleSidebarCollapsed();
        return;
      }

      if (!mod && !e.altKey && e.key === "/" && !isEditableTarget(e.target)) {
        e.preventDefault();
        setCommandPaletteOpen(true);
        return;
      }

      if (e.key === "Escape") {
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

  const handleAppearanceTrigger = () => {
    if (appearanceMode === "D") {
      useV2WorkspaceStore.getState().closeAllOverlays();
      navigate("/settings");
      return;
    }
    if (appearanceMode === "C") {
      if (settingsModalOpen) setSettingsModalOpen(false);
      else openSettingsModal("surface");
      return;
    }
    setPersonalizationOpen(!personalizationOpen);
  };

  const appearanceActive =
    (appearanceMode === "D" && path === "/settings") ||
    (appearanceMode === "C" && settingsModalOpen) ||
    ((appearanceMode === "A" || appearanceMode === "B") && personalizationOpen);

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

      {/* 桌機左側邊欄 */}
      {!isMobile && (
        <div className="v2-sidebar-shell relative z-10 h-full shrink-0">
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
            <V2Sidebar onNavigate={() => setMobileMenuOpen(false)} />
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
        {/* 極簡頂欄：左環境膠囊＋搜尋指令；右統一純 Icon 工具群 */}
        <header
          className="v2-topbar flex h-13 shrink-0 items-center justify-between gap-2 px-3 sm:px-5"
          style={{
            background: "var(--v2-shell-topbar-bg, var(--v2-bg))",
            WebkitBackdropFilter: "var(--v2-shell-chrome-blur, none)",
            backdropFilter: "var(--v2-shell-chrome-blur, none)",
            borderBottom: "1px solid var(--v2-border)",
          }}
        >
          <div className="flex items-center gap-2.5 min-w-0">
            {isMobile && (
              <button
                type="button"
                onClick={() => setMobileMenuOpen(true)}
                aria-label="開啟導覽選單"
                className="grid size-9 shrink-0 place-items-center rounded-md text-muted-foreground hover:text-foreground cursor-pointer"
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
                  className="hidden md:inline-flex h-8 w-48 lg:w-56 items-center gap-2 rounded-full px-3 text-t2 text-muted-foreground transition-colors hover:text-foreground cursor-pointer"
                  style={{
                    background: "rgba(255,255,255,0.035)",
                    border: "1px solid var(--v2-border)",
                  }}
                >
                  <Search className="size-3.5 shrink-0" />
                  <span className="flex-1 truncate text-left">
                    {isZh ? "搜尋頁面或指令…" : "Search…"}
                  </span>
                  <kbd
                    className="v2-num rounded px-1.5 py-0.5 text-t1 text-muted-foreground"
                    style={{ background: "rgba(255,255,255,0.06)" }}
                  >
                    Ctrl+K
                  </kbd>
                </button>
              </V2Tooltip>
            )}
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {isMobile && (
              <V2IconButton
                tooltip={isZh ? "搜尋指令" : "Command"}
                onClick={() => setCommandPaletteOpen(true)}
                className="v2-icon-hover"
              >
                <Search className="size-4" />
              </V2IconButton>
            )}

            {/* 總覽專屬：桌機多窗版面與卡片（手機為直向單欄，避免頂欄擁擠） */}
            {isDashboard && !isMobile && (
              <V2IconButton
                data-layout-trigger
                active={editMode}
                tooltip={isZh ? "版面與卡片" : "Layout & Cards"}
                tooltipDesc={isZh ? "增減卡片、切換分頁疊合／展開捲動" : "Toggle cards and layout presets"}
                shortcut="Alt+M"
                onClick={() => setEditMode(!editMode)}
                className="v2-icon-hover"
              >
                <LayoutGrid className="size-4" />
              </V2IconButton>
            )}

            {/* 情報與通知 */}
            <V2IconButton
              data-notifications-trigger
              active={notificationsOpen}
              tooltip={isZh ? "情報與通知" : "Intelligence & Alerts"}
              onClick={() => setNotificationsOpen(!notificationsOpen)}
              className="v2-icon-hover"
            >
              <Bell className="size-4" />
              {killSwitch?.engaged && (
                <span
                  className="absolute top-1.5 right-1.5 size-2 rounded-full"
                  style={{ background: "var(--v2-down)" }}
                />
              )}
            </V2IconButton>

            {/* 外觀與設定（手機底欄已內建外觀入口，桌機置於頂欄） */}
            {!isMobile && (
              <V2IconButton
                data-appearance-trigger
                active={appearanceActive}
                tooltip={isZh ? `外觀設定（模式 ${appearanceMode}）` : `Appearance (Mode ${appearanceMode})`}
                tooltipDesc={APPEARANCE_MODE_META[appearanceMode].name}
                shortcut="Ctrl+,"
                onClick={handleAppearanceTrigger}
                className="v2-icon-hover"
              >
                <SlidersHorizontal className="size-4" />
              </V2IconButton>
            )}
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
                { to: "__personalize__", label: isZh ? "外觀" : "Look", icon: SlidersHorizontal },
              ] as const
            ).map((item) => {
              const Icon = item.icon;
              const active = item.to !== "__personalize__" && path === item.to;
              return (
                <button
                  key={item.to}
                  type="button"
                  onClick={() => {
                    if (item.to === "__personalize__") setPersonalizationOpen(true);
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

      {/* 全域浮層與命令面板（單一互斥管理） */}
      <PersonalizationDrawer />
      <V2NotificationCenter />
      <V2CommandPalette />
    </div>
  );
}
