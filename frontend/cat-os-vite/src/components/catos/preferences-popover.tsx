import { useState, useRef, useEffect } from "react";
import { Link } from "@tanstack/react-router";
import { Check, ChevronRight, FlaskConical, Settings } from "lucide-react";
import {
  ACCENT_PALETTE,
  COLOR_CONVENTIONS,
  SURFACE_PALETTE,
  usePersonalOs,
  type AccentColor,
  type ColorConvention,
  type FontScale,
  type SurfaceTone,
} from "@/state/personalOsStore";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

const QUICK_SURFACES: SurfaceTone[] = ["oled", "noir", "carbon", "titanium"];
const QUICK_ACCENTS: AccentColor[] = [
  "amber",
  "gold",
  "cyan",
  "emerald",
  "blue",
  "violet",
  "rose",
  "silver",
];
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

/**
 * 頂列快速外觀與語言偏好浮層（對標 Sentrix 右上「語言 · 主題」面板）
 * - 純淨無框線圓形 icon 觸發，點擊即時調整語言、底座縮圖、8 種輔色、漲跌慣例與字級密度
 */
export function PreferencesPopover() {
  const [isOpen, setIsOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const { language, setLanguage } = useI18n();
  const isZh = language === "zh-TW";

  const {
    surfaceTone,
    accentColor,
    colorConvention,
    fontScale,
    interfaceMode,
    overviewLayout,
    setSurfaceTone,
    setAccentColor,
    setColorConvention,
    setFontScale,
    setInterfaceMode,
    setOverviewLayout,
  } = usePersonalOs();

  const activeAccent = ACCENT_PALETTE[accentColor] || ACCENT_PALETTE.amber;
  const { enabled: showcaseEnabled, toggle: toggleShowcase } = useShowcaseMode();

  useEffect(() => {
    if (!isOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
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

  return (
    <div ref={wrapRef} className="relative inline-flex items-center select-none">
      <button
        type="button"
        onClick={() => setIsOpen((v) => !v)}
        aria-expanded={isOpen}
        aria-label={isZh ? "外觀與語言偏好" : "Appearance & language"}
        title={isZh ? `外觀與語言 · ${activeAccent.nameZh}` : `Appearance · ${activeAccent.nameEn}`}
        className={cn(
          "touch-hit relative grid size-8 place-items-center rounded-md border transition-colors cursor-pointer outline-none focus-visible:ring-1 focus-visible:ring-primary/60",
          isOpen
            ? "border-primary/50 bg-primary/15 text-primary"
            : "border-transparent text-foreground/80 hover:border-border hover:bg-white/[0.06] hover:text-foreground"
        )}
      >
        <Settings className="size-4" strokeWidth={1.75} />
      </button>

      {isOpen && (
        <div
          role="dialog"
          aria-label={isZh ? "外觀與語言設定" : "Appearance settings"}
          className="fixed inset-x-3 top-[calc(3.5rem+var(--safe-top))] z-50 max-h-[calc(100dvh-5rem-var(--safe-top))] overflow-y-auto overscroll-contain md:absolute md:inset-x-auto md:right-0 md:top-10 md:w-[316px] md:max-w-[calc(100vw-24px)] rounded-md border border-border bg-popover/98 p-3.5 shadow-[0_24px_64px_rgba(0,0,0,0.85)] backdrop-blur-2xl animate-in fade-in zoom-in-95 duration-150 space-y-3"
        >
          {/* 1. 語言分段 */}
          <div className="space-y-1.5">
            <div className="text-t2 font-medium text-muted-foreground">
              {isZh ? "語言" : "Language"}
            </div>
            <div className="grid grid-cols-2 gap-0.5 rounded-md border border-border bg-background/80 p-0.5">
              {(
                [
                  { id: "zh-TW", label: "繁體中文" },
                  { id: "en", label: "English" },
                ] as const
              ).map((opt) => {
                const active = language === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setLanguage(opt.id)}
                    className={cn(
                      "h-7 rounded border text-t2 font-medium transition-colors cursor-pointer",
                      active
                        ? "border-primary/50 bg-primary/15 text-primary font-semibold"
                        : "border-transparent text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 2. 主題底座迷你預覽格（對標 Sentrix 4 格視覺縮圖） */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-t2 font-medium text-muted-foreground">
                {isZh ? "深色底座" : "Surface"}
              </span>
              <span className="text-t2 text-foreground/80">
                {SURFACE_PALETTE[surfaceTone]?.nameZh.split(" ")[0] ?? surfaceTone}
              </span>
            </div>
            <div className="grid grid-cols-4 gap-2">
              {QUICK_SURFACES.map((key) => {
                const surf = SURFACE_PALETTE[key];
                const active = surfaceTone === key;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setSurfaceTone(key)}
                    className={cn(
                      "group relative flex flex-col items-center gap-1.5 rounded-xl border p-1.5 transition-all cursor-pointer",
                      active
                        ? "border-primary bg-primary/[0.08]"
                        : "border-white/[0.08] bg-white/[0.02] hover:border-white/[0.2]"
                    )}
                  >
                    <div
                      className="relative h-9 w-full overflow-hidden rounded-lg border border-white/[0.1]"
                      style={{ backgroundColor: surf.bg }}
                    >
                      <div
                        className="absolute inset-y-0 left-0 w-3 border-r border-white/[0.08]"
                        style={{ backgroundColor: surf.sidebar }}
                      />
                      <div
                        className="absolute top-1.5 left-4 right-1.5 h-2.5 rounded-xs"
                        style={{ backgroundColor: surf.surface }}
                      />
                      <div
                        className="absolute bottom-1.5 left-4 right-3 h-1.5 rounded-full"
                        style={{ backgroundColor: activeAccent.hex }}
                      />
                    </div>
                    <span
                      className={cn(
                        "text-t1 font-medium leading-none",
                        active ? "text-foreground" : "text-muted-foreground"
                      )}
                    >
                      {key === "oled"
                        ? "純黑"
                        : key === "noir"
                        ? "黑曜"
                        : key === "carbon"
                        ? "碳纖"
                        : "冷鈦"}
                    </span>
                    {active && (
                      <span className="absolute -right-1 -top-1 grid size-4 place-items-center rounded-full bg-primary text-primary-foreground shadow-xs">
                        <Check className="size-2.5" strokeWidth={3} />
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 3. 自選輔色（8 色即時切換） */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-t2 font-medium text-muted-foreground">
                {isZh ? "強調輔色" : "Accent"}
              </span>
              <span className="text-t2 text-foreground/80">
                {isZh ? activeAccent.nameZh : activeAccent.nameEn}
              </span>
            </div>
            <div className="flex items-center justify-between gap-1 rounded-xl bg-white/[0.04] px-2.5 py-2">
              {QUICK_ACCENTS.map((key) => {
                const item = ACCENT_PALETTE[key];
                const active = accentColor === key;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setAccentColor(key)}
                    title={isZh ? item.nameZh : item.nameEn}
                    aria-label={isZh ? item.nameZh : item.nameEn}
                    className={cn(
                      "grid size-6 place-items-center rounded-full transition-transform cursor-pointer",
                      active
                        ? "scale-110 ring-2 ring-white/85 ring-offset-2 ring-offset-popover"
                        : "hover:scale-110 opacity-85 hover:opacity-100"
                    )}
                    style={{ backgroundColor: item.hex }}
                  >
                    {active && (
                      <Check
                        className="size-3"
                        strokeWidth={3}
                        style={{ color: item.foreground }}
                      />
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 4. 漲跌色彩慣例 */}
          <div className="space-y-1.5">
            <div className="text-t2 font-medium text-muted-foreground">
              {isZh ? "漲跌色彩" : "Market colors"}
            </div>
            <div className="grid grid-cols-3 gap-0.5 rounded-md border border-border bg-background/80 p-0.5">
              {QUICK_CONVS.map((conv) => {
                const active = colorConvention === conv.id;
                const meta = COLOR_CONVENTIONS[conv.id];
                return (
                  <button
                    key={conv.id}
                    type="button"
                    onClick={() => setColorConvention(conv.id)}
                    className={cn(
                      "flex h-7 items-center justify-center gap-1.5 rounded border text-t2 font-medium transition-colors cursor-pointer",
                      active
                        ? "border-primary/50 bg-primary/15 text-primary font-semibold"
                        : "border-transparent text-muted-foreground hover:text-foreground"
                    )}
                  >
                    <span className="inline-flex items-center gap-0.5">
                      <span
                        className="size-1.5 rounded-xs"
                        style={{ backgroundColor: meta.upHex }}
                      />
                      <span
                        className="size-1.5 rounded-xs"
                        style={{ backgroundColor: meta.downHex }}
                      />
                    </span>
                    <span>{isZh ? conv.labelZh : conv.labelEn}</span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 5. 字級密度 */}
          <div className="space-y-1.5">
            <div className="text-t2 font-medium text-muted-foreground">
              {isZh ? "介面密度" : "Density"}
            </div>
            <div className="grid grid-cols-3 gap-0.5 rounded-md border border-border bg-background/80 p-0.5">
              {QUICK_SCALES.map((sc) => {
                const active = fontScale === sc.id;
                return (
                  <button
                    key={sc.id}
                    type="button"
                    onClick={() => setFontScale(sc.id)}
                    className={cn(
                      "h-7 rounded border text-t2 font-medium transition-colors cursor-pointer",
                      active
                        ? "border-primary/50 bg-primary/15 text-primary font-semibold"
                        : "border-transparent text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {isZh ? sc.labelZh : sc.labelEn}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 5.2 作業系統桌面排版（流式聚焦 / 多窗工作台） */}
          <div className="space-y-1.5">
            <div className="text-t2 font-medium text-muted-foreground">
              {isZh ? "桌面工作區排版" : "Desktop Layout"}
            </div>
            <div className="grid grid-cols-2 gap-0.5 rounded-md border border-border bg-background/80 p-0.5">
              {(
                [
                  { id: "focus" as const, labelZh: "流式聚焦", labelEn: "Focus Flow" },
                  { id: "workspace" as const, labelZh: "多窗工作台", labelEn: "Multi-Pane OS" },
                ]
              ).map((ly) => {
                const active = overviewLayout === ly.id;
                return (
                  <button
                    key={ly.id}
                    type="button"
                    onClick={() => setOverviewLayout(ly.id)}
                    className={cn(
                      "h-7 rounded border text-t2 font-medium transition-colors cursor-pointer",
                      active
                        ? "border-primary/50 bg-primary/15 text-primary font-semibold"
                        : "border-transparent text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {isZh ? ly.labelZh : ly.labelEn}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 5.5 側欄模組深度 */}
          <div className="space-y-1.5">
            <div className="text-t2 font-medium text-muted-foreground">
              {isZh ? "側欄模組顯示" : "Sidebar Modules"}
            </div>
            <div className="grid grid-cols-2 gap-0.5 rounded-md border border-border bg-background/80 p-0.5">
              {(
                [
                  { id: "pro", labelZh: "完整工作台", labelEn: "Full OS" },
                  { id: "lite", labelZh: "自訂精簡", labelEn: "Custom Lite" },
                ] as const
              ).map((m) => {
                const active = interfaceMode === m.id;
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setInterfaceMode(m.id)}
                    className={cn(
                      "h-7 rounded border text-t2 font-medium transition-colors cursor-pointer",
                      active
                        ? "border-primary/50 bg-primary/15 text-primary font-semibold"
                        : "border-transparent text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {isZh ? m.labelZh : m.labelEn}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 6. 介面預覽假資料開關（設計調校用，預設關閉不碰真實帳務） */}
          <div className="border-t border-white/[0.07] pt-3">
            <button
              type="button"
              role="switch"
              aria-checked={showcaseEnabled}
              onClick={toggleShowcase}
              className="flex w-full items-center justify-between gap-3 rounded-xl bg-white/[0.03] px-2.5 py-2 text-left transition-colors hover:bg-white/[0.06] cursor-pointer"
            >
              <div className="flex items-start gap-2 min-w-0">
                <FlaskConical
                  className={cn(
                    "mt-0.5 size-3.5 shrink-0",
                    showcaseEnabled ? "text-primary" : "text-muted-foreground"
                  )}
                />
                <div className="min-w-0">
                  <div className="text-t2 font-medium text-foreground">
                    {isZh ? "介面預覽假資料" : "UI Preview Dataset"}
                  </div>
                  <div className="text-t1 text-muted-foreground leading-snug">
                    {isZh ? "載入飽滿多策略與回測樣本（非真實帳務）" : "Populate mock data for UI tuning"}
                  </div>
                </div>
              </div>
              <span
                className={cn(
                  "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors",
                  showcaseEnabled ? "bg-primary" : "bg-white/[0.14]"
                )}
              >
                <span
                  className={cn(
                    "inline-block size-3.5 rounded-full bg-background shadow-xs transition-transform",
                    showcaseEnabled ? "translate-x-[18px]" : "translate-x-[3px]"
                  )}
                />
              </span>
            </button>
          </div>

          {/* 7. 底部進階設定入口 */}
          <div className="border-t border-white/[0.07] pt-2">
            <Link
              to="/settings"
              onClick={() => setIsOpen(false)}
              className="flex h-8 items-center justify-between rounded-lg px-2 text-t2 font-medium text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground"
            >
              <span>{isZh ? "前往完整個人化與字體設定" : "All appearance & font settings"}</span>
              <ChevronRight className="size-3.5" />
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}
