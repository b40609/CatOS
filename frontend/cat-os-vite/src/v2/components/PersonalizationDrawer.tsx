import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import {
  Eye,
  GripHorizontal,
  Layers,
  Palette,
  RotateCcw,
  Server,
  SlidersHorizontal,
  Sparkles,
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
  type V2AppearanceMode,
  type V2SettingsTab,
} from "@/v2/store/v2WorkspaceStore";
import { useIsMobile } from "@/hooks/use-mobile";
import { useRouter } from "@/lib/router";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2IconButton, V2Tooltip } from "./V2Tooltip";
import {
  APPEARANCE_MODE_META,
  AppearanceModeSwitcher,
  FullAppearanceTabContent,
  QuickAppearanceControls,
  type AppearanceTab,
} from "./AppearanceControls";
import { SystemSettingsContent } from "./SystemSettingsContent";

const APPEARANCE_TABS: ReadonlyArray<{
  id: AppearanceTab;
  labelZh: string;
  labelEn: string;
  icon: typeof Palette;
}> = [
  { id: "color", labelZh: "色彩", labelEn: "Color", icon: Palette },
  { id: "surface", labelZh: "材質", labelEn: "Surface", icon: Layers },
  { id: "type", labelZh: "字體", labelEn: "Display", icon: Type },
  { id: "profiles", labelZh: "場景", labelEn: "Presets", icon: Sparkles },
];

const SETTINGS_NAV: ReadonlyArray<{
  id: V2SettingsTab;
  labelZh: string;
  labelEn: string;
  icon: typeof Palette;
}> = [
  { id: "profiles", labelZh: "外觀場景", labelEn: "Presets", icon: Sparkles },
  { id: "color", labelZh: "色彩偏好", labelEn: "Color", icon: Palette },
  { id: "surface", labelZh: "材質與背景", labelEn: "Surface", icon: Layers },
  { id: "type", labelZh: "字體與動效", labelEn: "Display", icon: Type },
  { id: "system", labelZh: "系統與風控", labelEn: "System & Risk", icon: Server },
];

function isSameAsDefault(cfg: typeof SWISS_NOIR_DEFAULT): boolean {
  return (
    cfg.material === SWISS_NOIR_DEFAULT.material &&
    cfg.bgLightness === SWISS_NOIR_DEFAULT.bgLightness &&
    cfg.cardElevation === SWISS_NOIR_DEFAULT.cardElevation &&
    cfg.cardOpacity === SWISS_NOIR_DEFAULT.cardOpacity &&
    cfg.glassBlur === SWISS_NOIR_DEFAULT.glassBlur &&
    cfg.borderOpacity === SWISS_NOIR_DEFAULT.borderOpacity &&
    cfg.shadowDepth === SWISS_NOIR_DEFAULT.shadowDepth &&
    cfg.wallpaper === SWISS_NOIR_DEFAULT.wallpaper &&
    cfg.sidebarStyle === SWISS_NOIR_DEFAULT.sidebarStyle &&
    cfg.accentHue === SWISS_NOIR_DEFAULT.accentHue &&
    cfg.accentSat === SWISS_NOIR_DEFAULT.accentSat &&
    cfg.accentLight === SWISS_NOIR_DEFAULT.accentLight &&
    cfg.tintStrength === SWISS_NOIR_DEFAULT.tintStrength &&
    cfg.fontFamily === SWISS_NOIR_DEFAULT.fontFamily &&
    cfg.fontScale === SWISS_NOIR_DEFAULT.fontScale &&
    cfg.cardRadius === SWISS_NOIR_DEFAULT.cardRadius &&
    cfg.colorConvention === SWISS_NOIR_DEFAULT.colorConvention &&
    cfg.language === SWISS_NOIR_DEFAULT.language
  );
}

/** 判斷點擊目標是否屬於外觀面板觸發鈕或 Toast（避免誤關閉） */
function isSafeExternalTarget(target: Node | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target.closest("[data-appearance-trigger]")) return true;
  if (target.closest("[data-sonner-toaster]")) return true;
  return false;
}

/**
 * 統一外觀與系統設定中樞（支援 4 種呼叫模式即時切換試用：A / B / C / D）
 * - A: 右上無暗幕控制中心 Popover ＋ 置中雙欄設定窗 (Ctrl+,)
 * - B: 可拖曳無暗幕浮動工具窗（Figma / Blender 檢視器）
 * - C: 統一置中雙欄設定視窗（拖滑桿自動透視背景）
 * - D: 整合進 /settings 獨立全頁
 */
export function PersonalizationDrawer() {
  const isMobile = useIsMobile();
  const { navigate } = useRouter();

  const appearanceMode = useV2WorkspaceStore((s) => s.appearanceMode);
  const setAppearanceMode = useV2WorkspaceStore((s) => s.setAppearanceMode);
  const personalizationOpen = useV2WorkspaceStore((s) => s.personalizationOpen);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const settingsModalOpen = useV2WorkspaceStore((s) => s.settingsModalOpen);
  const setSettingsModalOpen = useV2WorkspaceStore((s) => s.setSettingsModalOpen);
  const openSettingsModal = useV2WorkspaceStore((s) => s.openSettingsModal);
  const settingsTab = useV2WorkspaceStore((s) => s.settingsTab);
  const setSettingsTab = useV2WorkspaceStore((s) => s.setSettingsTab);

  const { config, update, resetDefault } = useV2ThemeStore();
  const isZh = config.language !== "en";
  const isDefault = useMemo(() => isSameAsDefault(config), [config]);

  const [tab, setTab] = useState<AppearanceTab>("surface");
  const [comparingDefault, setComparingDefault] = useState(false);
  const [sliderPeeking, setSliderPeeking] = useState(false);

  // 模式 B 可拖曳浮動窗座標（相對於預設右上角偏移）
  const [floatOffset, setFloatOffset] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const draggingFloatRef = useRef<{
    startX: number;
    startY: number;
    origX: number;
    origY: number;
  } | null>(null);
  const [isDraggingFloat, setIsDraggingFloat] = useState(false);

  const popoverRef = useRef<HTMLDivElement>(null);
  const floatingRef = useRef<HTMLDivElement>(null);

  // 各容器實際開啟狀態
  const showQuickPopover = !isMobile && personalizationOpen && appearanceMode === "A";
  const showFloatingWindow = !isMobile && personalizationOpen && appearanceMode === "B";
  const showCenterModal =
    !isMobile &&
    (settingsModalOpen || (personalizationOpen && appearanceMode === "C"));
  const showMobileSheet = isMobile && (personalizationOpen || settingsModalOpen);

  const quickPresence = usePresence(showQuickPopover, 160);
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

  const handleSelectMode = (next: V2AppearanceMode) => {
    setAppearanceMode(next);
    const meta = APPEARANCE_MODE_META[next];
    if (next === "D") {
      setPersonalizationOpen(false);
      setSettingsModalOpen(false);
      navigate("/settings");
    } else if (next === "C") {
      openSettingsModal(settingsTab === "system" ? "surface" : settingsTab);
    } else {
      setSettingsModalOpen(false);
      setPersonalizationOpen(true);
    }
    toast(`已切換至模式 ${next}：${meta.name}`, { duration: 1800 });
  };

  // 模式 A（Popover）與模式 B（浮動窗）的無暗幕點空白秒關
  useEffect(() => {
    if (!showQuickPopover && !showFloatingWindow) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (isSafeExternalTarget(target)) return;
      if (showQuickPopover && popoverRef.current && !popoverRef.current.contains(target)) {
        setPersonalizationOpen(false);
      }
      if (showFloatingWindow && floatingRef.current && !floatingRef.current.contains(target)) {
        setPersonalizationOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [showQuickPopover, showFloatingWindow, setPersonalizationOpen]);

  // 關閉浮動窗時重設偏移免得跑出視窗
  useEffect(() => {
    if (!showFloatingWindow) {
      setFloatOffset({ x: 0, y: 0 });
    }
  }, [showFloatingWindow]);

  // 模式 B 標題列拖曳手勢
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

  // 共用純 Icon 動作列（按住對比 / 回復預設 / 關閉）
  const renderActionIcons = (onClose: () => void, showPeekHint = false) => (
    <div className="flex items-center gap-0.5 shrink-0">
      <V2Tooltip
        label={isZh ? "按住對比預設" : "Hold to compare"}
        desc={showPeekHint ? "放開即恢復，按住可同時透視背景" : "放開即恢復目前外觀"}
        side="bottom"
      >
        <button
          type="button"
          aria-label={isZh ? "按住對比預設" : "Hold to compare"}
          onPointerDown={startCompareDefault}
          onPointerUp={endCompareDefault}
          onPointerLeave={endCompareDefault}
          onPointerCancel={endCompareDefault}
          className="grid size-7 place-items-center rounded-md transition-colors cursor-pointer select-none"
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

  return createPortal(
    <>
      {/* ==================== 模式 A：右上無暗幕控制中心 Popover ==================== */}
      {quickPresence.mounted && (
        <div
          ref={popoverRef}
          role="dialog"
          aria-label={isZh ? "外觀快調" : "Quick Appearance"}
          data-state={quickPresence.state}
          data-testid="appearance-popover-A"
          className="v2-popover-surface fixed right-4 top-[58px] z-[92] flex w-[356px] max-w-[calc(100vw-24px)] max-h-[calc(100dvh-76px)] flex-col overflow-hidden rounded-xl"
          style={{
            background: "color-mix(in srgb, var(--v2-popover) 95%, transparent)",
            backdropFilter: "blur(24px)",
            WebkitBackdropFilter: "blur(24px)",
            border: "1px solid var(--v2-border-strong)",
            boxShadow: "0 20px 56px rgba(0, 0, 0, 0.78)",
          }}
        >
          <div
            className="flex shrink-0 items-center justify-between gap-2 px-3.5 py-2.5"
            style={{ borderBottom: "1px solid var(--v2-border)" }}
          >
            <div className="flex items-center gap-2 min-w-0">
              <SlidersHorizontal className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
              <span className="text-t3 font-semibold text-foreground truncate">
                {isZh ? "外觀快調" : "Appearance"}
              </span>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              <AppearanceModeSwitcher onSelectMode={handleSelectMode} compact />
              {renderActionIcons(() => setPersonalizationOpen(false))}
            </div>
          </div>

          <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-3.5">
            <QuickAppearanceControls
              onOpenFullSettings={() => openSettingsModal("surface")}
            />
          </div>
        </div>
      )}

      {/* ==================== 模式 B：可拖曳無暗幕浮動工具窗 ==================== */}
      {floatPresence.mounted && (
        <div
          ref={floatingRef}
          role="dialog"
          aria-label={isZh ? "外觀工具窗" : "Appearance Inspector"}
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
          {/* 可拖曳標題列 */}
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
                {isZh ? "外觀個人化" : "Appearance"}
              </span>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              <AppearanceModeSwitcher onSelectMode={handleSelectMode} compact />
              {renderActionIcons(() => setPersonalizationOpen(false))}
            </div>
          </div>

          {/* 4 分頁膠囊 */}
          <div
            className="grid shrink-0 grid-cols-4 px-3 pt-1"
            style={{ borderBottom: "1px solid var(--v2-border)" }}
            role="tablist"
          >
            {APPEARANCE_TABS.map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setTab(item.id)}
                  className="relative flex items-center justify-center gap-1.5 py-2 text-t2 font-medium transition-colors cursor-pointer"
                  style={{ color: active ? "var(--v2-fg)" : "var(--v2-muted)" }}
                >
                  <Icon className="size-3.5 shrink-0" style={{ color: active ? "var(--v2-accent)" : undefined }} />
                  <span>{isZh ? item.labelZh : item.labelEn}</span>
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

          <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-4 py-4">
            <FullAppearanceTabContent tab={tab} />
          </div>
        </div>
      )}

      {/* ==================== 模式 C（及模式 A 進階）：統一置中雙欄設定視窗 ==================== */}
      {modalPresence.mounted && (
        <div
          className="fixed inset-0 z-[94] flex items-center justify-center p-4 sm:p-6"
          role="dialog"
          aria-modal="true"
          aria-label={isZh ? "系統與外觀設定" : "Settings"}
          data-testid="settings-center-modal"
        >
          {/* 點擊窗外空白處立即關閉；拖動滑桿透視預覽時自動隱去暗幕 */}
          <div
            data-state={modalPresence.state}
            onClick={() => {
              setSettingsModalOpen(false);
              setPersonalizationOpen(false);
            }}
            className="v2-backdrop fixed inset-0 cursor-pointer"
            style={{
              background: isPeekingModal ? "rgba(0,0,0,0)" : "rgba(0,0,0,0.58)",
              backdropFilter: isPeekingModal ? "none" : "blur(4px)",
              transition: "background-color 180ms ease, opacity var(--v2-motion-ms) var(--v2-ease-out)",
            }}
          />

          <div
            data-state={modalPresence.state}
            className="v2-modal-surface relative z-10 flex w-full max-w-[840px] h-[min(82dvh,660px)] overflow-hidden rounded-2xl"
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
              className="flex w-[204px] shrink-0 flex-col p-3"
              style={{
                background: "rgba(0,0,0,0.22)",
                borderRight: "1px solid var(--v2-border)",
              }}
            >
              <div className="flex items-center gap-2 px-2 pb-3 mb-2" style={{ borderBottom: "1px solid var(--v2-border)" }}>
                <SlidersHorizontal className="size-4" style={{ color: "var(--v2-accent)" }} />
                <span className="text-sm font-semibold text-foreground">
                  {isZh ? "設定中心" : "Settings"}
                </span>
              </div>

              <nav className="space-y-0.5 flex-1">
                {SETTINGS_NAV.map((item) => {
                  const Icon = item.icon;
                  const active = settingsTab === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setSettingsTab(item.id)}
                      className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-t2 font-medium transition-colors cursor-pointer"
                      style={{
                        background: active ? "var(--v2-accent-soft)" : "transparent",
                        color: active ? "var(--v2-fg)" : "var(--v2-muted)",
                        border: active ? "1px solid var(--v2-accent-ring)" : "1px solid transparent",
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

              <div className="pt-2 text-t1 text-muted-foreground/75 px-2">
                拖動滑桿可透視底層畫面
              </div>
            </aside>

            {/* 右欄主內容 */}
            <div className="flex min-w-0 flex-1 flex-col">
              <div
                className="flex shrink-0 items-center justify-between gap-2 px-5 py-3"
                style={{ borderBottom: "1px solid var(--v2-border)" }}
              >
                <h2 className="text-sm font-semibold text-foreground truncate">
                  {(() => {
                    const found = SETTINGS_NAV.find((n) => n.id === settingsTab);
                    return found ? (isZh ? found.labelZh : found.labelEn) : "設定";
                  })()}
                </h2>
                <div className="flex items-center gap-2 shrink-0">
                  <AppearanceModeSwitcher onSelectMode={handleSelectMode} compact />
                  {renderActionIcons(() => {
                    setSettingsModalOpen(false);
                    setPersonalizationOpen(false);
                  }, true)}
                </div>
              </div>

              <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-5 py-4">
                {settingsTab === "system" ? (
                  <SystemSettingsContent />
                ) : (
                  <FullAppearanceTabContent
                    tab={settingsTab}
                    onDragStateChange={setSliderPeeking}
                  />
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ==================== 手機端原生底部工作表 Bottom Sheet ==================== */}
      {sheetPresence.mounted && (
        <div
          className="fixed inset-0 z-[94] flex flex-col justify-end"
          role="dialog"
          aria-modal="true"
          aria-label={isZh ? "外觀個人化" : "Appearance"}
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
            className="v2-sheet-surface relative z-10 flex w-full max-h-[84dvh] flex-col overflow-hidden rounded-t-2xl"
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
              <span className="text-sm font-semibold text-foreground">
                {isZh ? "外觀個人化" : "Appearance"}
              </span>
              {renderActionIcons(() => {
                setPersonalizationOpen(false);
                setSettingsModalOpen(false);
              })}
            </div>

            <div
              className="grid shrink-0 grid-cols-4 px-2 pt-1"
              style={{ borderBottom: "1px solid var(--v2-border)" }}
              role="tablist"
            >
              {APPEARANCE_TABS.map((item) => {
                const Icon = item.icon;
                const active = tab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setTab(item.id)}
                    className="relative flex items-center justify-center gap-1 py-2 text-t2 font-medium"
                    style={{ color: active ? "var(--v2-fg)" : "var(--v2-muted)" }}
                  >
                    <Icon className="size-3.5" style={{ color: active ? "var(--v2-accent)" : undefined }} />
                    <span>{isZh ? item.labelZh : item.labelEn}</span>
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

            <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-4 py-4">
              <FullAppearanceTabContent tab={tab} />
            </div>
          </div>
        </div>
      )}
    </>,
    document.body
  );
}
