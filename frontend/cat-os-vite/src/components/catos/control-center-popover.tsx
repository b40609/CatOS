import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "@tanstack/react-router";
import {
  Check,
  ChevronRight,
  FlaskConical,
  LayoutGrid,
  PanelBottom,
  Pin,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import { useIsMobile } from "@/hooks/use-mobile";
import {
  ACCENT_PALETTE,
  COLOR_CONVENTIONS,
  SURFACE_PALETTE,
  usePersonalOs,
  type AccentColor,
  type ColorConvention,
  type FontScale,
  type PinnedTopControl,
  type SurfaceTone,
} from "@/state/personalOsStore";
import { useLayoutStore } from "@/state/layoutStore";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

const QUICK_SURFACES: SurfaceTone[] = ["oled", "noir", "carbon", "titanium"];
const QUICK_ACCENTS: AccentColor[] = ["amber", "gold", "cyan", "emerald", "blue", "violet", "rose", "silver"];
const QUICK_CONVS: { id: ColorConvention; labelZh: string; labelEn: string }[] = [
  { id: "green-up", labelZh: "綠漲紅跌", labelEn: "Green Up" },
  { id: "red-up", labelZh: "紅漲綠跌", labelEn: "Red Up" },
  { id: "blue-up", labelZh: "藍漲珊瑚", labelEn: "Blue Up" },
];
const QUICK_SCALES: { id: FontScale; labelZh: string; labelEn: string }[] = [
  { id: "compact-92", labelZh: "緊湊", labelEn: "Compact" },
  { id: "standard-100", labelZh: "標準", labelEn: "Standard" },
  { id: "relaxed-112", labelZh: "舒適", labelEn: "Relaxed" },
];
const PIN_ITEMS: { id: PinnedTopControl; labelZh: string; labelEn: string }[] = [
  { id: "refresh", labelZh: "刷新帳戶", labelEn: "Refresh" },
  { id: "layout", labelZh: "桌面切換", labelEn: "Desktop" },
  { id: "showcase", labelZh: "預覽模式", labelEn: "Preview" },
];

const tileRailCls = "grid gap-0.5 rounded-md border border-border bg-background/80 p-0.5";
const tabBtnCls = (active: boolean) =>
  cn(
    "h-7 rounded border text-t2 font-medium transition-colors cursor-pointer flex items-center justify-center gap-1.5",
    active
      ? "border-primary/50 bg-primary/15 text-primary font-semibold"
      : "border-transparent text-muted-foreground hover:bg-white/[0.04] hover:text-foreground",
  );

/**
 * CatOS 控制中心（仿 macOS Control Center 模組磚塊，但全面採用 7777 6px 髮絲線語言）
 * - 收斂頂列繁雜按鈕：桌面排版、主題輔色、看盤色彩、密度、狀態列與「釘選到頂列」全收於此單一入口
 */
export function ControlCenterPopover() {
  const [isOpen, setIsOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const sheetRef = useRef<HTMLDivElement>(null);
  const isMobile = useIsMobile();
  const { language, setLanguage } = useI18n();
  const isZh = language === "zh-TW";

  const {
    surfaceTone,
    accentColor,
    colorConvention,
    fontScale,
    interfaceMode,
    overviewLayout,
    showStatusBar,
    pinnedTopControls,
    setSurfaceTone,
    setAccentColor,
    setColorConvention,
    setFontScale,
    setInterfaceMode,
    setOverviewLayout,
    setShowStatusBar,
    togglePinnedTopControl,
  } = usePersonalOs();

  const { applyLayoutPreset } = useLayoutStore();
  const { enabled: showcaseEnabled, toggle: toggleShowcase } = useShowcaseMode();

  useEffect(() => {
    const openFromEvent = () => setIsOpen(true);
    window.addEventListener("catos-open-control-center", openFromEvent);
    return () => window.removeEventListener("catos-open-control-center", openFromEvent);
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        wrapRef.current &&
        !wrapRef.current.contains(target) &&
        (!sheetRef.current || !sheetRef.current.contains(target))
      ) {
        setIsOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setIsOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [isOpen]);

  const panelBody = (
    <div
      ref={sheetRef}
      role="dialog"
      aria-label={isZh ? "CatOS 控制中心" : "CatOS Control Center"}
      className={cn(
        isMobile
          ? "relative z-10 w-full max-h-[84dvh] overflow-y-auto overscroll-contain rounded-t-2xl border-t border-white/[0.12] bg-popover px-4 pt-2.5 pb-[max(1.5rem,env(safe-area-inset-bottom))] shadow-2xl space-y-3"
          : "absolute right-0 top-10 z-50 w-[344px] max-w-[calc(100vw-20px)] max-h-[82dvh] overflow-y-auto rounded-md border border-border bg-popover/98 p-3 shadow-[0_24px_64px_rgba(0,0,0,0.88)] backdrop-blur-xl space-y-2.5 [overscroll-behavior:contain]",
      )}
    >
      {isMobile && <div className="mx-auto mb-0.5 h-1 w-9 rounded-full bg-white/20" aria-hidden="true" />}
      {/* 標頭 */}
      <div className="flex items-center justify-between border-b border-border/70 pb-2">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="size-3.5 text-primary" />
          <span className="text-t3 font-semibold text-foreground">
            {isZh ? "CatOS 控制中心" : "CatOS Control Center"}
          </span>
        </div>
        {isMobile ? (
          <button
            type="button"
            onClick={() => setIsOpen(false)}
            aria-label={isZh ? "關閉控制中心" : "Close control center"}
            className="touch-hit grid size-8 place-items-center rounded-full bg-white/[0.07] text-muted-foreground hover:text-foreground cursor-pointer"
          >
            <X className="size-4" />
          </button>
        ) : (
          <span className="font-mono text-t1 text-muted-foreground">OS PERSONALIZATION</span>
        )}
      </div>

      {/* 磚塊 1：桌面工作區排版（僅桌機顯示） */}
      {!isMobile && (
        <div className="rounded-md border border-border/80 bg-surface p-2.5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-t2 font-semibold text-foreground">
              {isZh ? "桌面工作區排版" : "Desktop Workspace"}
            </span>
            {overviewLayout === "workspace" && (
              <button
                type="button"
                onClick={() => applyLayoutPreset("tsplit")}
                className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 font-mono text-t1 text-muted-foreground hover:border-primary/45 hover:text-foreground cursor-pointer"
              >
                <RotateCcw className="size-3" />
                重設多窗
              </button>
            )}
          </div>
          <div className={cn(tileRailCls, "grid-cols-2")}>
            <button
              type="button"
              onClick={() => setOverviewLayout("focus")}
              className={tabBtnCls(overviewLayout === "focus")}
            >
              <Sparkles className="size-3" />
              <span>{isZh ? "流式聚焦桌面" : "Focus Flow"}</span>
            </button>
            <button
              type="button"
              onClick={() => setOverviewLayout("workspace")}
              className={tabBtnCls(overviewLayout === "workspace")}
            >
              <LayoutGrid className="size-3" />
              <span>{isZh ? "多窗分割工作台" : "Multi-Pane OS"}</span>
            </button>
          </div>
        </div>
      )}

      {/* 磚塊 2：主題底色 ＋ 強調色 */}
      <div className="rounded-md border border-border/80 bg-surface p-2.5 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-t2 font-semibold text-foreground">{isZh ? "畫布與強調色" : "Surface & Accent"}</span>
          <span className="font-mono text-t1 text-muted-foreground">
            {SURFACE_PALETTE[surfaceTone]?.nameEn}
          </span>
        </div>
        <div className="grid grid-cols-4 gap-1.5">
          {QUICK_SURFACES.map((tone) => {
            const surf = SURFACE_PALETTE[tone];
            const active = surfaceTone === tone;
            return (
              <button
                key={tone}
                type="button"
                onClick={() => setSurfaceTone(tone)}
                className={cn(
                  "flex flex-col items-center gap-1 rounded border p-1.5 transition-colors cursor-pointer",
                  active ? "border-primary/60 bg-primary/12" : "border-border/70 bg-background/50 hover:border-border",
                )}
              >
                <span
                  className="flex h-4 w-full items-end rounded-xs border p-0.5"
                  style={{ backgroundColor: surf.bg, borderColor: surf.border }}
                >
                  <span className="h-1.5 w-2/3 rounded-xs" style={{ backgroundColor: surf.surface }} />
                </span>
                <span className="text-t1 font-medium text-foreground/90 truncate">
                  {tone === "oled" ? "純黑" : tone === "noir" ? "黑曜" : tone === "carbon" ? "碳纖" : "冷鈦"}
                </span>
              </button>
            );
          })}
        </div>
        <div className="grid grid-cols-8 gap-1.5">
          {QUICK_ACCENTS.map((key) => {
            const item = ACCENT_PALETTE[key];
            const active = accentColor === key;
            return (
              <button
                key={key}
                type="button"
                title={item.nameZh}
                aria-label={item.nameZh}
                onClick={() => setAccentColor(key)}
                className={cn(
                  "grid h-7 md:h-6 place-items-center rounded border transition-transform cursor-pointer",
                  active ? "border-foreground scale-105" : "border-transparent hover:scale-105",
                )}
                style={{ backgroundColor: item.hex }}
              >
                {active && <Check className="size-3" strokeWidth={3} style={{ color: item.foreground }} />}
              </button>
            );
          })}
        </div>
      </div>

      {/* 磚塊 3：看盤色彩與字級密度 */}
      <div className="rounded-md border border-border/80 bg-surface p-2.5 space-y-2">
        <div className="text-t2 font-semibold text-foreground">{isZh ? "漲跌慣例與密度" : "Market Colors & Density"}</div>
        <div className={cn(tileRailCls, "grid-cols-3")}>
          {QUICK_CONVS.map((conv) => {
            const active = colorConvention === conv.id;
            const meta = COLOR_CONVENTIONS[conv.id];
            return (
              <button
                key={conv.id}
                type="button"
                onClick={() => setColorConvention(conv.id)}
                className={cn(tabBtnCls(active), isMobile && "h-9")}
              >
                <span className="inline-flex items-center gap-0.5">
                  <span className="size-1.5 rounded-xs" style={{ backgroundColor: meta.upHex }} />
                  <span className="size-1.5 rounded-xs" style={{ backgroundColor: meta.downHex }} />
                </span>
                <span>{isZh ? conv.labelZh : conv.labelEn}</span>
              </button>
            );
          })}
        </div>
        <div className={cn(tileRailCls, "grid-cols-3")}>
          {QUICK_SCALES.map((sc) => (
            <button
              key={sc.id}
              type="button"
              onClick={() => setFontScale(sc.id)}
              className={cn(tabBtnCls(fontScale === sc.id), isMobile && "h-9")}
            >
              {isZh ? sc.labelZh : sc.labelEn}
            </button>
          ))}
        </div>
      </div>

      {/* 磚塊 4：系統選項（手機僅保留有效切換，桌機保留狀態列、側欄與頂列釘選） */}
      <div className="rounded-md border border-border/80 bg-surface p-2.5 space-y-2.5">
        {isMobile ? (
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={toggleShowcase}
              className={cn(
                "flex h-10 items-center justify-between rounded border px-2.5 text-t2 transition-colors cursor-pointer",
                showcaseEnabled
                  ? "border-primary/50 bg-primary/12 text-primary font-semibold"
                  : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground",
              )}
            >
              <span className="inline-flex items-center gap-1.5">
                <FlaskConical className="size-3.5" />
                <span>預覽假資料</span>
              </span>
              <span className="font-mono text-t1">{showcaseEnabled ? "ON" : "OFF"}</span>
            </button>
            <div className={cn(tileRailCls, "grid-cols-2 h-10 items-center")}>
              <button type="button" onClick={() => setLanguage("zh-TW")} className={cn(tabBtnCls(language === "zh-TW"), "h-8")}>
                繁中
              </button>
              <button type="button" onClick={() => setLanguage("en")} className={cn(tabBtnCls(language === "en"), "h-8")}>
                EN
              </button>
            </div>
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                onClick={() => setShowStatusBar(!showStatusBar)}
                className={cn(
                  "flex items-center justify-between rounded border px-2.5 py-1.5 text-t2 transition-colors cursor-pointer",
                  showStatusBar
                    ? "border-primary/50 bg-primary/12 text-primary font-semibold"
                    : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground",
                )}
              >
                <span className="inline-flex items-center gap-1.5">
                  <PanelBottom className="size-3.5" />
                  <span>底部狀態列</span>
                </span>
                <span className="font-mono text-t1">{showStatusBar ? "ON" : "OFF"}</span>
              </button>

              <button
                type="button"
                onClick={toggleShowcase}
                className={cn(
                  "flex items-center justify-between rounded border px-2.5 py-1.5 text-t2 transition-colors cursor-pointer",
                  showcaseEnabled
                    ? "border-primary/50 bg-primary/12 text-primary font-semibold"
                    : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground",
                )}
              >
                <span className="inline-flex items-center gap-1.5">
                  <FlaskConical className="size-3.5" />
                  <span>預覽假資料</span>
                </span>
                <span className="font-mono text-t1">{showcaseEnabled ? "ON" : "OFF"}</span>
              </button>
            </div>

            <div className="grid grid-cols-2 gap-1.5">
              <div className={cn(tileRailCls, "grid-cols-2")}>
                <button
                  type="button"
                  onClick={() => setInterfaceMode("pro")}
                  className={tabBtnCls(interfaceMode === "pro")}
                >
                  全模組
                </button>
                <button
                  type="button"
                  onClick={() => setInterfaceMode("lite")}
                  className={tabBtnCls(interfaceMode === "lite")}
                >
                  自訂側欄
                </button>
              </div>
              <div className={cn(tileRailCls, "grid-cols-2")}>
                <button type="button" onClick={() => setLanguage("zh-TW")} className={tabBtnCls(language === "zh-TW")}>
                  繁中
                </button>
                <button type="button" onClick={() => setLanguage("en")} className={tabBtnCls(language === "en")}>
                  EN
                </button>
              </div>
            </div>

            {/* 仿 macOS Menu Bar：自訂釘選到頂列 */}
            <div className="space-y-1.5 border-t border-border/60 pt-2">
              <div className="flex items-center justify-between text-t1 text-muted-foreground">
                <span className="inline-flex items-center gap-1 font-medium text-foreground/85">
                  <Pin className="size-3 text-primary" />
                  {isZh ? "釘選快捷到頂列" : "Pin to Top Bar"}
                </span>
                <span className="font-mono">{pinnedTopControls.length}/3</span>
              </div>
              <div className="grid grid-cols-3 gap-1">
                {PIN_ITEMS.map((item) => {
                  const pinned = pinnedTopControls.includes(item.id);
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => togglePinnedTopControl(item.id)}
                      className={cn(
                        "h-7 rounded border px-2 text-t1 font-medium transition-colors cursor-pointer truncate",
                        pinned
                          ? "border-primary/50 bg-primary/15 text-primary font-semibold"
                          : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground",
                      )}
                    >
                      {isZh ? item.labelZh : item.labelEn}
                    </button>
                  );
                })}
              </div>
            </div>
          </>
        )}
      </div>

      <Link
        to="/settings"
        onClick={() => setIsOpen(false)}
        className="flex h-10 md:h-8 items-center justify-between rounded-md border border-border/60 bg-surface px-3 md:px-2.5 text-t2 font-medium text-muted-foreground transition-colors hover:border-primary/45 hover:text-foreground"
      >
        <span>{isZh ? "前往完整作業系統設定（字體 · 頭像 · 模組）" : "Full OS Settings"}</span>
        <ChevronRight className="size-3.5 shrink-0" />
      </Link>
    </div>
  );

  return (
    <div ref={wrapRef} className="relative inline-flex items-center select-none">
      <button
        type="button"
        onClick={() => setIsOpen((v) => !v)}
        aria-expanded={isOpen}
        aria-label={isZh ? "CatOS 控制中心" : "CatOS Control Center"}
        title={isZh ? "CatOS 控制中心（桌面排版 · 主題 · 釘選快捷）" : "CatOS Control Center"}
        className={cn(
          "touch-hit relative grid size-8 place-items-center rounded-md border transition-colors cursor-pointer outline-none focus-visible:ring-1 focus-visible:ring-primary/60",
          isOpen
            ? "border-primary/50 bg-primary/15 text-primary"
            : "border-transparent text-foreground/85 hover:border-border hover:bg-white/[0.06] hover:text-foreground",
        )}
      >
        <SlidersHorizontal className="size-4" strokeWidth={1.8} />
      </button>

      {isOpen &&
        (isMobile && typeof document !== "undefined"
          ? createPortal(
              <div className="fixed inset-0 z-50 flex flex-col justify-end">
                <div
                  onClick={() => setIsOpen(false)}
                  className="fixed inset-0 bg-black/65 backdrop-blur-xs"
                />
                {panelBody}
              </div>,
              document.body,
            )
          : panelBody)}
    </div>
  );
}
