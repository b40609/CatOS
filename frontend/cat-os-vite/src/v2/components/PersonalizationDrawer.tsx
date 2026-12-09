import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import {
  Cpu,
  Eye,
  GripHorizontal,
  Layers,
  Maximize2,
  Palette,
  PictureInPicture2,
  RefreshCw,
  RotateCcw,
  Server,
  Settings,
  ShieldCheck,
  Sparkles,
  Timer,
  Type,
  X,
} from "lucide-react";
import {
  SWISS_NOIR_DEFAULT,
  applyV2ThemeToDom,
  useV2ThemeStore,
} from "@/v2/store/v2ThemeStore";
import {
  useV2WorkspaceStore,
  type V2AppearanceSubTab,
  type V2SettingsTab,
} from "@/v2/store/v2WorkspaceStore";
import { useIsMobile } from "@/hooks/use-mobile";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2IconButton, V2Tooltip } from "./V2Tooltip";
import {
  FullAppearanceTabContent,
  type AppearanceTab,
} from "./AppearanceControls";
import {
  SystemSettingsContent,
  useSystemSettingsData,
} from "./SystemSettingsContent";

const APPEARANCE_TABS: ReadonlyArray<{
  id: AppearanceTab;
  labelZh: string;
  labelEn: string;
  icon: typeof Palette;
}> = [
  { id: "color", labelZh: "色彩", labelEn: "Color", icon: Palette },
  { id: "surface", labelZh: "材質", labelEn: "Surface", icon: Layers },
  { id: "type", labelZh: "字體", labelEn: "Display", icon: Type },
  { id: "profiles", labelZh: "主題", labelEn: "Presets", icon: Sparkles },
];

export const SETTINGS_CENTER_NAV: ReadonlyArray<{
  id: V2SettingsTab;
  labelZh: string;
  shortZh: string;
  labelEn: string;
  icon: typeof Server;
}> = [
  { id: "connection", labelZh: "連線與環境", shortZh: "連線", labelEn: "Connection", icon: Server },
  { id: "risk", labelZh: "風控基準", shortZh: "風控", labelEn: "Risk Rules", icon: ShieldCheck },
  { id: "ops", labelZh: "守護與通知", shortZh: "通知", labelEn: "Alerts & Ops", icon: Timer },
  { id: "mcp", labelZh: "AI Agent / MCP", shortZh: "MCP", labelEn: "Agent MCP", icon: Cpu },
  { id: "appearance", labelZh: "外觀與顯示", shortZh: "外觀", labelEn: "Appearance", icon: Palette },
];

export function isSameAsDefaultTheme(cfg: typeof SWISS_NOIR_DEFAULT): boolean {
  return (
    cfg.material === SWISS_NOIR_DEFAULT.material &&
    cfg.sidebarStyle === SWISS_NOIR_DEFAULT.sidebarStyle &&
    cfg.bgLightness === SWISS_NOIR_DEFAULT.bgLightness &&
    cfg.cardElevation === SWISS_NOIR_DEFAULT.cardElevation &&
    cfg.cardOpacity === SWISS_NOIR_DEFAULT.cardOpacity &&
    cfg.glassBlur === SWISS_NOIR_DEFAULT.glassBlur &&
    cfg.borderOpacity === SWISS_NOIR_DEFAULT.borderOpacity &&
    cfg.shadowDepth === SWISS_NOIR_DEFAULT.shadowDepth &&
    cfg.wallpaper === SWISS_NOIR_DEFAULT.wallpaper &&
    cfg.wallpaperUrl === SWISS_NOIR_DEFAULT.wallpaperUrl &&
    cfg.wallpaperOpacity === SWISS_NOIR_DEFAULT.wallpaperOpacity &&
    cfg.wallpaperBlur === SWISS_NOIR_DEFAULT.wallpaperBlur &&
    cfg.accentHue === SWISS_NOIR_DEFAULT.accentHue &&
    cfg.accentSat === SWISS_NOIR_DEFAULT.accentSat &&
    cfg.accentLight === SWISS_NOIR_DEFAULT.accentLight &&
    cfg.tintStrength === SWISS_NOIR_DEFAULT.tintStrength &&
    cfg.accentOnSidebar === SWISS_NOIR_DEFAULT.accentOnSidebar &&
    cfg.accentOnCardGlow === SWISS_NOIR_DEFAULT.accentOnCardGlow &&
    cfg.fontFamily === SWISS_NOIR_DEFAULT.fontFamily &&
    cfg.fontScale === SWISS_NOIR_DEFAULT.fontScale &&
    cfg.monoTracking === SWISS_NOIR_DEFAULT.monoTracking &&
    cfg.contrastBoost === SWISS_NOIR_DEFAULT.contrastBoost &&
    cfg.cardRadius === SWISS_NOIR_DEFAULT.cardRadius &&
    cfg.density === SWISS_NOIR_DEFAULT.density &&
    cfg.motionScale === SWISS_NOIR_DEFAULT.motionScale &&
    cfg.colorConvention === SWISS_NOIR_DEFAULT.colorConvention &&
    cfg.language === SWISS_NOIR_DEFAULT.language
  );
}

/** 判斷點擊目標是否屬於 Toast（避免誤關閉浮動外觀窗） */
function isSafeExternalTarget(target: Node | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target.closest("[data-sonner-toaster]")) return true;
  return false;
}

/**
 * 統一設定中心（環境與系統總管為主，外觀個人化收斂為最後一頁並提供浮動小窗即時預覽）：
 * - 右上角設定齒輪 / Ctrl+, → 置中雙欄設定中心（桌機）或完整 5 分頁 Bottom Sheet（手機）
 * - 外觀與顯示分頁內提供「浮動預覽窗」按鈕：縮成無暗幕可拖曳工具窗，即時透視底層畫面微調顏色與材質
 */
export function PersonalizationDrawer() {
  const isMobile = useIsMobile();

  const personalizationOpen = useV2WorkspaceStore((s) => s.personalizationOpen);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const settingsModalOpen = useV2WorkspaceStore((s) => s.settingsModalOpen);
  const setSettingsModalOpen = useV2WorkspaceStore((s) => s.setSettingsModalOpen);
  const openSettingsModal = useV2WorkspaceStore((s) => s.openSettingsModal);
  const settingsTab = useV2WorkspaceStore((s) => s.settingsTab);
  const setSettingsTab = useV2WorkspaceStore((s) => s.setSettingsTab);
  const appearanceSubTab = useV2WorkspaceStore((s) => s.appearanceSubTab);
  const setAppearanceSubTab = useV2WorkspaceStore((s) => s.setAppearanceSubTab);

  const { config, update, resetDefault } = useV2ThemeStore();
  const isZh = config.language !== "en";
  const isDefault = useMemo(() => isSameAsDefaultTheme(config), [config]);

  const [comparingDefault, setComparingDefault] = useState(false);
  const [sliderPeeking, setSliderPeeking] = useState(false);

  const isAnySettingsOpen = settingsModalOpen || (isMobile && personalizationOpen);
  const systemSnapshot = useSystemSettingsData(isAnySettingsOpen && settingsTab !== "appearance");

  // 浮動外觀預覽窗偏移量（僅桌機由「外觀與顯示」縮放切入）
  const [floatOffset, setFloatOffset] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const draggingFloatRef = useRef<{
    startX: number;
    startY: number;
    origX: number;
    origY: number;
  } | null>(null);
  const [isDraggingFloat, setIsDraggingFloat] = useState(false);

  const floatingRef = useRef<HTMLDivElement>(null);

  const showFloatingWindow = !isMobile && personalizationOpen;
  const showCenterModal = !isMobile && settingsModalOpen;
  const showMobileSheet = isMobile && (personalizationOpen || settingsModalOpen);

  const floatPresence = usePresence(showFloatingWindow, 160);
  const modalPresence = usePresence(showCenterModal, 180);
  const sheetPresence = usePresence(showMobileSheet, 200);

  const startCompareDefault = () => {
    setComparingDefault(true);
    applyV2ThemeToDom(SWISS_NOIR_DEFAULT);
  };
  const endCompareDefault = () => {
    if (!comparingDefault) return;
    setComparingDefault(false);
    applyV2ThemeToDom(config);
  };

  const handleResetDefault = () => {
    const prev = { ...config };
    resetDefault();
    toast(isZh ? "已回復原廠預設外觀" : "Restored default appearance", {
      action: {
        label: isZh ? "復原" : "Undo",
        onClick: () => update(prev),
      },
    });
  };

  const morphToCenterModal = () => {
    openSettingsModal("appearance");
  };

  const morphToFloatingWindow = () => {
    setSettingsTab("appearance");
    setPersonalizationOpen(true);
  };

  // 浮動預覽窗點外部空白秒關
  useEffect(() => {
    if (!showFloatingWindow) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (isSafeExternalTarget(target)) return;
      if (floatingRef.current && !floatingRef.current.contains(target)) {
        setPersonalizationOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [showFloatingWindow, setPersonalizationOpen]);

  useEffect(() => {
    if (!showFloatingWindow) {
      setFloatOffset({ x: 0, y: 0 });
    }
  }, [showFloatingWindow]);

  const onFloatHeaderDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest("button")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setIsDraggingFloat(true);
    draggingFloatRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      origX: floatOffset.x,
      origY: floatOffset.y,
    };
  };

  const onFloatHeaderMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!draggingFloatRef.current) return;
    const dx = e.clientX - draggingFloatRef.current.startX;
    const dy = e.clientY - draggingFloatRef.current.startY;
    const minX = -(window.innerWidth - 440);
    const maxX = 12;
    const minY = -44;
    const maxY = Math.max(0, window.innerHeight - 240);
    setFloatOffset({
      x: Math.max(minX, Math.min(maxX, draggingFloatRef.current.origX + dx)),
      y: Math.max(minY, Math.min(maxY, draggingFloatRef.current.origY + dy)),
    });
  };

  const onFloatHeaderUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!draggingFloatRef.current) return;
    draggingFloatRef.current = null;
    setIsDraggingFloat(false);
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {}
  };

  const renderAppearanceSubTabs = (compact = false) => (
    <div
      className="grid grid-cols-4 rounded-[9px] p-[2px]"
      style={{
        background: "rgba(255, 255, 255, 0.03)",
        border: "1px solid rgba(255, 255, 255, 0.065)",
      }}
      role="tablist"
      aria-label={isZh ? "外觀分類" : "Appearance sections"}
    >
      {APPEARANCE_TABS.map((item) => {
        const Icon = item.icon;
        const active = appearanceSubTab === item.id;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => setAppearanceSubTab(item.id as V2AppearanceSubTab)}
            className={`flex items-center justify-center gap-1.5 rounded-[7px] font-medium transition-colors cursor-pointer ${
              compact ? "py-1.5 text-t1" : "py-1.5 text-t2"
            }`}
            style={{
              background: active ? "rgba(255, 255, 255, 0.095)" : "transparent",
              color: active ? "var(--v2-fg)" : "var(--v2-muted)",
            }}
          >
            <Icon className="size-3.5 shrink-0" style={{ color: active ? "var(--v2-accent)" : undefined }} />
            <span>{isZh ? item.labelZh : item.labelEn}</span>
          </button>
        );
      })}
    </div>
  );

  const renderAppearanceTools = ({
    onClose,
    showPeekHint = false,
    morphButton,
  }: {
    onClose: () => void;
    showPeekHint?: boolean;
    morphButton?: React.ReactNode;
  }) => (
    <div className="flex items-center gap-0.5 shrink-0">
      {morphButton}

      <V2Tooltip
        label={isZh ? "按住對比預設" : "Hold to compare"}
        desc={showPeekHint ? "放開恢復，按住可同時透視背景" : "放開即恢復目前外觀"}
        side="bottom"
      >
        <button
          type="button"
          aria-label={isZh ? "按住對比預設" : "Hold to compare"}
          onPointerDown={startCompareDefault}
          onPointerUp={endCompareDefault}
          onPointerLeave={endCompareDefault}
          onPointerCancel={endCompareDefault}
          className="grid size-7 place-items-center rounded-md transition-colors cursor-pointer select-none v2-icon-hover"
          style={{
            border: comparingDefault ? "1px solid var(--v2-accent)" : "1px solid transparent",
            background: comparingDefault ? "var(--v2-accent-soft)" : "transparent",
            color: comparingDefault ? "var(--v2-accent)" : "var(--v2-muted)",
          }}
        >
          <Eye className="size-3.5" />
        </button>
      </V2Tooltip>

      <V2IconButton
        size="sm"
        tooltip={isZh ? "回復預設外觀" : "Reset Default"}
        disabled={isDefault}
        onClick={handleResetDefault}
        className="v2-icon-hover"
      >
        <RotateCcw className="size-3.5" />
      </V2IconButton>

      <V2IconButton
        size="sm"
        tooltip={isZh ? "關閉" : "Close"}
        shortcut="Esc"
        onClick={onClose}
        className="v2-icon-hover"
      >
        <X className="size-4" />
      </V2IconButton>
    </div>
  );

  if (typeof document === "undefined") return null;

  const isPeekingModal = sliderPeeking || comparingDefault;
  const activeNav = SETTINGS_CENTER_NAV.find((n) => n.id === settingsTab) ?? SETTINGS_CENTER_NAV[0];

  return createPortal(
    <>
      {/* ==================== 浮動外觀即時預覽窗（由設定中心 → 外觀與顯示一鍵切入） ==================== */}
      {floatPresence.mounted && (
        <div
          ref={floatingRef}
          role="dialog"
          aria-label={isZh ? "外觀即時預覽" : "Appearance Preview"}
          data-state={floatPresence.state}
          data-testid="appearance-floating-B"
          className="v2-floating-surface fixed right-4 top-[60px] z-[92] flex w-[412px] max-w-[calc(100vw-24px)] h-[min(78dvh,640px)] flex-col overflow-hidden rounded-xl"
          style={{
            transform:
              floatPresence.state === "open"
                ? `translate3d(${floatOffset.x}px, ${floatOffset.y}px, 0) scale(1)`
                : `translate3d(${floatOffset.x}px, ${floatOffset.y + 8}px, 0) scale(0.98)`,
            transition: isDraggingFloat
              ? "none"
              : "opacity var(--v2-motion-ms) var(--v2-ease-out), transform var(--v2-motion-ms) var(--v2-ease-out)",
            background: "color-mix(in srgb, var(--v2-popover) 94%, transparent)",
            backdropFilter: "blur(24px)",
            WebkitBackdropFilter: "blur(24px)",
            border: "1px solid var(--v2-border-strong)",
            boxShadow: "0 24px 64px rgba(0, 0, 0, 0.78)",
          }}
        >
          <div
            onPointerDown={onFloatHeaderDown}
            onPointerMove={onFloatHeaderMove}
            onPointerUp={onFloatHeaderUp}
            onPointerCancel={onFloatHeaderUp}
            className="flex shrink-0 items-center justify-between gap-2 px-3.5 py-2.5 select-none cursor-grab active:cursor-grabbing"
            style={{ borderBottom: "1px solid var(--v2-border)" }}
          >
            <div className="flex items-center gap-2 min-w-0">
              <GripHorizontal className="size-3.5 shrink-0 text-muted-foreground/70" />
              <span className="text-t3 font-semibold text-foreground truncate">
                {isZh ? "外觀即時預覽" : "Appearance"}
              </span>
            </div>

            {renderAppearanceTools({
              onClose: () => setPersonalizationOpen(false),
              morphButton: (
                <V2IconButton
                  size="sm"
                  data-testid="morph-to-center-modal"
                  tooltip={isZh ? "回到設定中心" : "Back to Settings"}
                  shortcut="Ctrl+,"
                  onClick={morphToCenterModal}
                  className="v2-icon-hover"
                >
                  <Maximize2 className="size-3.5" />
                </V2IconButton>
              ),
            })}
          </div>

          <div className="shrink-0 px-3 pt-2.5 pb-2" style={{ borderBottom: "1px solid var(--v2-border)" }}>
            {renderAppearanceSubTabs(true)}
          </div>

          <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-4 py-4">
            <FullAppearanceTabContent tab={appearanceSubTab} />
          </div>
        </div>
      )}

      {/* ==================== 桌機置中雙欄設定中心（環境與系統總管＋外觀收斂） ==================== */}
      {modalPresence.mounted && (
        <div
          className="fixed inset-0 z-[94] flex items-center justify-center p-4 sm:p-6"
          role="dialog"
          aria-modal="true"
          aria-label={isZh ? "設定中心" : "Settings"}
          data-testid="settings-center-modal"
        >
          <div
            data-state={modalPresence.state}
            onClick={() => setSettingsModalOpen(false)}
            className="v2-backdrop fixed inset-0 cursor-pointer"
            style={{
              background: isPeekingModal ? "rgba(0,0,0,0)" : "rgba(0,0,0,0.58)",
              backdropFilter: isPeekingModal ? "none" : "blur(4px)",
              transition: "background-color 180ms ease, opacity var(--v2-motion-ms) var(--v2-ease-out)",
            }}
          />

          <div
            data-state={modalPresence.state}
            className="v2-modal-surface relative z-10 flex w-full max-w-[880px] h-[min(84dvh,680px)] overflow-hidden rounded-2xl"
            style={{
              background: "color-mix(in srgb, var(--v2-popover) 96%, transparent)",
              backdropFilter: "blur(26px)",
              WebkitBackdropFilter: "blur(26px)",
              border: "1px solid var(--v2-border-strong)",
              boxShadow: "0 28px 80px rgba(0, 0, 0, 0.84)",
              opacity: modalPresence.state === "open" ? (isPeekingModal ? 0.16 : 1) : 0,
            }}
          >
            {/* 左欄分類導覽 */}
            <aside
              className="flex w-[212px] shrink-0 flex-col p-3"
              style={{
                background: "rgba(0,0,0,0.22)",
                borderRight: "1px solid var(--v2-border)",
              }}
            >
              <div
                className="flex items-center gap-2 px-2 pb-3 mb-2"
                style={{ borderBottom: "1px solid var(--v2-border)" }}
              >
                <Settings className="size-4" style={{ color: "var(--v2-accent)" }} />
                <span className="text-sm font-semibold text-foreground">
                  {isZh ? "設定中心" : "Settings"}
                </span>
              </div>

              <nav className="space-y-0.5 flex-1">
                {SETTINGS_CENTER_NAV.map((item) => {
                  const Icon = item.icon;
                  const active = settingsTab === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      data-settings-nav={item.id}
                      onClick={() => setSettingsTab(item.id)}
                      className="flex w-full items-center gap-2.5 rounded-[9px] px-2.5 py-2 text-left text-t2 font-medium transition-colors cursor-pointer"
                      style={{
                        background: active ? "rgba(255, 255, 255, 0.085)" : "transparent",
                        color: active ? "var(--v2-fg)" : "var(--v2-muted)",
                      }}
                    >
                      <Icon
                        className="size-4 shrink-0"
                        style={{ color: active ? "var(--v2-accent)" : undefined }}
                      />
                      <span className="truncate">{isZh ? item.labelZh : item.labelEn}</span>
                    </button>
                  );
                })}
              </nav>

              <div className="pt-2 px-2 text-t1 text-muted-foreground/75">
                {settingsTab === "appearance"
                  ? "可切換浮動預覽窗即時看背景"
                  : "僅本機讀取 · 前端零金鑰"}
              </div>
            </aside>

            {/* 右欄主內容 */}
            <div className="flex min-w-0 flex-1 flex-col">
              <div
                className="flex shrink-0 items-center justify-between gap-2 px-5 py-3"
                style={{ borderBottom: "1px solid var(--v2-border)" }}
              >
                <h2 className="text-sm font-semibold text-foreground truncate">
                  {isZh ? activeNav.labelZh : activeNav.labelEn}
                </h2>

                {settingsTab === "appearance" ? (
                  renderAppearanceTools({
                    onClose: () => setSettingsModalOpen(false),
                    showPeekHint: true,
                    morphButton: (
                      <V2Tooltip
                        label={isZh ? "開啟浮動預覽窗" : "Floating Preview"}
                        desc={isZh ? "無暗幕可拖曳，調滑桿時直接對照主畫面" : "Draggable live preview"}
                        side="bottom"
                      >
                        <button
                          type="button"
                          data-testid="morph-to-floating-window"
                          onClick={morphToFloatingWindow}
                          className="inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-t1 font-medium transition-colors hover:bg-white/[0.08] cursor-pointer"
                          style={{
                            border: "1px solid var(--v2-border-strong)",
                            color: "var(--v2-accent)",
                          }}
                        >
                          <PictureInPicture2 className="size-3.5" />
                          <span>{isZh ? "浮動預覽" : "Float"}</span>
                        </button>
                      </V2Tooltip>
                    ),
                  })
                ) : (
                  <div className="flex items-center gap-1 shrink-0">
                    <V2IconButton
                      size="sm"
                      tooltip={isZh ? "重新檢測本機服務與守護狀態" : "Refresh status"}
                      disabled={systemSnapshot.checking}
                      onClick={() => void systemSnapshot.refresh(true)}
                      className="v2-icon-hover"
                    >
                      <RefreshCw className={`size-3.5 ${systemSnapshot.checking ? "animate-spin" : ""}`} />
                    </V2IconButton>
                    <V2IconButton
                      size="sm"
                      tooltip={isZh ? "關閉" : "Close"}
                      shortcut="Esc"
                      onClick={() => setSettingsModalOpen(false)}
                      className="v2-icon-hover"
                    >
                      <X className="size-4" />
                    </V2IconButton>
                  </div>
                )}
              </div>

              <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
                {settingsTab === "appearance" ? (
                  <>
                    {renderAppearanceSubTabs(false)}
                    <FullAppearanceTabContent
                      tab={appearanceSubTab}
                      onDragStateChange={setSliderPeeking}
                    />
                  </>
                ) : (
                  <SystemSettingsContent
                    section={settingsTab}
                    snapshot={systemSnapshot}
                    onNavigateAway={() => setSettingsModalOpen(false)}
                  />
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ==================== 手機端完整 Bottom Sheet（全部 5 大分頁皆可操作） ==================== */}
      {sheetPresence.mounted && (
        <div
          className="fixed inset-0 z-[94] flex flex-col justify-end"
          role="dialog"
          aria-modal="true"
          aria-label={isZh ? "設定中心" : "Settings"}
          data-testid="mobile-settings-sheet"
        >
          <div
            data-state={sheetPresence.state}
            onClick={() => {
              setPersonalizationOpen(false);
              setSettingsModalOpen(false);
            }}
            className="v2-backdrop fixed inset-0 bg-black/60 backdrop-blur-[2px]"
          />

          <div
            data-state={sheetPresence.state}
            className="v2-sheet-surface relative z-10 flex w-full max-h-[86dvh] flex-col overflow-hidden rounded-t-2xl"
            style={{
              background: "var(--v2-popover)",
              borderTop: "1px solid var(--v2-border-strong)",
              paddingBottom: "var(--safe-bottom)",
            }}
          >
            <div className="mx-auto mt-2 mb-1 h-1 w-9 rounded-full bg-white/20" aria-hidden="true" />
            <div
              className="flex shrink-0 items-center justify-between gap-2 px-4 py-2.5"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
            >
              <div className="flex items-center gap-2 min-w-0">
                <Settings className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
                <span className="text-sm font-semibold text-foreground truncate">
                  {isZh ? "設定中心" : "Settings"}
                </span>
              </div>

              {settingsTab === "appearance" ? (
                renderAppearanceTools({
                  onClose: () => {
                    setPersonalizationOpen(false);
                    setSettingsModalOpen(false);
                  },
                })
              ) : (
                <div className="flex items-center gap-0.5 shrink-0">
                  <V2IconButton
                    size="sm"
                    tooltip={isZh ? "重新檢測" : "Refresh"}
                    disabled={systemSnapshot.checking}
                    onClick={() => void systemSnapshot.refresh(true)}
                    className="v2-icon-hover"
                  >
                    <RefreshCw className={`size-3.5 ${systemSnapshot.checking ? "animate-spin" : ""}`} />
                  </V2IconButton>
                  <V2IconButton
                    size="sm"
                    tooltip={isZh ? "關閉" : "Close"}
                    onClick={() => {
                      setPersonalizationOpen(false);
                      setSettingsModalOpen(false);
                    }}
                    className="v2-icon-hover"
                  >
                    <X className="size-4" />
                  </V2IconButton>
                </div>
              )}
            </div>

            {/* 完整 5 大系統＋外觀分頁（手機無須捨棄系統與風控設定） */}
            <div
              className="grid shrink-0 grid-cols-5 px-1.5 pt-1"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
              role="tablist"
              aria-label={isZh ? "設定分類" : "Settings tabs"}
            >
              {SETTINGS_CENTER_NAV.map((item) => {
                const Icon = item.icon;
                const active = settingsTab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setSettingsTab(item.id)}
                    className="relative flex flex-col items-center justify-center gap-0.5 py-2 text-t1 font-medium cursor-pointer"
                    style={{ color: active ? "var(--v2-fg)" : "var(--v2-muted)" }}
                  >
                    <Icon className="size-3.5" style={{ color: active ? "var(--v2-accent)" : undefined }} />
                    <span className="truncate">{isZh ? item.shortZh : item.labelEn}</span>
                    {active && (
                      <span
                        className="absolute left-2 right-2 bottom-0 h-[2px] rounded-full"
                        style={{ background: "var(--v2-accent)" }}
                      />
                    )}
                  </button>
                );
              })}
            </div>

            <div className="v2-scroll flex-1 min-h-0 overflow-y-auto overscroll-contain px-4 py-4 space-y-4">
              {settingsTab === "appearance" ? (
                <>
                  {renderAppearanceSubTabs(true)}
                  <FullAppearanceTabContent tab={appearanceSubTab} />
                </>
              ) : (
                <SystemSettingsContent
                  section={settingsTab}
                  snapshot={systemSnapshot}
                  onNavigateAway={() => {
                    setPersonalizationOpen(false);
                    setSettingsModalOpen(false);
                  }}
                />
              )}
            </div>
          </div>
        </div>
      )}
    </>,
    document.body
  );
}
