import { useState, type ReactNode } from "react";
import {
  Bell,
  CandlestickChart,
  Layers,
  LayoutDashboard,
  LayoutGrid,
  Menu,
  SlidersHorizontal,
  Telescope,
  X,
} from "lucide-react";
import { useRouter } from "@/lib/router";
import { useIsMobile } from "@/hooks/use-mobile";
import { useCatStore } from "@/state/catStore";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { V2Sidebar } from "./V2Sidebar";
import { ModeCapsule } from "./ModeCapsule";
import { PersonalizationDrawer } from "./PersonalizationDrawer";
import { V2NotificationCenter } from "./V2NotificationCenter";

interface V2ShellProps {
  children: ReactNode;
}

export function V2Shell({ children }: V2ShellProps) {
  const { path, navigate } = useRouter();
  const isMobile = useIsMobile();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const editMode = useV2WorkspaceStore((s) => s.editMode);
  const setEditMode = useV2WorkspaceStore((s) => s.setEditMode);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const notificationsOpen = useV2WorkspaceStore((s) => s.notificationsOpen);
  const setNotificationsOpen = useV2WorkspaceStore((s) => s.setNotificationsOpen);

  const killSwitch = useCatStore((s) => s.killSwitch);
  const themeCfg = useV2ThemeStore((s) => s.config);
  const isZh = themeCfg.language !== "en";
  const isDashboard = path === "/";
  const isDesktopDashboard = isDashboard && !isMobile;

  return (
    <div
      data-surface-material={themeCfg.material}
      className="v2-shell-root fixed inset-0 flex overflow-hidden"
      style={{ background: "var(--v2-bg)", color: "var(--v2-fg)" }}
    >
      {/* OS 環境桌布底層（與卡片材質完全解耦：預設純黑 none，可選冷銀無彩微光／深空極光／精密細格／自訂圖片） */}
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
      {!isMobile && <div className="v2-sidebar-shell relative z-10 h-full shrink-0"><V2Sidebar /></div>}

      {/* 手機側滑選單抽屜 */}
      {isMobile && mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex">
          <div className="absolute inset-0 bg-black/65" onClick={() => setMobileMenuOpen(false)} />
          <div className="relative z-10 h-full">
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
        {/* 正式極簡頂欄：左環境膠囊、右版面／通知／外觀，乾淨零雜訊 */}
        <header
          className="v2-topbar flex h-13 shrink-0 items-center justify-between gap-2 px-3 sm:px-5"
          style={{
            background: "var(--v2-shell-topbar-bg, var(--v2-bg))",
            WebkitBackdropFilter: "var(--v2-shell-chrome-blur, none)",
            backdropFilter: "var(--v2-shell-chrome-blur, none)",
            borderBottom: "1px solid var(--v2-border)",
          }}
        >
          <div className="flex items-center gap-2 min-w-0">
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
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            {/* 總覽專屬：開啟 18770 卡片庫與自訂排版抽屜 (Alt+M)；平時可直接拖曳卡片頂部換位／拖曳分割線拉伸 */}
            {isDashboard && (
              <button
                type="button"
                onClick={() => setEditMode(!editMode)}
                title={
                  isZh
                    ? "新增/隱藏卡片與自訂排版 (Alt+M) · 平時可直接拖曳卡片頂部換位或拉伸分割線"
                    : "Cards & Saved Layouts (Alt+M)"
                }
                className="inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-t2 font-medium transition-colors cursor-pointer"
                style={{
                  border: editMode ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                  background: editMode ? "var(--v2-accent-soft)" : "transparent",
                  color: editMode ? "var(--v2-accent)" : "var(--v2-muted)",
                }}
              >
                <LayoutGrid className="size-3.5" />
                <span className="hidden sm:inline">{isZh ? "版面與卡片" : "Layout"}</span>
              </button>
            )}

            {/* 情報與通知中心（與審計流水完全分工） */}
            <button
              type="button"
              onClick={() => setNotificationsOpen(!notificationsOpen)}
              title={isZh ? "情報與通知中心" : "Intelligence & Alerts"}
              aria-label={isZh ? "情報與通知中心" : "Intelligence & Alerts"}
              className="relative grid size-8.5 place-items-center rounded-md text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
              style={{
                border: notificationsOpen ? "1px solid var(--v2-accent-ring)" : "1px solid transparent",
                background: notificationsOpen ? "var(--v2-accent-soft)" : "transparent",
              }}
            >
              <Bell className="size-4" />
              {killSwitch?.engaged && (
                <span
                  className="absolute top-1.5 right-1.5 size-2 rounded-full"
                  style={{ background: "var(--v2-down)" }}
                />
              )}
            </button>

            {/* 外觀個人化入口 */}
            <button
              type="button"
              onClick={() => setPersonalizationOpen(true)}
              title={isZh ? "外觀個人化" : "Appearance"}
              aria-label={isZh ? "外觀個人化" : "Appearance"}
              className="grid size-8.5 place-items-center rounded-md text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
            >
              <SlidersHorizontal className="size-4" />
            </button>
          </div>
        </header>

        {/* 主內容捲動容器（桌機總覽定案 1B 6px 緊湊外框；行動端與子頁維持安全捲動） */}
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

        {/* 手機 5 區安全底欄 */}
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

      {/* 全域側滑抽屜 */}
      <PersonalizationDrawer />
      <V2NotificationCenter />
    </div>
  );
}
