import { Check, LayoutGrid, Palette, Sliders, Sparkles, TrendingUp, Type } from "lucide-react";
import {
  ACCENT_PALETTE,
  COLOR_CONVENTIONS,
  FONT_FAMILIES,
  FONT_SCALES,
  SURFACE_PALETTE,
  THEME_PRESETS,
  usePersonalOs,
  type AccentColor,
  type ColorConvention,
  type FontFamily,
  type FontScale,
  type SurfaceTone,
} from "@/state/personalOsStore";
import { cn } from "@/lib/utils";

const SURFACE_KEYS: SurfaceTone[] = ["oled", "noir", "carbon", "titanium", "midnight", "emerald-dark"];
const ACCENT_KEYS: AccentColor[] = ["amber", "gold", "cyan", "emerald", "blue", "violet", "rose", "silver"];
const CONV_KEYS: ColorConvention[] = ["green-up", "red-up", "blue-up", "gold-up"];
const FONT_KEYS: FontFamily[] = ["plex", "sf-pro", "jetbrains", "space-grotesk"];
const SCALE_KEYS: FontScale[] = ["compact-85", "compact-92", "standard-100", "relaxed-112", "large-125"];

export function OsPersonalizationPanel() {
  const {
    surfaceTone,
    accentColor,
    colorConvention,
    fontFamily,
    fontScale,
    overviewLayout,
    setSurfaceTone,
    setAccentColor,
    setColorConvention,
    setFontFamily,
    setFontScale,
    setOverviewLayout,
    applyPreset,
  } = usePersonalOs();

  const currentAccent = ACCENT_PALETTE[accentColor];
  const currentSurface = SURFACE_PALETTE[surfaceTone];
  const currentConv = COLOR_CONVENTIONS[colorConvention];

  return (
    <div className="space-y-4" data-testid="os-personalization-panel">
      {/* 即時 OS 桌面預覽條（Win11 個人化即時回饋） */}
      <div className="rounded border border-border bg-background/80 p-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <div className="flex items-center gap-2">
              <span
                className="inline-block size-2.5 rounded-full shrink-0"
                style={{ backgroundColor: currentAccent.hex }}
              />
              <span className="text-xs font-semibold text-foreground">
                {currentSurface.nameZh} · {currentAccent.nameZh}
              </span>
              <span className="rounded border border-border bg-surface-raised px-1.5 py-0.5 font-mono text-t1 text-muted-foreground">
                {currentConv.nameZh.split(" ")[0]}
              </span>
            </div>
            <p className="text-t2 text-muted-foreground">
              深色黑灰白底座與自選輔色即時套用至全站控制項、表格焦點與 K 線圖表畫布，自動保存於本機。
            </p>
          </div>
          <div className="flex items-center gap-2 font-mono text-t2 shrink-0">
            <span className="rounded bg-primary px-2.5 py-1 font-semibold text-primary-foreground">
              主按鈕預覽
            </span>
            <span className="rounded border border-border bg-surface px-2 py-1 num text-up">
              +14.82%
            </span>
            <span className="rounded border border-border bg-surface px-2 py-1 num text-down">
              -3.40%
            </span>
          </div>
        </div>
      </div>

      {/* 作業系統桌面與工作區排版（CatOS 量化作業系統特色） */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
            <LayoutGrid className="size-3.5 text-primary" />
            工作區桌面排版（總覽模式）
          </span>
          <span className="text-t1 font-mono text-muted-foreground">作業系統個人化 · 立即生效</span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {(
            [
              {
                id: "focus" as const,
                title: "流式聚焦桌面（預設）",
                sub: "FOCUS DESKTOP",
                desc: "黃金比例 7:5 固定佈局：頂部判讀條、雙欄髮絲帳本權益卡、五視角環圈與我的策略實例，開站零調整。",
                icon: Sparkles,
              },
              {
                id: "workspace" as const,
                title: "多窗分割工作台",
                sub: "MULTI-PANE OS",
                desc: "自由拖曳卡片順序、調整窗格比例、收合／開啟模組卡片並記憶個人化桌面佈局。",
                icon: LayoutGrid,
              },
            ]
          ).map((item) => {
            const active = overviewLayout === item.id;
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setOverviewLayout(item.id)}
                className={cn(
                  "flex items-start gap-2.5 rounded-md border p-3 text-left transition-colors cursor-pointer",
                  active
                    ? "border-primary/60 bg-primary/12 text-foreground"
                    : "border-border/70 bg-background/50 text-muted-foreground hover:border-border hover:bg-surface-raised/60",
                )}
              >
                <span
                  className={cn(
                    "mt-0.5 grid size-7 shrink-0 place-items-center rounded border",
                    active ? "border-primary/50 bg-primary/15 text-primary" : "border-border/70 bg-surface text-muted-foreground",
                  )}
                >
                  <Icon className="size-3.5" />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-foreground">{item.title}</span>
                    {active && <Check className="size-3.5 shrink-0 text-primary" />}
                  </div>
                  <div className="mt-0.5 font-mono text-t1 text-muted-foreground">{item.sub}</div>
                  <p className="mt-1 text-t1 leading-relaxed text-muted-foreground">{item.desc}</p>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* 一鍵作業系統主題預設 */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
            <Palette className="size-3.5 text-primary" />
            作業系統主題預設
          </span>
          <span className="text-t1 font-mono text-muted-foreground">點選即切換</span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
          {THEME_PRESETS.map((preset) => {
            const pSurf = SURFACE_PALETTE[preset.surfaceTone];
            const pAcc = ACCENT_PALETTE[preset.accentColor];
            const active =
              surfaceTone === preset.surfaceTone &&
              accentColor === preset.accentColor &&
              colorConvention === preset.colorConvention;
            return (
              <button
                key={preset.id}
                type="button"
                onClick={() => applyPreset(preset.id)}
                className={cn(
                  "flex items-start gap-2.5 rounded border p-2.5 text-left transition-colors cursor-pointer",
                  active
                    ? "border-primary bg-primary/10"
                    : "border-border/70 bg-background/40 hover:border-border hover:bg-surface-raised/60",
                )}
              >
                <div
                  className="mt-0.5 flex size-8 shrink-0 flex-col justify-between rounded border p-1"
                  style={{ backgroundColor: pSurf.bg, borderColor: pSurf.border }}
                >
                  <div className="h-1.5 w-full rounded-xs" style={{ backgroundColor: pSurf.surface }} />
                  <div className="h-1.5 w-3/5 rounded-xs" style={{ backgroundColor: pAcc.hex }} />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-1">
                    <span className="truncate text-xs font-semibold text-foreground">{preset.nameZh}</span>
                    {active && <Check className="size-3.5 shrink-0 text-primary" />}
                  </div>
                  <p className="mt-0.5 line-clamp-2 text-t1 text-muted-foreground">{preset.descZh}</p>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* 雙欄細部自訂：深色基底 + 自選輔色 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 pt-1 border-t border-border/50">
        <div className="space-y-2">
          <span className="text-xs font-semibold text-foreground block">深色黑灰白基底（Surface）</span>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
            {SURFACE_KEYS.map((key) => {
              const item = SURFACE_PALETTE[key];
              const active = surfaceTone === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSurfaceTone(key)}
                  className={cn(
                    "flex items-center gap-2 rounded border px-2.5 py-2 text-left transition-colors cursor-pointer",
                    active ? "border-primary bg-primary/10" : "border-border/60 bg-background/40 hover:bg-surface-raised/50",
                  )}
                >
                  <span
                    className="size-4 shrink-0 rounded-sm border"
                    style={{ backgroundColor: item.bg, borderColor: item.border }}
                  />
                  <span className="truncate text-t2 font-medium text-foreground">{item.nameZh.split(" ")[0]}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="space-y-2">
          <span className="text-xs font-semibold text-foreground block">用戶自選輔色（Accent Color）</span>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
            {ACCENT_KEYS.map((key) => {
              const item = ACCENT_PALETTE[key];
              const active = accentColor === key;
              return (
                <button
                  key={key}
                  type="button"
                  data-accent-option={key}
                  onClick={() => setAccentColor(key)}
                  className={cn(
                    "flex items-center gap-2 rounded border px-2.5 py-2 text-left transition-colors cursor-pointer",
                    active ? "border-primary bg-primary/10" : "border-border/60 bg-background/40 hover:bg-surface-raised/50",
                  )}
                >
                  <span
                    className="flex size-4 shrink-0 items-center justify-center rounded-full"
                    style={{ backgroundColor: item.hex }}
                  >
                    {active && <Check className="size-2.5" style={{ color: item.foreground }} strokeWidth={3} />}
                  </span>
                  <span className="truncate text-t2 font-medium text-foreground">{item.nameZh}</span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* 三欄交易手感：漲跌色 + 字體家族 + 數據密度 */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-1 border-t border-border/50">
        <div className="space-y-2">
          <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
            <TrendingUp className="size-3.5 text-primary" />
            漲跌色彩慣例
          </span>
          <div className="space-y-1">
            {CONV_KEYS.map((key) => {
              const item = COLOR_CONVENTIONS[key];
              const active = colorConvention === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setColorConvention(key)}
                  className={cn(
                    "flex w-full items-center justify-between rounded border px-2.5 py-1.5 text-left text-t2 transition-colors cursor-pointer",
                    active ? "border-primary bg-primary/10 text-foreground" : "border-border/60 bg-background/40 text-muted-foreground hover:text-foreground",
                  )}
                >
                  <span className="truncate">{item.nameZh}</span>
                  <span className="flex items-center gap-1 shrink-0 ml-2">
                    <span className="size-2.5 rounded-full" style={{ backgroundColor: item.upHex }} />
                    <span className="size-2.5 rounded-full" style={{ backgroundColor: item.downHex }} />
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="space-y-2">
          <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
            <Type className="size-3.5 text-primary" />
            終端字體家族
          </span>
          <div className="space-y-1">
            {FONT_KEYS.map((key) => {
              const item = FONT_FAMILIES[key];
              const active = fontFamily === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setFontFamily(key)}
                  className={cn(
                    "flex w-full items-center justify-between rounded border px-2.5 py-1.5 text-left text-t2 transition-colors cursor-pointer",
                    active ? "border-primary bg-primary/10 text-foreground" : "border-border/60 bg-background/40 text-muted-foreground hover:text-foreground",
                  )}
                >
                  <span className="truncate">{item.nameZh}</span>
                  {active && <Check className="size-3 text-primary shrink-0" />}
                </button>
              );
            })}
          </div>
        </div>

        <div className="space-y-2">
          <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
            <Sliders className="size-3.5 text-primary" />
            介面資訊密度
          </span>
          <div className="space-y-1">
            {SCALE_KEYS.map((key) => {
              const item = FONT_SCALES[key];
              const active = fontScale === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setFontScale(key)}
                  className={cn(
                    "flex w-full items-center justify-between rounded border px-2.5 py-1.5 text-left text-t2 font-mono transition-colors cursor-pointer",
                    active ? "border-primary bg-primary/10 text-foreground" : "border-border/60 bg-background/40 text-muted-foreground hover:text-foreground",
                  )}
                >
                  <span className="truncate">{item.nameZh}</span>
                  <span className="text-t1 text-muted-foreground shrink-0">{item.rootFontSize}</span>
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
