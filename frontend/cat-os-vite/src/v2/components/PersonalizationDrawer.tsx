import { useState, useRef, useEffect, type ReactNode } from "react";
import {
  Check,
  ChevronDown,
  Copy,
  Download,
  Eye,
  Image,
  Layers,
  Palette,
  RotateCcw,
  Save,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Type,
  Upload,
  X,
} from "lucide-react";
import {
  BUILTIN_PROFILES,
  CURATED_ACCENT_SWATCHES,
  SWISS_NOIR_DEFAULT,
  applyV2ThemeToDom,
  contrastAgainstDark,
  hexToHsl,
  hslToHex,
  useV2ThemeStore,
  type V2FontFamily,
  type V2SurfaceMaterial,
  type V2ThemeConfig,
  type V2WallpaperStyle,
} from "@/v2/store/v2ThemeStore";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useLayoutStore } from "@/state/layoutStore";
import type { LayoutNode } from "@/lib/layout-tree/types";
import { PrecisionSlider } from "./PrecisionSlider";

type StudioTab = "surface" | "color" | "type" | "profiles";

const MATERIAL_LABEL_ZH: Record<V2SurfaceMaterial, string> = {
  oled: "黑細線 / 霧黑",
  mica: "無框懸浮",
  acrylic: "透感玻璃",
};

const MATERIAL_BADGE_ZH: Record<V2SurfaceMaterial, string> = {
  oled: "黑細線",
  mica: "無框",
  acrylic: "玻璃",
};

function OsSwitch({
  label,
  desc,
  checked,
  onChange,
}: {
  label: string;
  desc?: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3 py-1">
      <div className="min-w-0">
        <div className="text-t3 font-medium text-foreground/90">{label}</div>
        {desc && <div className="text-t1 text-muted-foreground leading-snug">{desc}</div>}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={() => onChange(!checked)}
        className="v2-switch"
      >
        <span className="v2-switch-knob" />
      </button>
    </div>
  );
}

/** 方案 A：常用項在外，細部參數收進可展開的「進階微調」折疊區 */
function AdvancedSection({
  title,
  summary,
  open,
  onToggle,
  children,
}: {
  title: string;
  summary: string;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  return (
    <section
      className="rounded-lg overflow-hidden"
      style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left transition-colors hover:bg-white/[0.03] cursor-pointer"
      >
        <div className="min-w-0">
          <div className="text-t2 font-semibold text-foreground">{title}</div>
          <div className="text-t1 text-muted-foreground truncate mt-0.5">{summary}</div>
        </div>
        <ChevronDown
          className="size-4 shrink-0 text-muted-foreground transition-transform duration-150"
          style={{ transform: open ? "rotate(180deg)" : "rotate(0deg)" }}
        />
      </button>
      {open && (
        <div
          className="px-3.5 pb-4 pt-3 space-y-4"
          style={{ borderTop: "1px solid var(--v2-border)" }}
        >
          {children}
        </div>
      )}
    </section>
  );
}

/** 頂部即時微縮螢幕預覽舞台 */
function LiveOsPreviewStage({ cfg }: { cfg: V2ThemeConfig }) {
  const accentHex = hslToHex(cfg.accentHue, cfg.accentSat, cfg.accentLight);
  const bgHex = hslToHex(cfg.accentHue, Math.round((cfg.tintStrength / 100) * 10), cfg.bgLightness);
  const cardHex = hslToHex(
    cfg.accentHue,
    Math.round((cfg.tintStrength / 100) * 16),
    Math.min(20, cfg.bgLightness + cfg.cardElevation)
  );
  const upColor = cfg.colorConvention === "tw" ? "#F05A67" : "#24C98B";
  const downColor = cfg.colorConvention === "tw" ? "#24C98B" : "#F05A67";

  return (
    <div
      className="relative h-28 w-full overflow-hidden rounded-lg select-none"
      style={{
        background: bgHex,
        border: "1px solid var(--v2-border-strong)",
      }}
      aria-label="即時系統外觀縮圖預覽"
    >
      {cfg.wallpaper === "silver-mist" && (
        <div
          className="absolute inset-0 pointer-events-none"
          style={{
            opacity: Math.min(1, cfg.wallpaperOpacity / 100 + 0.15),
            background:
              "radial-gradient(ellipse 65% 55% at 18% 16%, rgba(226, 232, 240, 0.24), transparent 62%), radial-gradient(ellipse 55% 48% at 84% 82%, rgba(203, 213, 225, 0.18), transparent 60%)",
          }}
        />
      )}
      {cfg.wallpaper === "ambient-aura" && (
        <div
          className="absolute inset-0 pointer-events-none"
          style={{
            opacity: cfg.wallpaperOpacity / 100,
            background: `radial-gradient(circle at 22% 20%, ${accentHex}66, transparent 58%), radial-gradient(circle at 82% 85%, rgba(110,158,201,0.35), transparent 55%)`,
          }}
        />
      )}
      {cfg.wallpaper === "swiss-grid" && (
        <div
          className="absolute inset-0 pointer-events-none"
          style={{
            opacity: cfg.wallpaperOpacity / 100,
            backgroundImage:
              "linear-gradient(rgba(255,255,255,0.14) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.14) 1px, transparent 1px)",
            backgroundSize: "16px 16px",
          }}
        />
      )}
      {cfg.wallpaper === "custom-image" && cfg.wallpaperUrl && (
        <div
          className="absolute inset-0 bg-cover bg-center pointer-events-none"
          style={{
            backgroundImage: `url(${cfg.wallpaperUrl})`,
            opacity: cfg.wallpaperOpacity / 100,
            filter: `blur(${Math.round(cfg.wallpaperBlur / 3)}px)`,
          }}
        />
      )}

      <div className="relative z-10 flex h-full">
        <div
          className="flex w-11 shrink-0 flex-col gap-1.5 p-2"
          style={{
            background: "rgba(10,11,14,0.72)",
            borderRight: `1px solid rgba(255,255,255,${(cfg.borderOpacity / 100).toFixed(2)})`,
          }}
        >
          <span className="h-2.5 w-2.5 rounded-sm" style={{ background: accentHex }} />
          <span className="mt-1 h-1.5 w-full rounded-full" style={{ background: accentHex, opacity: 0.7 }} />
          <span className="h-1.5 w-4/5 rounded-full bg-white/15" />
          <span className="h-1.5 w-3/5 rounded-full bg-white/10" />
        </div>

        <div className="grid flex-1 grid-cols-12 gap-2 p-2.5">
          <div
            className="col-span-7 flex flex-col justify-between p-2"
            style={{
              background: cardHex,
              opacity: Math.max(0.65, cfg.cardOpacity / 100),
              border: `1px solid rgba(255,255,255,${(cfg.borderOpacity / 100).toFixed(2)})`,
              borderRadius: `${Math.min(12, Math.round(cfg.cardRadius * 0.75))}px`,
              backdropFilter: cfg.material === "oled" ? undefined : `blur(${Math.round(cfg.glassBlur / 3)}px)`,
            }}
          >
            <div className="flex items-center justify-between">
              <span className="v2-num text-t1 text-foreground font-semibold">$68,245</span>
              <span className="v2-num text-t1 font-semibold" style={{ color: upColor }}>+2.4%</span>
            </div>
            <svg viewBox="0 0 120 26" className="w-full h-6">
              <path
                d="M2 22 L22 18 L44 20 L66 11 L90 13 L118 4"
                fill="none"
                stroke={accentHex}
                strokeWidth="1.8"
              />
            </svg>
          </div>

          <div
            className="col-span-5 flex flex-col justify-between p-2"
            style={{
              background: cardHex,
              opacity: Math.max(0.65, cfg.cardOpacity / 100),
              border: `1px solid rgba(255,255,255,${(cfg.borderOpacity / 100).toFixed(2)})`,
              borderRadius: `${Math.min(12, Math.round(cfg.cardRadius * 0.75))}px`,
            }}
          >
            <div className="flex items-center justify-between gap-1">
              <div className="flex flex-1 gap-1">
                <span className="h-1.5 flex-1 rounded-full" style={{ background: accentHex }} />
                <span className="h-1.5 w-3 rounded-full bg-white/20" />
              </div>
              <span className="text-t1 shrink-0 font-medium" style={{ color: accentHex }}>
                {MATERIAL_BADGE_ZH[cfg.material]}
              </span>
            </div>
            <div className="space-y-0.5">
              <div className="flex justify-between v2-num text-t1">
                <span className="text-muted-foreground">BTC</span>
                <span style={{ color: upColor }}>+1.8%</span>
              </div>
              <div className="flex justify-between v2-num text-t1">
                <span className="text-muted-foreground">ETH</span>
                <span style={{ color: downColor }}>-0.4%</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

/** 2D 飽和度 × 明度色盤板 */
function AccentPad({
  hue,
  sat,
  light,
  onChange,
}: {
  hue: number;
  sat: number;
  light: number;
  onChange: (sat: number, light: number) => void;
}) {
  const padRef = useRef<HTMLDivElement>(null);
  const [dragging, setDragging] = useState(false);

  const pick = (clientX: number, clientY: number) => {
    const el = padRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const rx = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const ry = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
    onChange(Math.round(rx * 100), Math.round(82 - ry * 48));
  };

  const xPct = Math.max(0, Math.min(100, sat));
  const yPct = Math.max(0, Math.min(100, ((82 - light) / 48) * 100));

  return (
    <div
      ref={padRef}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        setDragging(true);
        pick(e.clientX, e.clientY);
      }}
      onPointerMove={(e) => {
        if (dragging) pick(e.clientX, e.clientY);
      }}
      onPointerUp={(e) => {
        setDragging(false);
        try {
          e.currentTarget.releasePointerCapture(e.pointerId);
        } catch {}
      }}
      className="relative h-24 w-full rounded-md overflow-hidden cursor-crosshair select-none touch-none"
      style={{
        border: "1px solid var(--v2-border-strong)",
        background: `linear-gradient(to bottom, rgba(255,255,255,0.42), rgba(0,0,0,0.48)), linear-gradient(to right, hsl(${hue} 0% 58%), hsl(${hue} 100% 55%))`,
      }}
      aria-label="主題色飽和度與明度色盤"
    >
      <div
        className="absolute size-4 rounded-full -translate-x-1/2 -translate-y-1/2 pointer-events-none"
        style={{
          left: `${xPct}%`,
          top: `${yPct}%`,
          border: "2px solid #FFFFFF",
          background: hslToHex(hue, sat, light),
          boxShadow: "0 1px 6px rgba(0,0,0,0.85)",
        }}
      />
    </div>
  );
}

/**
 * 外觀個人化抽屜（方案 A：常用在外 ＋ 進階微調折疊）
 * - 與底部「系統設定 (/settings)」明確分工：此處專管視覺外觀與顯示偏好即時預覽
 * - 保留完整微調控制，將細部光學／字距／HSL 滑桿收進可展開的進階折疊區
 */
export function PersonalizationDrawer() {
  const open = useV2WorkspaceStore((s) => s.personalizationOpen);
  const setOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const exportLayoutSnapshot = () => JSON.stringify(useLayoutStore.getState().rootNode);
  const importLayoutSnapshot = (snapshot: string) => {
    try {
      const parsed = JSON.parse(snapshot) as LayoutNode | null;
      if (parsed && (parsed.type === "split" || parsed.type === "leaf")) {
        useLayoutStore.getState().setRootNode(parsed, true);
      }
    } catch {}
  };
  const sidebarWidth = useV2WorkspaceStore((s) => s.sidebarWidth);
  const sidebarCollapsed = useV2WorkspaceStore((s) => s.sidebarCollapsed);
  const setSidebarWidth = useV2WorkspaceStore((s) => s.setSidebarWidth);
  const setSidebarCollapsed = useV2WorkspaceStore((s) => s.setSidebarCollapsed);

  const {
    config,
    activeProfileId,
    customProfiles,
    update,
    resetDefault,
    applyProfile,
    saveProfile,
    overwriteProfile,
    deleteProfile,
    importProfileJson,
  } = useV2ThemeStore();

  const [tab, setTab] = useState<StudioTab>("surface");
  const [advColorOpen, setAdvColorOpen] = useState(false);
  const [advSurfaceOpen, setAdvSurfaceOpen] = useState(false);
  const [advTypeOpen, setAdvTypeOpen] = useState(false);

  const currentHex = hslToHex(config.accentHue, config.accentSat, config.accentLight);
  const [hexInput, setHexInput] = useState(currentHex);
  const [profileName, setProfileName] = useState("");
  const [importText, setImportText] = useState("");
  const [showImport, setShowImport] = useState(false);
  const [comparingDefault, setComparingDefault] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setHexInput(currentHex);
  }, [currentHex]);

  useEffect(() => {
    if (!feedback) return;
    const t = setTimeout(() => setFeedback(null), 2400);
    return () => clearTimeout(t);
  }, [feedback]);

  if (!open) return null;

  const isZh = config.language !== "en";
  const contrast = contrastAgainstDark(currentHex, config.bgLightness);
  const contrastGood = contrast >= 4.5;

  const startCompareDefault = () => {
    setComparingDefault(true);
    applyV2ThemeToDom(SWISS_NOIR_DEFAULT);
  };
  const endCompareDefault = () => {
    if (!comparingDefault) return;
    setComparingDefault(false);
    applyV2ThemeToDom(config);
  };

  const handleHexCommit = (val: string) => {
    setHexInput(val);
    const parsed = hexToHsl(val);
    if (parsed) {
      update({ accentHue: parsed.h, accentSat: parsed.s, accentLight: parsed.l });
    }
  };

  const handleWallpaperUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        update({ wallpaper: "custom-image", wallpaperUrl: reader.result });
        setFeedback(isZh ? "已套用本機桌布圖片" : "Wallpaper applied");
      }
    };
    reader.readAsDataURL(file);
  };

  const handleSaveProfile = () => {
    const created = saveProfile(profileName, exportLayoutSnapshot(), {
      width: sidebarWidth,
      collapsed: sidebarCollapsed,
    });
    setProfileName("");
    setFeedback(isZh ? `已儲存場景「${created.name}」` : `Saved "${created.name}"`);
  };

  const handleExportCurrent = async () => {
    const payload = JSON.stringify(
      {
        name: "CatOS 外觀場景",
        theme: config,
        layoutSnapshot: exportLayoutSnapshot(),
        sidebarSnapshot: { width: sidebarWidth, collapsed: sidebarCollapsed },
      },
      null,
      2
    );
    try {
      await navigator.clipboard.writeText(payload);
      setFeedback(isZh ? "已複製外觀場景 JSON 到剪貼簿" : "Profile JSON copied");
    } catch {
      const blob = new Blob([payload], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "catos-appearance-profile.json";
      a.click();
      URL.revokeObjectURL(url);
      setFeedback(isZh ? "已下載外觀場景 JSON" : "Profile JSON downloaded");
    }
  };

  const handleImportCommit = () => {
    const res = importProfileJson(importText);
    if (res.ok) {
      if (res.profile?.layoutSnapshot) importLayoutSnapshot(res.profile.layoutSnapshot);
      if (res.profile?.sidebarSnapshot) {
        setSidebarWidth(res.profile.sidebarSnapshot.width);
        setSidebarCollapsed(res.profile.sidebarSnapshot.collapsed);
      }
      setImportText("");
      setShowImport(false);
      setFeedback(isZh ? `已匯入並套用「${res.profile?.name}」` : `Imported "${res.profile?.name}"`);
    } else {
      setFeedback(res.error ?? "匯入失敗");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label={isZh ? "外觀個人化" : "Appearance"}
    >
      {/* 淡暗幕保留左側畫布即時觀察變化，且禁止點暗幕誤關閉 */}
      <div className="absolute inset-0 bg-black/35" />

      <aside
        className="relative z-10 flex h-full w-full max-w-[460px] flex-col"
        style={{
          background: "color-mix(in srgb, var(--v2-popover) 94%, transparent)",
          backdropFilter: "blur(24px)",
          WebkitBackdropFilter: "blur(24px)",
          borderLeft: "1px solid var(--v2-border-strong)",
          boxShadow: "-16px 0 48px rgba(0, 0, 0, 0.65)",
        }}
      >
        {/* 頂部標題 + 按住對比預設 */}
        <div
          className="flex shrink-0 items-center justify-between gap-2 px-5 py-3.5"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
        >
          <div className="flex items-center gap-2.5 min-w-0">
            <SlidersHorizontal className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-foreground truncate">
                {isZh ? "外觀個人化" : "Appearance"}
              </h2>
              <p className="text-t1 text-muted-foreground truncate">
                {isZh ? "即時套用於左側畫面 · 滑桿雙擊回預設" : "Live preview · Double-click slider to reset"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onPointerDown={startCompareDefault}
              onPointerUp={endCompareDefault}
              onPointerLeave={endCompareDefault}
              onPointerCancel={endCompareDefault}
              title={isZh ? "按住對比預設外觀，放開恢復" : "Hold to compare with default"}
              className="inline-flex h-8 items-center gap-1 rounded-md px-2 text-t1 font-medium select-none cursor-pointer"
              style={{
                border: comparingDefault ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                background: comparingDefault ? "var(--v2-accent-soft)" : "transparent",
                color: comparingDefault ? "var(--v2-accent)" : "var(--v2-muted)",
              }}
            >
              <Eye className="size-3.5" />
              <span>{isZh ? "按住對比" : "Compare"}</span>
            </button>

            <button
              type="button"
              onClick={() => setOpen(false)}
              className="inline-flex h-8 items-center gap-1 rounded-md px-2.5 text-t2 font-medium text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              <X className="size-3.5" />
              <span>{isZh ? "完成並關閉" : "Done"}</span>
            </button>
          </div>
        </div>

        {/* 即時微縮預覽舞台 */}
        <div className="shrink-0 px-5 pt-3.5 pb-2.5">
          <LiveOsPreviewStage cfg={comparingDefault ? SWISS_NOIR_DEFAULT : config} />
        </div>

        {/* 4 區分頁 */}
        <div
          className="grid shrink-0 grid-cols-4 px-4"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
          role="tablist"
        >
          {(
            [
              { id: "color", label: isZh ? "色彩偏好" : "Color", icon: Palette },
              { id: "surface", label: isZh ? "材質版面" : "Surface", icon: Layers },
              { id: "type", label: isZh ? "字體顯示" : "Display", icon: Type },
              { id: "profiles", label: isZh ? "外觀場景" : "Presets", icon: Sparkles },
            ] as const
          ).map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTab(item.id)}
                className="relative flex items-center justify-center gap-1.5 py-2.5 text-t2 font-medium transition-colors cursor-pointer"
                style={{ color: active ? "var(--v2-fg)" : "var(--v2-muted)" }}
              >
                <Icon className="size-3.5 shrink-0" style={{ color: active ? "var(--v2-accent)" : undefined }} />
                <span>{item.label}</span>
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

        {/* 內容捲動區 */}
        <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-5">
          {tab === "color" && (
            <>
              {/* 常用在外 1：漲跌配色慣例（獨立醒目位置） */}
              <section className="space-y-2.5">
                <h3 className="text-t3 font-semibold text-foreground">
                  {isZh ? "漲跌配色慣例" : "Market Color Convention"}
                </h3>
                <div className="grid grid-cols-2 gap-2">
                  {(
                    [
                      {
                        id: "intl" as const,
                        title: isZh ? "綠漲紅跌" : "Green Up / Red Down",
                        sub: isZh ? "國際標準" : "International",
                        up: "#24C98B",
                        down: "#F05A67",
                      },
                      {
                        id: "tw" as const,
                        title: isZh ? "紅漲綠跌" : "Red Up / Green Down",
                        sub: isZh ? "台股慣例" : "Taiwan / Asia",
                        up: "#F05A67",
                        down: "#24C98B",
                      },
                    ]
                  ).map((item) => {
                    const on = config.colorConvention === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => update({ colorConvention: item.id })}
                        className="flex items-center justify-between rounded-md px-3 py-2 text-left transition-colors cursor-pointer"
                        style={{
                          border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                          background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                        }}
                      >
                        <div className="min-w-0">
                          <div className="text-t2 font-semibold text-foreground">{item.title}</div>
                          <div className="text-t1 text-muted-foreground">{item.sub}</div>
                        </div>
                        <span className="flex items-center gap-1 shrink-0 ml-2">
                          <span className="size-2.5 rounded-full" style={{ background: item.up }} />
                          <span className="size-2.5 rounded-full" style={{ background: item.down }} />
                        </span>
                      </button>
                    );
                  })}
                </div>
              </section>

              <div style={{ borderTop: "1px solid var(--v2-border)" }} />

              {/* 常用在外 2：主題強調色 */}
              <section className="space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-t3 font-semibold text-foreground">{isZh ? "主題強調色" : "Accent Color"}</h3>
                  <div className="flex items-center gap-2">
                    <span
                      className="v2-num text-t1 px-1.5 py-0.5 rounded"
                      style={{
                        color: contrastGood ? "var(--v2-up)" : "var(--v2-warn)",
                        background: contrastGood ? "var(--v2-up-soft)" : "rgba(224,168,75,0.14)",
                      }}
                    >
                      對比 {contrast.toFixed(1)}:1
                    </span>
                    <div
                      className="flex items-center gap-1.5 rounded px-2 py-0.5"
                      style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                    >
                      <span
                        className="size-3 rounded-full shrink-0"
                        style={{ background: currentHex, border: "1px solid rgba(255,255,255,0.2)" }}
                      />
                      <input
                        type="text"
                        value={hexInput}
                        onChange={(e) => handleHexCommit(e.target.value)}
                        aria-label="Hex 色碼"
                        className="v2-num w-[72px] bg-transparent text-base sm:text-t2 text-foreground focus:outline-none"
                      />
                    </div>
                  </div>
                </div>

                <div className="grid grid-cols-6 gap-1.5">
                  {CURATED_ACCENT_SWATCHES.map((sw) => {
                    const selected =
                      Math.abs(config.accentHue - sw.h) <= 2 &&
                      Math.abs(config.accentSat - sw.s) <= 3 &&
                      Math.abs(config.accentLight - sw.l) <= 3;
                    return (
                      <button
                        key={sw.name}
                        type="button"
                        onClick={() => update({ accentHue: sw.h, accentSat: sw.s, accentLight: sw.l })}
                        title={`${sw.name} (${sw.hex})`}
                        className="group flex flex-col items-center gap-1 rounded-md py-1.5 transition-colors cursor-pointer"
                        style={{
                          border: selected ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                          background: selected ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                        }}
                      >
                        <span
                          className="size-4 rounded-full"
                          style={{ background: sw.hex, border: "1px solid rgba(255,255,255,0.18)" }}
                        />
                        <span className="text-t1 text-muted-foreground group-hover:text-foreground">
                          {sw.name.slice(0, 2)}
                        </span>
                      </button>
                    );
                  })}
                </div>

                <AccentPad
                  hue={config.accentHue}
                  sat={config.accentSat}
                  light={config.accentLight}
                  onChange={(s, l) => update({ accentSat: s, accentLight: l })}
                />
              </section>

              {/* 進階折疊：HSL 細調與套用範圍 */}
              <AdvancedSection
                title={isZh ? "進階色彩微調" : "Advanced Color Controls"}
                summary={isZh ? "色相 · 飽和度 · 明度 · 表面微染 · 套用範圍" : "Hue · Saturation · Lightness · Tint · Scope"}
                open={advColorOpen}
                onToggle={() => setAdvColorOpen((v) => !v)}
              >
                <PrecisionSlider
                  label={isZh ? "色相 (Hue)" : "Hue"}
                  value={config.accentHue}
                  min={0}
                  max={360}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.accentHue}
                  formatValue={(v) => `${v}°`}
                  trackBackground="linear-gradient(to right, #e05252, #e0a84b, #4ec97b, #49b8d4, #6885e0, #b56be0, #e0527d, #e05252)"
                  onChange={(v) => update({ accentHue: v })}
                />

                <PrecisionSlider
                  label={isZh ? "飽和度 (Saturation)" : "Saturation"}
                  value={config.accentSat}
                  min={0}
                  max={100}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.accentSat}
                  formatValue={(v) => `${v}%`}
                  onChange={(v) => update({ accentSat: v })}
                />

                <PrecisionSlider
                  label={isZh ? "明度 (Lightness)" : "Lightness"}
                  value={config.accentLight}
                  min={35}
                  max={82}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.accentLight}
                  formatValue={(v) => `${v}%`}
                  onChange={(v) => update({ accentLight: v })}
                />

                <PrecisionSlider
                  label={isZh ? "介面微染強度" : "Surface Tint Strength"}
                  value={config.tintStrength}
                  min={0}
                  max={100}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.tintStrength}
                  ticks={[0, 18, 50, 100]}
                  formatValue={(v) => (v === 0 ? "純中性 0%" : `${v}%`)}
                  onChange={(v) => update({ tintStrength: v })}
                />

                <div className="pt-2 space-y-2" style={{ borderTop: "1px solid var(--v2-border)" }}>
                  <OsSwitch
                    label={isZh ? "側邊欄微染底色" : "Tint Sidebar Surface"}
                    desc={isZh ? "依主題色相為側邊欄注入極淡環境色" : "Subtle ambient tint on sidebar"}
                    checked={config.accentOnSidebar}
                    onChange={(v) => update({ accentOnSidebar: v })}
                  />
                  <OsSwitch
                    label={isZh ? "卡片頂緣微光邊線" : "Card Top Rim Glow"}
                    desc={isZh ? "在卡片上緣顯示 1px 主題色邊線" : "Subtle 1px top highlight on cards"}
                    checked={config.accentOnCardGlow}
                    onChange={(v) => update({ accentOnCardGlow: v })}
                  />
                </div>
              </AdvancedSection>
            </>
          )}

          {tab === "surface" && (
            <>
              {/* 常用在外 1：卡片表面模式（黑細線/霧黑、透感玻璃、無框懸浮 — 皆用下方專屬滑桿無段微調） */}
              <section className="space-y-2.5">
                <h3 className="text-t3 font-semibold text-foreground">
                  {isZh ? "卡片表面風格" : "Card Surface Style"}
                </h3>
                <div className="grid grid-cols-3 gap-2">
                  {(
                    [
                      {
                        id: "oled" as V2SurfaceMaterial,
                        name: isZh ? "黑細線 / 霧黑" : "Hairline / Velvet",
                        desc: isZh ? "滑桿調黑度與細線" : "Tunable matte",
                      },
                      {
                        id: "acrylic" as V2SurfaceMaterial,
                        name: isZh ? "透感玻璃" : "Clear Glass",
                        desc: isZh ? "滑桿調超透與煙燻" : "Tunable glass",
                      },
                      {
                        id: "mica" as V2SurfaceMaterial,
                        name: isZh ? "無框懸浮" : "Borderless",
                        desc: isZh ? "極簡零卡片感" : "Minimal ghost",
                      },
                    ]
                  ).map((m) => {
                    const on = config.material === m.id;
                    return (
                      <button
                        key={m.id}
                        type="button"
                        data-testid={`surface-material-${m.id}`}
                        onClick={() => {
                          if (m.id === "oled") {
                            update({
                              material: "oled",
                              cardElevation: config.cardElevation > 10 ? 2 : Math.max(1, config.cardElevation || 2),
                              borderOpacity: config.borderOpacity < 5 ? 8.5 : config.borderOpacity,
                              glassBlur: 0,
                              cardOpacity: 100,
                              shadowDepth: 0,
                            });
                          } else if (m.id === "acrylic") {
                            // 切玻璃絕不偷改用戶的背景桌布（完全解耦）
                            update({
                              material: "acrylic",
                              glassBlur: config.glassBlur >= 8 ? config.glassBlur : 24,
                              cardOpacity: config.cardOpacity > 85 ? 56 : Math.max(6, config.cardOpacity),
                              borderOpacity: Math.max(8, config.borderOpacity),
                            });
                          } else {
                            update({
                              material: "mica",
                              cardElevation: 1,
                              borderOpacity: 3,
                              glassBlur: 0,
                              shadowDepth: 0,
                            });
                          }
                        }}
                        className="rounded-lg p-2.5 text-left transition-colors cursor-pointer"
                        style={{
                          border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                          background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                        }}
                      >
                        <div className="text-t2 font-semibold text-foreground">{m.name}</div>
                        <div className="text-t1 text-muted-foreground mt-0.5">{m.desc}</div>
                      </button>
                    );
                  })}
                </div>
              </section>

              {/* 常用在外 2：依所選表面動態呈現的無段微調滑桿 */}
              <section className="space-y-4">
                {config.material === "oled" && (
                  <>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-t1 text-muted-foreground">快速落點</span>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => update({ cardElevation: 2, borderOpacity: 8.5, shadowDepth: 0 })}
                          className="rounded-md px-2 py-0.5 text-t1 text-foreground hover:bg-white/[0.08] cursor-pointer"
                          style={{ border: "1px solid var(--v2-border)" }}
                        >
                          純黑細線
                        </button>
                        <button
                          type="button"
                          onClick={() => update({ cardElevation: 5, borderOpacity: 7.5, shadowDepth: 0 })}
                          className="rounded-md px-2 py-0.5 text-t1 text-foreground hover:bg-white/[0.08] cursor-pointer"
                          style={{ border: "1px solid var(--v2-border)" }}
                        >
                          霧黑絲絨
                        </button>
                      </div>
                    </div>

                    <PrecisionSlider
                      label={isZh ? "黑度層次（純黑細線 ↔ 霧黑絲絨）" : "Matte Depth (Void ↔ Velvet)"}
                      value={config.cardElevation}
                      min={0}
                      max={10}
                      step={0.5}
                      defaultValue={SWISS_NOIR_DEFAULT.cardElevation}
                      ticks={[0, 2, 5, 8, 10]}
                      formatValue={(v) =>
                        v <= 0.5 ? "純黑 0" : v <= 2.5 ? `黑細線 ${v}` : v <= 6 ? `霧黑 ${v}` : `深石墨 ${v}`
                      }
                      onChange={(v) => update({ cardElevation: v })}
                    />

                    <PrecisionSlider
                      label={isZh ? "淡灰細線透明度" : "Hairline Border Opacity"}
                      value={config.borderOpacity}
                      min={0}
                      max={24}
                      step={0.5}
                      defaultValue={SWISS_NOIR_DEFAULT.borderOpacity}
                      ticks={[0, 4, 8.5, 14, 24]}
                      formatValue={(v) => (v === 0 ? "無框 0%" : `${v}%`)}
                      onChange={(v) => update({ borderOpacity: v })}
                    />
                  </>
                )}

                {config.material === "acrylic" && (
                  <>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-t1 text-muted-foreground">玻璃快速落點（不更動背景）</span>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          data-testid="glass-preset-ultra"
                          onClick={() => update({ cardOpacity: 8, glassBlur: 28, borderOpacity: 13 })}
                          className="rounded-md px-2 py-0.5 text-t1 text-foreground hover:bg-white/[0.08] cursor-pointer"
                          style={{ border: "1px solid var(--v2-border)" }}
                        >
                          超透玻璃
                        </button>
                        <button
                          type="button"
                          data-testid="glass-preset-smoked"
                          onClick={() => update({ cardOpacity: 56, glassBlur: 24, borderOpacity: 9 })}
                          className="rounded-md px-2 py-0.5 text-t1 text-foreground hover:bg-white/[0.08] cursor-pointer"
                          style={{ border: "1px solid var(--v2-border)" }}
                        >
                          煙燻玻璃
                        </button>
                      </div>
                    </div>

                    <PrecisionSlider
                      label={isZh ? "玻璃濃度（超透 ↔ 煙燻）" : "Glass Density (Clear ↔ Smoked)"}
                      value={config.cardOpacity}
                      min={4}
                      max={85}
                      step={1}
                      defaultValue={56}
                      ticks={[8, 24, 56, 80]}
                      formatValue={(v) => (v <= 18 ? `超透 ${v}%` : v <= 64 ? `煙燻 ${v}%` : `深霧 ${v}%`)}
                      onChange={(v) => update({ cardOpacity: v })}
                    />

                    <PrecisionSlider
                      label={isZh ? "毛玻璃模糊強度" : "Backdrop Blur"}
                      value={config.glassBlur}
                      min={6}
                      max={36}
                      step={1}
                      defaultValue={24}
                      ticks={[8, 16, 24, 32]}
                      formatValue={(v) => `${v}px`}
                      onChange={(v) => update({ glassBlur: v })}
                    />

                    <PrecisionSlider
                      label={isZh ? "折光細邊亮度" : "Glass Rim Opacity"}
                      value={config.borderOpacity}
                      min={3}
                      max={24}
                      step={0.5}
                      defaultValue={9}
                      ticks={[4, 9, 14, 22]}
                      formatValue={(v) => `${v}%`}
                      onChange={(v) => update({ borderOpacity: v })}
                    />
                  </>
                )}

                {config.material === "mica" && (
                  <>
                    <PrecisionSlider
                      label={isZh ? "平常細線透明度（移入自動浮現）" : "Idle Border Opacity"}
                      value={config.borderOpacity}
                      min={0}
                      max={14}
                      step={0.5}
                      defaultValue={3}
                      ticks={[0, 3, 7, 12]}
                      formatValue={(v) => (v === 0 ? "全隱形 0%" : `${v}%`)}
                      onChange={(v) => update({ borderOpacity: v })}
                    />
                  </>
                )}

                <PrecisionSlider
                  label={isZh ? "卡片圓角半徑" : "Corner Radius"}
                  value={config.cardRadius}
                  min={0}
                  max={20}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.cardRadius}
                  ticks={[0, 6, 12, 16, 20]}
                  formatValue={(v) => `${v}px`}
                  onChange={(v) => update({ cardRadius: v })}
                />
              </section>

              <div style={{ borderTop: "1px solid var(--v2-border)" }} />

              {/* 常用在外 3：背景底層（與卡片材質完全解耦：純黑 / 冷銀微光無彩 / 深空極光 / 細格 / 自訂圖片） */}
              <section className="space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-t3 font-semibold text-foreground">{isZh ? "背景底層" : "Background Layer"}</h3>
                    <p className="text-t1 text-muted-foreground">
                      {isZh ? "獨立於卡片材質，玻璃模式可自由配純黑或單色微光" : "Decoupled from card material"}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    className="inline-flex items-center gap-1 text-t1 font-medium cursor-pointer shrink-0"
                    style={{ color: "var(--v2-accent)" }}
                  >
                    <Image className="size-3.5" />
                    <span>{isZh ? "載入圖片" : "Upload"}</span>
                  </button>
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept="image/*"
                    className="hidden"
                    onChange={handleWallpaperUpload}
                  />
                </div>

                <div className="grid grid-cols-5 gap-1.5">
                  {(
                    [
                      { id: "none" as V2WallpaperStyle, label: isZh ? "純黑" : "Black" },
                      { id: "silver-mist" as V2WallpaperStyle, label: isZh ? "冷銀光" : "Silver" },
                      { id: "ambient-aura" as V2WallpaperStyle, label: isZh ? "極光" : "Aura" },
                      { id: "swiss-grid" as V2WallpaperStyle, label: isZh ? "細格" : "Grid" },
                      { id: "custom-image" as V2WallpaperStyle, label: isZh ? "圖片" : "Image" },
                    ]
                  ).map((wp) => {
                    const on = config.wallpaper === wp.id;
                    return (
                      <button
                        key={wp.id}
                        type="button"
                        data-testid={`wallpaper-opt-${wp.id}`}
                        onClick={() => update({ wallpaper: wp.id })}
                        className="rounded-md py-1.5 text-t1 font-medium cursor-pointer"
                        style={{
                          border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                          background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                          color: on ? "var(--v2-fg)" : "var(--v2-muted)",
                        }}
                      >
                        {wp.label}
                      </button>
                    );
                  })}
                </div>

                {config.wallpaper === "custom-image" && (
                  <input
                    type="text"
                    value={config.wallpaperUrl.startsWith("data:") ? "(已載入本機圖片)" : config.wallpaperUrl}
                    onChange={(e) => update({ wallpaperUrl: e.target.value })}
                    placeholder="輸入圖片網址或點右上「載入本機圖片」"
                    className="w-full rounded-md px-2.5 py-1.5 text-base sm:text-t2 text-foreground focus:outline-none"
                    style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
                  />
                )}

                {config.wallpaper !== "none" && (
                  <div className="space-y-3 pt-1">
                    <PrecisionSlider
                      label={isZh ? "背景不透明度" : "Background Opacity"}
                      value={config.wallpaperOpacity}
                      min={0}
                      max={45}
                      step={1}
                      defaultValue={SWISS_NOIR_DEFAULT.wallpaperOpacity}
                      formatValue={(v) => `${v}%`}
                      onChange={(v) => update({ wallpaperOpacity: v })}
                    />
                    <PrecisionSlider
                      label={isZh ? "背景模糊強度" : "Background Blur"}
                      value={config.wallpaperBlur}
                      min={0}
                      max={24}
                      step={1}
                      defaultValue={SWISS_NOIR_DEFAULT.wallpaperBlur}
                      formatValue={(v) => `${v}px`}
                      onChange={(v) => update({ wallpaperBlur: v })}
                    />
                  </div>
                )}
              </section>

              {/* 進階折疊：光學與層次細調 */}
              <AdvancedSection
                title={isZh ? "進階光學微調" : "Advanced Optical Controls"}
                summary={isZh ? "畫布黑度 · 模糊半徑 · 明度層差 · 邊框透明度 · 陰影深度" : "Black Level · Blur · Elevation · Border · Shadow"}
                open={advSurfaceOpen}
                onToggle={() => setAdvSurfaceOpen((v) => !v)}
              >
                <PrecisionSlider
                  label={isZh ? "畫布黑度" : "Canvas Black Level"}
                  value={config.bgLightness}
                  min={0}
                  max={10}
                  step={0.5}
                  defaultValue={SWISS_NOIR_DEFAULT.bgLightness}
                  ticks={[0, 3, 6, 10]}
                  formatValue={(v) => (v === 0 ? "純黑 0%" : `+${v}%`)}
                  onChange={(v) => update({ bgLightness: v })}
                />

                <PrecisionSlider
                  label={isZh ? "毛玻璃模糊半徑" : "Glass Blur"}
                  value={config.glassBlur}
                  min={0}
                  max={32}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.glassBlur}
                  ticks={[0, 12, 24, 32]}
                  formatValue={(v) => (v === 0 ? "關閉" : `${v}px`)}
                  onChange={(v) =>
                    update({
                      glassBlur: v,
                      material: v > 0 && config.material === "oled" ? "acrylic" : config.material,
                    })
                  }
                />

                <PrecisionSlider
                  label={isZh ? "卡片明度層差" : "Surface Elevation"}
                  value={config.cardElevation}
                  min={2}
                  max={14}
                  step={0.5}
                  defaultValue={SWISS_NOIR_DEFAULT.cardElevation}
                  ticks={[2, 6, 10, 14]}
                  formatValue={(v) => `+${v}%`}
                  onChange={(v) => update({ cardElevation: v })}
                />

                <PrecisionSlider
                  label={isZh ? "卡片邊框透明度" : "Border Opacity"}
                  value={config.borderOpacity}
                  min={4}
                  max={28}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.borderOpacity}
                  ticks={[6, 10, 16, 24]}
                  formatValue={(v) => `${v}%`}
                  onChange={(v) => update({ borderOpacity: v })}
                />

                <PrecisionSlider
                  label={isZh ? "卡片陰影深度" : "Shadow Depth"}
                  value={config.shadowDepth}
                  min={0}
                  max={100}
                  step={5}
                  defaultValue={SWISS_NOIR_DEFAULT.shadowDepth}
                  ticks={[0, 35, 70, 100]}
                  formatValue={(v) => (v === 0 ? "純平 0%" : `${v}%`)}
                  onChange={(v) => update({ shadowDepth: v })}
                />
              </AdvancedSection>
            </>
          )}

          {tab === "type" && (
            <>
              {/* 常用在外 1：介面語言（置頂顯眼位置） */}
              <section className="space-y-2">
                <h3 className="text-t3 font-semibold text-foreground">{isZh ? "介面語言" : "Language"}</h3>
                <div className="grid grid-cols-2 gap-2">
                  {(
                    [
                      { id: "zh-TW", label: "繁體中文（台灣）" },
                      { id: "en", label: "English" },
                    ] as const
                  ).map((lang) => {
                    const on = config.language === lang.id;
                    return (
                      <button
                        key={lang.id}
                        type="button"
                        onClick={() => update({ language: lang.id })}
                        className="rounded-md px-3 py-2 text-t2 font-medium transition-colors cursor-pointer"
                        style={{
                          border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                          background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                          color: on ? "var(--v2-fg)" : "var(--v2-muted)",
                        }}
                      >
                        {lang.label}
                      </button>
                    );
                  })}
                </div>
              </section>

              <div style={{ borderTop: "1px solid var(--v2-border)" }} />

              {/* 常用在外 2：全域文字尺寸 */}
              <section className="space-y-4">
                <h3 className="text-t3 font-semibold text-foreground">
                  {isZh ? "文字尺寸" : "Text Size"}
                </h3>

                <PrecisionSlider
                  label={isZh ? "全域文字縮放" : "Global Font Scale"}
                  value={config.fontScale}
                  min={85}
                  max={125}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.fontScale}
                  ticks={[85, 92, 100, 112, 125]}
                  formatValue={(v) => `${v}%`}
                  onChange={(v) => update({ fontScale: v })}
                />
              </section>

              {/* 常用在外 3：字體風格 */}
              <section className="space-y-2.5">
                <h3 className="text-t3 font-semibold text-foreground">{isZh ? "字體風格" : "Font Family"}</h3>
                <div className="space-y-2">
                  {(
                    [
                      {
                        id: "inter" as V2FontFamily,
                        name: isZh ? "Inter（預設現代無襯線）" : "Inter (Default Sans)",
                        sample: "淨值 $68,245.18 · 清晰俐落介面排版",
                        font: '"Inter", "Noto Sans TC", sans-serif',
                      },
                      {
                        id: "plex" as V2FontFamily,
                        name: isZh ? "IBM Plex Sans（金融無襯線）" : "IBM Plex Sans",
                        sample: "淨值 $68,245.18 · 數據高辨識度",
                        font: '"IBM Plex Sans", "Noto Sans TC", sans-serif',
                      },
                      {
                        id: "swiss-serif" as V2FontFamily,
                        name: isZh ? "Noto Serif（襯線標題）" : "Noto Serif Display",
                        sample: "帳戶總覽 · 報表閱讀質感",
                        font: '"Noto Serif TC", Georgia, serif',
                      },
                      {
                        id: "jetbrains" as V2FontFamily,
                        name: isZh ? "JetBrains Mono（全等寬終端）" : "JetBrains Mono",
                        sample: "BTC-USDT-SWAP 96,420.50 +2.14%",
                        font: '"JetBrains Mono", "Noto Sans TC", monospace',
                      },
                    ]
                  ).map((f) => {
                    const on = config.fontFamily === f.id;
                    return (
                      <button
                        key={f.id}
                        type="button"
                        onClick={() => update({ fontFamily: f.id })}
                        className="w-full rounded-md px-3.5 py-2 text-left transition-colors cursor-pointer"
                        style={{
                          border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                          background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                        }}
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-t2 font-medium text-foreground">{f.name}</span>
                          {on && <Check className="size-3.5" style={{ color: "var(--v2-accent)" }} />}
                        </div>
                        <div className="mt-0.5 text-t1 text-muted-foreground" style={{ fontFamily: f.font }}>
                          {f.sample}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </section>

              {/* 進階折疊：細部排版與動畫 */}
              <AdvancedSection
                title={isZh ? "進階排版微調" : "Advanced Display Controls"}
                summary={isZh ? "對比增強 · 數值字距 · 卡片間距密度 · 動畫速度" : "Contrast · Tracking · Density · Motion"}
                open={advTypeOpen}
                onToggle={() => setAdvTypeOpen((v) => !v)}
              >
                <PrecisionSlider
                  label={isZh ? "次要文字與格線對比增強" : "Contrast Boost"}
                  value={config.contrastBoost}
                  min={70}
                  max={140}
                  step={2}
                  defaultValue={SWISS_NOIR_DEFAULT.contrastBoost}
                  ticks={[75, 100, 120, 140]}
                  formatValue={(v) => `${v}%`}
                  hint={isZh ? "白天強光可拉高至 115%+；深夜盯盤可降至 85% 護眼" : "Boost for daylight, lower for dark rooms"}
                  onChange={(v) => update({ contrastBoost: v })}
                />

                <PrecisionSlider
                  label={isZh ? "數值字距微調" : "Number Tracking"}
                  value={config.monoTracking}
                  min={-0.04}
                  max={0.04}
                  step={0.005}
                  defaultValue={SWISS_NOIR_DEFAULT.monoTracking}
                  ticks={[-0.04, 0, 0.04]}
                  formatValue={(v) => `${v > 0 ? "+" : ""}${v.toFixed(3)}em`}
                  onChange={(v) => update({ monoTracking: v })}
                />

                <PrecisionSlider
                  label={isZh ? "卡片間距密度" : "Layout Density"}
                  value={config.density}
                  min={85}
                  max={115}
                  step={1}
                  defaultValue={SWISS_NOIR_DEFAULT.density}
                  ticks={[85, 100, 115]}
                  formatValue={(v) => `${v}%`}
                  onChange={(v) => update({ density: v })}
                />

                <PrecisionSlider
                  label={isZh ? "動畫速度" : "Animation Speed"}
                  value={config.motionScale}
                  min={0}
                  max={100}
                  step={10}
                  defaultValue={SWISS_NOIR_DEFAULT.motionScale}
                  ticks={[0, 50, 100]}
                  formatValue={(v) => (v === 0 ? "關閉動畫" : `${v}%`)}
                  onChange={(v) => update({ motionScale: v })}
                />
              </AdvancedSection>
            </>
          )}

          {tab === "profiles" && (
            <>
              <section className="space-y-2.5">
                <h3 className="text-t3 font-semibold text-foreground">
                  {isZh ? "儲存目前外觀與版面為自訂場景" : "Save Custom Profile"}
                </h3>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={profileName}
                    onChange={(e) => setProfileName(e.target.value)}
                    placeholder={isZh ? "例：深夜盯盤、白天研究模式…" : "Profile name..."}
                    className="flex-1 min-w-0 rounded-md px-3 py-2 text-base sm:text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
                    style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") handleSaveProfile();
                    }}
                  />
                  <button
                    type="button"
                    onClick={handleSaveProfile}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-md px-3.5 py-2 text-t2 font-semibold cursor-pointer"
                    style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
                  >
                    <Save className="size-3.5" />
                    <span>{isZh ? "儲存場景" : "Save"}</span>
                  </button>
                </div>
              </section>

              {customProfiles.length > 0 && (
                <section className="space-y-2">
                  <h3 className="text-t3 font-semibold text-foreground">{isZh ? "我的自訂場景" : "My Profiles"}</h3>
                  <div className="space-y-2">
                    {customProfiles.map((prof) => {
                      const active = activeProfileId === prof.id;
                      const hex = hslToHex(prof.theme.accentHue, prof.theme.accentSat, prof.theme.accentLight);
                      return (
                        <div
                          key={prof.id}
                          className="flex items-center justify-between gap-2 rounded-md px-3 py-2.5"
                          style={{
                            border: active ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                            background: active ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                          }}
                        >
                          <button
                            type="button"
                            onClick={() => {
                              const applied = applyProfile(prof.id);
                              if (applied?.layoutSnapshot) importLayoutSnapshot(applied.layoutSnapshot);
                              if (applied?.sidebarSnapshot) {
                                setSidebarWidth(applied.sidebarSnapshot.width);
                                setSidebarCollapsed(applied.sidebarSnapshot.collapsed);
                              }
                              setFeedback(isZh ? `已切換場景「${prof.name}」` : `Switched to "${prof.name}"`);
                            }}
                            className="flex flex-1 min-w-0 items-center gap-2.5 text-left cursor-pointer"
                          >
                            <span className="size-3.5 rounded-full shrink-0" style={{ background: hex }} />
                            <div className="min-w-0">
                              <div className="text-t2 font-medium text-foreground truncate">{prof.name}</div>
                              <div className="v2-num text-t1 text-muted-foreground">
                                {MATERIAL_LABEL_ZH[prof.theme.material]} · {prof.theme.fontScale}% · {prof.updatedAt}
                              </div>
                            </div>
                          </button>

                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              type="button"
                              onClick={() => {
                                overwriteProfile(prof.id, exportLayoutSnapshot(), {
                                  width: sidebarWidth,
                                  collapsed: sidebarCollapsed,
                                });
                                setFeedback(isZh ? `已覆寫更新「${prof.name}」` : `Updated "${prof.name}"`);
                              }}
                              title="以目前設定更新此場景"
                              className="p-1.5 rounded text-muted-foreground hover:text-foreground cursor-pointer"
                            >
                              <Copy className="size-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => deleteProfile(prof.id)}
                              title="刪除此場景"
                              className="p-1.5 rounded text-muted-foreground hover:text-down cursor-pointer"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}

              <section className="space-y-2">
                <h3 className="text-t3 font-semibold text-foreground">{isZh ? "系統預設場景" : "System Presets"}</h3>
                <div className="space-y-2">
                  {BUILTIN_PROFILES.map((prof) => {
                    const active = activeProfileId === prof.id;
                    const hex = hslToHex(prof.theme.accentHue, prof.theme.accentSat, prof.theme.accentLight);
                    return (
                      <button
                        key={prof.id}
                        type="button"
                        onClick={() => {
                          applyProfile(prof.id);
                          setFeedback(isZh ? `已套用「${prof.name}」` : `Applied "${prof.name}"`);
                        }}
                        className="flex w-full items-center justify-between gap-2 rounded-md px-3 py-2.5 text-left transition-colors cursor-pointer"
                        style={{
                          border: active ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                          background: active ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                        }}
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <span className="size-3.5 rounded-full shrink-0" style={{ background: hex }} />
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span className="text-t2 font-medium text-foreground truncate">{prof.name}</span>
                              <span
                                className="rounded px-1.5 py-0.5 text-t1"
                                style={{ background: "rgba(255,255,255,0.08)", color: "var(--v2-muted)" }}
                              >
                                {prof.tag}
                              </span>
                            </div>
                            <div className="v2-num text-t1 text-muted-foreground">
                              {MATERIAL_LABEL_ZH[prof.theme.material]} · 字級 {prof.theme.fontScale}% · 圓角 {prof.theme.cardRadius}px
                            </div>
                          </div>
                        </div>
                        {active && <Check className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />}
                      </button>
                    );
                  })}
                </div>
              </section>

              <section className="space-y-2.5 pt-2" style={{ borderTop: "1px solid var(--v2-border)" }}>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => void handleExportCurrent()}
                    className="inline-flex items-center justify-center gap-1.5 rounded-md py-2 text-t2 font-medium text-foreground cursor-pointer"
                    style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                  >
                    <Download className="size-3.5" />
                    <span>{isZh ? "匯出設定 JSON" : "Export JSON"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowImport((v) => !v)}
                    className="inline-flex items-center justify-center gap-1.5 rounded-md py-2 text-t2 font-medium text-foreground cursor-pointer"
                    style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
                  >
                    <Upload className="size-3.5" />
                    <span>{isZh ? "匯入設定 JSON" : "Import JSON"}</span>
                  </button>
                </div>

                {showImport && (
                  <div className="space-y-2">
                    <textarea
                      rows={4}
                      value={importText}
                      onChange={(e) => setImportText(e.target.value)}
                      placeholder={isZh ? "貼上匯出的外觀場景 JSON…" : "Paste profile JSON..."}
                      className="v2-num w-full rounded-md p-2.5 text-base sm:text-t2 text-foreground focus:outline-none"
                      style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
                    />
                    <button
                      type="button"
                      onClick={handleImportCommit}
                      className="w-full rounded-md py-2 text-t2 font-semibold cursor-pointer"
                      style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
                    >
                      {isZh ? "解析並套用匯入場景" : "Apply Imported Profile"}
                    </button>
                  </div>
                )}
              </section>
            </>
          )}

          {feedback && (
            <div
              className="rounded-md px-3 py-2 text-t2"
              style={{
                border: "1px solid var(--v2-accent-ring)",
                background: "var(--v2-accent-soft)",
                color: "var(--v2-fg)",
              }}
            >
              {feedback}
            </div>
          )}
        </div>

        {/* 底部操作列 */}
        <div
          className="flex shrink-0 items-center justify-between gap-2 px-5 py-3"
          style={{ borderTop: "1px solid var(--v2-border)", background: "var(--v2-sidebar)" }}
        >
          <button
            type="button"
            onClick={() => {
              resetDefault();
              setFeedback(isZh ? "已回復預設外觀" : "Restored default appearance");
            }}
            className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-t2 text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
            style={{ border: "1px solid var(--v2-border)" }}
          >
            <RotateCcw className="size-3.5" />
            <span>{isZh ? "回復預設外觀" : "Reset Default"}</span>
          </button>

          <button
            type="button"
            onClick={() => setOpen(false)}
            className="rounded-md px-4 py-1.5 text-t2 font-semibold cursor-pointer"
            style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
          >
            {isZh ? "套用並關閉" : "Done"}
          </button>
        </div>
      </aside>
    </div>
  );
}
