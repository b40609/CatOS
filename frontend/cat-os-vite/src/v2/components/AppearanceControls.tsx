import { useEffect, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import {
  Check,
  ChevronDown,
  Copy,
  Download,
  Image,
  Save,
  Trash2,
  Upload,
} from "lucide-react";
import {
  BUILTIN_PROFILES,
  CURATED_ACCENT_SWATCHES,
  SWISS_NOIR_DEFAULT,
  contrastAgainstDark,
  hexToHsl,
  hslToHex,
  useV2ThemeStore,
  type V2FontFamily,
  type V2SidebarStyle,
  type V2SurfaceMaterial,
  type V2WallpaperStyle,
} from "@/v2/store/v2ThemeStore";
import {
  useV2WorkspaceStore,
  type V2AppearanceMode,
} from "@/v2/store/v2WorkspaceStore";
import { useLayoutStore } from "@/state/layoutStore";
import type { LayoutNode } from "@/lib/layout-tree/types";
import { PrecisionSlider } from "./PrecisionSlider";
import { V2Tooltip } from "./V2Tooltip";

export type AppearanceTab = "color" | "surface" | "type" | "profiles";

export const MATERIAL_LABEL_ZH: Record<V2SurfaceMaterial, string> = {
  oled: "黑細線 / 霧黑",
  mica: "無框懸浮",
  acrylic: "透感玻璃",
};

export const APPEARANCE_MODE_META: Record<
  V2AppearanceMode,
  { short: string; name: string; desc: string }
> = {
  A: {
    short: "A",
    name: "快調浮層 + 設定窗",
    desc: "右上無暗幕控制中心，進階進置中雙欄（macOS / Linear）",
  },
  B: {
    short: "B",
    name: "可拖曳浮動窗",
    desc: "無暗幕可拖移工具小窗，背景 100% 原亮度（Figma）",
  },
  C: {
    short: "C",
    name: "置中雙欄 + 透視",
    desc: "統一置中設定視窗，拖滑桿自動透視背景（Notion / Arc）",
  },
  D: {
    short: "D",
    name: "獨立設定頁",
    desc: "取消浮層，全部整合於 /settings 全頁（Win11）",
  },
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
        <div className="text-t2 font-medium text-foreground/90">{label}</div>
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

/** 平滑折疊手風琴（CSS grid-template-rows 0fr -> 1fr，告別硬切） */
function AdvancedSection({
  title,
  open,
  onToggle,
  children,
}: {
  title: string;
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
        <span className="text-t2 font-medium text-foreground/90">{title}</span>
        <ChevronDown
          className="size-4 shrink-0 text-muted-foreground transition-transform duration-200"
          style={{ transform: open ? "rotate(180deg)" : "rotate(0deg)" }}
        />
      </button>
      <div className="v2-accordion" data-open={open ? "true" : "false"}>
        <div className="v2-accordion-inner">
          <div
            className="px-3.5 pb-4 pt-3 space-y-4"
            style={{ borderTop: "1px solid var(--v2-border)" }}
          >
            {children}
          </div>
        </div>
      </div>
    </section>
  );
}

/** 2D 飽和度 × 明度色盤板 */
function AccentPad({
  hue,
  sat,
  light,
  onChange,
  onDragStateChange,
}: {
  hue: number;
  sat: number;
  light: number;
  onChange: (sat: number, light: number) => void;
  onDragStateChange?: (dragging: boolean) => void;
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
        onDragStateChange?.(true);
        pick(e.clientX, e.clientY);
      }}
      onPointerMove={(e) => {
        if (dragging) pick(e.clientX, e.clientY);
      }}
      onPointerUp={(e) => {
        setDragging(false);
        onDragStateChange?.(false);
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

/** 4 種呼叫模式即時切換膠囊（讓使用者零摩擦體驗 A / B / C / D 四種手感） */
export function AppearanceModeSwitcher({
  onSelectMode,
  compact = false,
}: {
  onSelectMode: (mode: V2AppearanceMode) => void;
  compact?: boolean;
}) {
  const mode = useV2WorkspaceStore((s) => s.appearanceMode);
  return (
    <div
      className="inline-flex items-center gap-0.5 rounded-lg p-0.5"
      style={{
        background: "rgba(255,255,255,0.035)",
        border: "1px solid var(--v2-border)",
      }}
      role="radiogroup"
      aria-label="外觀視窗模式"
    >
      {(["A", "B", "C", "D"] as const).map((m) => {
        const meta = APPEARANCE_MODE_META[m];
        const active = mode === m;
        return (
          <V2Tooltip key={m} label={`模式 ${m}：${meta.name}`} desc={meta.desc} side="bottom">
            <button
              type="button"
              role="radio"
              aria-checked={active}
              data-testid={`appearance-mode-${m}`}
              onClick={() => onSelectMode(m)}
              className={`rounded-md font-mono font-semibold transition-colors cursor-pointer ${
                compact ? "px-2 py-0.5 text-t1" : "px-2.5 py-1 text-t1"
              }`}
              style={{
                background: active ? "var(--v2-accent-soft)" : "transparent",
                color: active ? "var(--v2-accent)" : "var(--v2-muted)",
                border: active ? "1px solid var(--v2-accent-ring)" : "1px solid transparent",
              }}
            >
              {m}
            </button>
          </V2Tooltip>
        );
      })}
    </div>
  );
}

/** 精簡快調面板內容（模式 A 的右上無暗幕控制中心 Popover 使用） */
export function QuickAppearanceControls({
  onOpenFullSettings,
}: {
  onOpenFullSettings: () => void;
}) {
  const { config, activeProfileId, update, applyProfile } = useV2ThemeStore();
  const isZh = config.language !== "en";

  return (
    <div className="space-y-3.5">
      {/* 1. 一鍵場景 */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between">
          <span className="text-t1 font-medium text-muted-foreground">
            {isZh ? "外觀場景" : "Presets"}
          </span>
          <span className="text-t1 text-muted-foreground/75">
            {BUILTIN_PROFILES.find((p) => p.id === activeProfileId)?.name ?? (isZh ? "自訂" : "Custom")}
          </span>
        </div>
        <div className="grid grid-cols-5 gap-1">
          {BUILTIN_PROFILES.map((prof) => {
            const active = activeProfileId === prof.id;
            const hex = hslToHex(prof.theme.accentHue, prof.theme.accentSat, prof.theme.accentLight);
            return (
              <V2Tooltip key={prof.id} label={prof.name} desc={MATERIAL_LABEL_ZH[prof.theme.material]} side="top">
                <button
                  type="button"
                  onClick={() => applyProfile(prof.id)}
                  className="flex flex-col items-center gap-1 rounded-lg py-1.5 px-1 transition-colors cursor-pointer"
                  style={{
                    border: active ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                    background: active ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                  }}
                >
                  <span
                    className="size-3 rounded-full"
                    style={{
                      background:
                        prof.theme.material === "acrylic"
                          ? `linear-gradient(135deg, rgba(255,255,255,0.45), ${hex})`
                          : prof.theme.material === "mica"
                          ? "rgba(255,255,255,0.18)"
                          : hex,
                      border: "1px solid rgba(255,255,255,0.22)",
                    }}
                  />
                  <span className="text-t1 font-medium text-foreground/90 truncate max-w-full">
                    {prof.name.slice(0, 2)}
                  </span>
                </button>
              </V2Tooltip>
            );
          })}
        </div>
      </div>

      {/* 2. 表面材質 */}
      <div className="space-y-1.5">
        <span className="text-t1 font-medium text-muted-foreground block">
          {isZh ? "卡片材質" : "Surface"}
        </span>
        <div className="grid grid-cols-3 gap-1.5">
          {(
            [
              { id: "oled" as V2SurfaceMaterial, label: isZh ? "黑細線" : "Matte" },
              { id: "acrylic" as V2SurfaceMaterial, label: isZh ? "透感玻璃" : "Glass" },
              { id: "mica" as V2SurfaceMaterial, label: isZh ? "無框懸浮" : "Ghost" },
            ] as const
          ).map((m) => {
            const on = config.material === m.id;
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => {
                  if (m.id === "oled") {
                    update({ material: "oled", cardElevation: 2, borderOpacity: 8.5, glassBlur: 0, cardOpacity: 100, shadowDepth: 0 });
                  } else if (m.id === "acrylic") {
                    update({ material: "acrylic", glassBlur: 24, cardOpacity: 56, borderOpacity: 9 });
                  } else {
                    update({ material: "mica", cardElevation: 1, borderOpacity: 3, glassBlur: 0, shadowDepth: 0 });
                  }
                }}
                className="rounded-[9px] py-1.5 text-t2 font-medium transition-colors cursor-pointer"
                style={{
                  border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                  background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                  color: on ? "var(--v2-accent)" : "var(--v2-fg)",
                }}
              >
                {m.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* 2b. 側邊欄結構風格（A1 無縫純黑 / A2 圓角浮島卡） */}
      <div className="space-y-1.5">
        <span className="text-t1 font-medium text-muted-foreground block">
          {isZh ? "側邊欄風格" : "Sidebar Style"}
        </span>
        <div className="grid grid-cols-2 gap-1.5">
          {(
            [
              { id: "seamless" as V2SidebarStyle, label: isZh ? "A1 無縫純黑" : "A1 Seamless" },
              { id: "floating" as V2SidebarStyle, label: isZh ? "A2 浮島卡片" : "A2 Floating" },
            ] as const
          ).map((s) => {
            const on = config.sidebarStyle === s.id;
            return (
              <button
                key={s.id}
                type="button"
                data-testid={`quick-sidebar-style-${s.id}`}
                onClick={() => update({ sidebarStyle: s.id })}
                className="rounded-[9px] py-1.5 text-t2 font-medium transition-colors cursor-pointer"
                style={{
                  border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                  background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                  color: on ? "var(--v2-accent)" : "var(--v2-fg)",
                }}
              >
                {s.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* 3. 主題色 + 漲跌慣例 */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-t1 font-medium text-muted-foreground">
            {isZh ? "強調色與漲跌" : "Accent & Market"}
          </span>
          <div className="inline-flex items-center gap-1">
            {(
              [
                { id: "intl" as const, label: isZh ? "綠漲" : "G↑", up: "#24C98B", down: "#F05A67" },
                { id: "tw" as const, label: isZh ? "紅漲" : "R↑", up: "#F05A67", down: "#24C98B" },
              ] as const
            ).map((conv) => {
              const on = config.colorConvention === conv.id;
              return (
                <button
                  key={conv.id}
                  type="button"
                  onClick={() => update({ colorConvention: conv.id })}
                  className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-t1 transition-colors cursor-pointer"
                  style={{
                    border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                    background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                    color: on ? "var(--v2-fg)" : "var(--v2-muted)",
                  }}
                >
                  <span className="size-1.5 rounded-full" style={{ background: conv.up }} />
                  <span className="size-1.5 rounded-full" style={{ background: conv.down }} />
                  <span>{conv.label}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="grid grid-cols-6 gap-1.5">
          {CURATED_ACCENT_SWATCHES.map((sw) => {
            const selected =
              Math.abs(config.accentHue - sw.h) <= 2 &&
              Math.abs(config.accentSat - sw.s) <= 3 &&
              Math.abs(config.accentLight - sw.l) <= 3;
            return (
              <V2Tooltip key={sw.name} label={sw.name} desc={sw.hex} side="top">
                <button
                  type="button"
                  aria-label={sw.name}
                  onClick={() => update({ accentHue: sw.h, accentSat: sw.s, accentLight: sw.l })}
                  className="grid h-7 place-items-center rounded-md transition-transform hover:scale-105 cursor-pointer"
                  style={{
                    border: selected ? "1.5px solid var(--v2-fg)" : "1px solid rgba(255,255,255,0.14)",
                    background: sw.hex,
                  }}
                >
                  {selected && <Check className="size-3 text-black" strokeWidth={3} />}
                </button>
              </V2Tooltip>
            );
          })}
        </div>
      </div>

      {/* 4. 字級縮放 */}
      <PrecisionSlider
        label={isZh ? "文字縮放" : "Text Scale"}
        value={config.fontScale}
        min={85}
        max={125}
        step={1}
        defaultValue={SWISS_NOIR_DEFAULT.fontScale}
        ticks={[85, 92, 100, 112, 125]}
        formatValue={(v) => `${v}%`}
        onChange={(v) => update({ fontScale: v })}
      />

      {/* 5. 進入完整設定視窗 */}
      <button
        type="button"
        onClick={onOpenFullSettings}
        className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-t2 font-medium text-foreground/90 transition-colors hover:bg-white/[0.06] cursor-pointer"
        style={{ border: "1px solid var(--v2-border)", background: "var(--v2-surface)" }}
      >
        <span>{isZh ? "進階外觀與系統設定…" : "All Appearance & Settings…"}</span>
        <kbd
          className="v2-num rounded px-1.5 py-0.5 text-t1 text-muted-foreground"
          style={{ background: "rgba(255,255,255,0.07)", border: "1px solid rgba(255,255,255,0.1)" }}
        >
          Ctrl+,
        </kbd>
      </button>
    </div>
  );
}

/** 完整外觀分頁內容（模式 B / C / D 與置中設定窗共用） */
export function FullAppearanceTabContent({
  tab,
  onDragStateChange,
}: {
  tab: AppearanceTab;
  onDragStateChange?: (dragging: boolean) => void;
}) {
  const {
    config,
    activeProfileId,
    customProfiles,
    update,
    applyProfile,
    saveProfile,
    overwriteProfile,
    deleteProfile,
    restoreProfile,
    importProfileJson,
  } = useV2ThemeStore();

  const sidebarWidth = useV2WorkspaceStore((s) => s.sidebarWidth);
  const sidebarCollapsed = useV2WorkspaceStore((s) => s.sidebarCollapsed);
  const setSidebarWidth = useV2WorkspaceStore((s) => s.setSidebarWidth);
  const setSidebarCollapsed = useV2WorkspaceStore((s) => s.setSidebarCollapsed);

  const exportLayoutSnapshot = () => JSON.stringify(useLayoutStore.getState().rootNode);
  const importLayoutSnapshot = (snapshot: string) => {
    try {
      const parsed = JSON.parse(snapshot) as LayoutNode | null;
      if (parsed && (parsed.type === "split" || parsed.type === "leaf")) {
        useLayoutStore.getState().setRootNode(parsed, true);
      }
    } catch {}
  };

  const [advColorOpen, setAdvColorOpen] = useState(false);
  const [advSurfaceOpen, setAdvSurfaceOpen] = useState(false);
  const [advTypeOpen, setAdvTypeOpen] = useState(false);

  const currentHex = hslToHex(config.accentHue, config.accentSat, config.accentLight);
  const [hexInput, setHexInput] = useState(currentHex);
  const [profileName, setProfileName] = useState("");
  const [importText, setImportText] = useState("");
  const [showImport, setShowImport] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setHexInput(currentHex);
  }, [currentHex]);

  const isZh = config.language !== "en";
  const contrast = contrastAgainstDark(currentHex, config.bgLightness);
  const contrastGood = contrast >= 4.5;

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
        toast.success(isZh ? "已套用桌布圖片" : "Wallpaper applied");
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
    toast.success(isZh ? `已儲存「${created.name}」` : `Saved "${created.name}"`);
  };

  const handleDeleteProfile = (prof: (typeof customProfiles)[number]) => {
    deleteProfile(prof.id);
    toast(isZh ? `已刪除「${prof.name}」` : `Deleted "${prof.name}"`, {
      action: {
        label: isZh ? "復原" : "Undo",
        onClick: () => restoreProfile(prof),
      },
    });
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
      toast.success(isZh ? "已複製 JSON 至剪貼簿" : "Copied JSON to clipboard");
    } catch {
      const blob = new Blob([payload], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "catos-appearance-profile.json";
      a.click();
      URL.revokeObjectURL(url);
      toast.success(isZh ? "已下載 JSON" : "Downloaded JSON");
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
      toast.success(isZh ? `已匯入「${res.profile?.name}」` : `Imported "${res.profile?.name}"`);
    } else {
      toast.error(res.error ?? "匯入失敗");
    }
  };

  if (tab === "color") {
    return (
      <div className="space-y-5">
        <section className="space-y-2">
          <h3 className="text-t2 font-semibold text-foreground">{isZh ? "漲跌配色" : "Market Colors"}</h3>
          <div className="grid grid-cols-2 gap-2">
            {(
              [
                { id: "intl" as const, title: isZh ? "綠漲紅跌" : "Green Up", sub: isZh ? "國際" : "Intl", up: "#24C98B", down: "#F05A67" },
                { id: "tw" as const, title: isZh ? "紅漲綠跌" : "Red Up", sub: isZh ? "台股" : "Asia", up: "#F05A67", down: "#24C98B" },
              ] as const
            ).map((item) => {
              const on = config.colorConvention === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => update({ colorConvention: item.id })}
                  className="flex items-center justify-between rounded-lg px-3 py-2 text-left transition-colors cursor-pointer"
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

        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-t2 font-semibold text-foreground">{isZh ? "主題強調色" : "Accent Color"}</h3>
            <div className="flex items-center gap-2">
              <V2Tooltip label={contrastGood ? "符合 WCAG AA 可讀對比" : "對比度偏低，建議調亮"} side="top">
                <span
                  className="v2-num text-t1 px-1.5 py-0.5 rounded"
                  style={{
                    color: contrastGood ? "var(--v2-up)" : "var(--v2-warn)",
                    background: contrastGood ? "var(--v2-up-soft)" : "rgba(224,168,75,0.14)",
                  }}
                >
                  {contrast.toFixed(1)}:1
                </span>
              </V2Tooltip>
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
                  className="v2-num w-[70px] bg-transparent text-base sm:text-t2 text-foreground focus:outline-none"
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
                <V2Tooltip key={sw.name} label={sw.name} desc={sw.hex} side="top">
                  <button
                    type="button"
                    onClick={() => update({ accentHue: sw.h, accentSat: sw.s, accentLight: sw.l })}
                    className="group flex flex-col items-center gap-1 rounded-lg py-1.5 transition-colors cursor-pointer"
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
                </V2Tooltip>
              );
            })}
          </div>

          <AccentPad
            hue={config.accentHue}
            sat={config.accentSat}
            light={config.accentLight}
            onChange={(s, l) => update({ accentSat: s, accentLight: l })}
            onDragStateChange={onDragStateChange}
          />
        </section>

        <AdvancedSection
          title={isZh ? "進階色彩微調" : "Advanced Color"}
          open={advColorOpen}
          onToggle={() => setAdvColorOpen((v) => !v)}
        >
          <PrecisionSlider
            label={isZh ? "色相" : "Hue"}
            value={config.accentHue}
            min={0}
            max={360}
            step={1}
            defaultValue={SWISS_NOIR_DEFAULT.accentHue}
            formatValue={(v) => `${v}°`}
            trackBackground="linear-gradient(to right, #e05252, #e0a84b, #4ec97b, #49b8d4, #6885e0, #b56be0, #e0527d, #e05252)"
            onChange={(v) => update({ accentHue: v })}
            onDragStateChange={onDragStateChange}
          />
          <PrecisionSlider
            label={isZh ? "飽和度" : "Saturation"}
            value={config.accentSat}
            min={0}
            max={100}
            step={1}
            defaultValue={SWISS_NOIR_DEFAULT.accentSat}
            formatValue={(v) => `${v}%`}
            onChange={(v) => update({ accentSat: v })}
            onDragStateChange={onDragStateChange}
          />
          <PrecisionSlider
            label={isZh ? "明度" : "Lightness"}
            value={config.accentLight}
            min={35}
            max={82}
            step={1}
            defaultValue={SWISS_NOIR_DEFAULT.accentLight}
            formatValue={(v) => `${v}%`}
            onChange={(v) => update({ accentLight: v })}
            onDragStateChange={onDragStateChange}
          />
          <PrecisionSlider
            label={isZh ? "介面微染" : "Surface Tint"}
            value={config.tintStrength}
            min={0}
            max={100}
            step={1}
            defaultValue={SWISS_NOIR_DEFAULT.tintStrength}
            ticks={[0, 18, 50, 100]}
            formatValue={(v) => (v === 0 ? "0%" : `${v}%`)}
            onChange={(v) => update({ tintStrength: v })}
            onDragStateChange={onDragStateChange}
          />
          <div className="pt-2 space-y-2" style={{ borderTop: "1px solid var(--v2-border)" }}>
            <OsSwitch
              label={isZh ? "側邊欄微染" : "Tint Sidebar"}
              checked={config.accentOnSidebar}
              onChange={(v) => update({ accentOnSidebar: v })}
            />
            <OsSwitch
              label={isZh ? "卡片頂緣微光" : "Card Top Rim Glow"}
              checked={config.accentOnCardGlow}
              onChange={(v) => update({ accentOnCardGlow: v })}
            />
          </div>
        </AdvancedSection>
      </div>
    );
  }

  if (tab === "surface") {
    return (
      <div className="space-y-5">
        <section className="space-y-2">
          <h3 className="text-t2 font-semibold text-foreground">{isZh ? "側邊欄風格" : "Sidebar Style"}</h3>
          <div className="grid grid-cols-2 gap-2">
            {(
              [
                {
                  id: "seamless" as V2SidebarStyle,
                  name: isZh ? "A1 無縫純黑" : "A1 Seamless",
                  desc: isZh ? "融入純黑畫布、零十字硬線" : "Blends into pure canvas",
                },
                {
                  id: "floating" as V2SidebarStyle,
                  name: isZh ? "A2 浮島卡片" : "A2 Floating Card",
                  desc: isZh ? "12px 圓角同源卡、同步玻璃" : "Matches bento cards & glass",
                },
              ] as const
            ).map((s) => {
              const on = config.sidebarStyle === s.id;
              return (
                <button
                  key={s.id}
                  type="button"
                  data-testid={`surface-sidebar-style-${s.id}`}
                  onClick={() => update({ sidebarStyle: s.id })}
                  className="rounded-[9px] px-3 py-2 text-left transition-colors cursor-pointer"
                  style={{
                    border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                    background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                  }}
                >
                  <div
                    className="text-t2 font-semibold"
                    style={{ color: on ? "var(--v2-accent)" : "var(--v2-fg)" }}
                  >
                    {s.name}
                  </div>
                  <div className="mt-0.5 text-t1 text-muted-foreground">{s.desc}</div>
                </button>
              );
            })}
          </div>
        </section>

        <section className="space-y-2">
          <h3 className="text-t2 font-semibold text-foreground">{isZh ? "卡片表面" : "Card Surface"}</h3>
          <div className="grid grid-cols-3 gap-2">
            {(
              [
                { id: "oled" as V2SurfaceMaterial, name: isZh ? "黑細線 / 霧黑" : "Matte" },
                { id: "acrylic" as V2SurfaceMaterial, name: isZh ? "透感玻璃" : "Glass" },
                { id: "mica" as V2SurfaceMaterial, name: isZh ? "無框懸浮" : "Ghost" },
              ] as const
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
                      update({
                        material: "acrylic",
                        glassBlur: config.glassBlur >= 8 ? config.glassBlur : 24,
                        cardOpacity: config.cardOpacity > 85 ? 56 : Math.max(6, config.cardOpacity),
                        borderOpacity: Math.max(8, config.borderOpacity),
                      });
                    } else {
                      update({ material: "mica", cardElevation: 1, borderOpacity: 3, glassBlur: 0, shadowDepth: 0 });
                    }
                  }}
                  className="rounded-lg py-2.5 px-2 text-center text-t2 font-semibold transition-colors cursor-pointer"
                  style={{
                    border: on ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                    background: on ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                    color: on ? "var(--v2-accent)" : "var(--v2-fg)",
                  }}
                >
                  {m.name}
                </button>
              );
            })}
          </div>
        </section>

        <section className="space-y-4">
          {config.material === "oled" && (
            <>
              <div className="flex items-center justify-between gap-2">
                <span className="text-t1 text-muted-foreground">落點</span>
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
                label={isZh ? "黑度層次" : "Matte Depth"}
                value={config.cardElevation}
                min={0}
                max={10}
                step={0.5}
                defaultValue={SWISS_NOIR_DEFAULT.cardElevation}
                ticks={[0, 2, 5, 8, 10]}
                formatValue={(v) => (v <= 0.5 ? "純黑 0" : v <= 2.5 ? `細線 ${v}` : v <= 6 ? `霧黑 ${v}` : `石墨 ${v}`)}
                onChange={(v) => update({ cardElevation: v })}
                onDragStateChange={onDragStateChange}
              />
              <PrecisionSlider
                label={isZh ? "細線透明度" : "Border Opacity"}
                value={config.borderOpacity}
                min={0}
                max={24}
                step={0.5}
                defaultValue={SWISS_NOIR_DEFAULT.borderOpacity}
                ticks={[0, 4, 8.5, 14, 24]}
                formatValue={(v) => (v === 0 ? "無框" : `${v}%`)}
                onChange={(v) => update({ borderOpacity: v })}
                onDragStateChange={onDragStateChange}
              />
            </>
          )}

          {config.material === "acrylic" && (
            <>
              <div className="flex items-center justify-between gap-2">
                <span className="text-t1 text-muted-foreground">落點</span>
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
                label={isZh ? "玻璃濃度" : "Glass Density"}
                value={config.cardOpacity}
                min={4}
                max={85}
                step={1}
                defaultValue={56}
                ticks={[8, 24, 56, 80]}
                formatValue={(v) => (v <= 18 ? `超透 ${v}%` : v <= 64 ? `煙燻 ${v}%` : `深霧 ${v}%`)}
                onChange={(v) => update({ cardOpacity: v })}
                onDragStateChange={onDragStateChange}
              />
              <PrecisionSlider
                label={isZh ? "毛玻璃模糊" : "Backdrop Blur"}
                value={config.glassBlur}
                min={6}
                max={36}
                step={1}
                defaultValue={24}
                ticks={[8, 16, 24, 32]}
                formatValue={(v) => `${v}px`}
                onChange={(v) => update({ glassBlur: v })}
                onDragStateChange={onDragStateChange}
              />
              <PrecisionSlider
                label={isZh ? "折光邊緣" : "Rim Opacity"}
                value={config.borderOpacity}
                min={3}
                max={24}
                step={0.5}
                defaultValue={9}
                ticks={[4, 9, 14, 22]}
                formatValue={(v) => `${v}%`}
                onChange={(v) => update({ borderOpacity: v })}
                onDragStateChange={onDragStateChange}
              />
            </>
          )}

          {config.material === "mica" && (
            <PrecisionSlider
              label={isZh ? "常態邊線透明度" : "Idle Border"}
              value={config.borderOpacity}
              min={0}
              max={14}
              step={0.5}
              defaultValue={3}
              ticks={[0, 3, 7, 12]}
              formatValue={(v) => (v === 0 ? "隱形" : `${v}%`)}
              onChange={(v) => update({ borderOpacity: v })}
              onDragStateChange={onDragStateChange}
            />
          )}

          <PrecisionSlider
            label={isZh ? "圓角半徑" : "Corner Radius"}
            value={config.cardRadius}
            min={0}
            max={20}
            step={1}
            defaultValue={SWISS_NOIR_DEFAULT.cardRadius}
            ticks={[0, 6, 12, 16, 20]}
            formatValue={(v) => `${v}px`}
            onChange={(v) => update({ cardRadius: v })}
            onDragStateChange={onDragStateChange}
          />
        </section>

        <section className="space-y-3 pt-1" style={{ borderTop: "1px solid var(--v2-border)" }}>
          <div className="flex items-center justify-between">
            <h3 className="text-t2 font-semibold text-foreground">{isZh ? "背景底層" : "Background"}</h3>
            <V2Tooltip label="從本機載入背景圖片" side="left">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                aria-label="載入圖片"
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-t1 font-medium transition-colors hover:bg-white/[0.06] cursor-pointer"
                style={{ color: "var(--v2-accent)" }}
              >
                <Image className="size-3.5" />
                <span>{isZh ? "圖片" : "Upload"}</span>
              </button>
            </V2Tooltip>
            <input ref={fileInputRef} type="file" accept="image/*" className="hidden" onChange={handleWallpaperUpload} />
          </div>

          <div className="grid grid-cols-5 gap-1.5">
            {(
              [
                { id: "none" as V2WallpaperStyle, label: isZh ? "純黑" : "Black" },
                { id: "silver-mist" as V2WallpaperStyle, label: isZh ? "冷銀光" : "Silver" },
                { id: "ambient-aura" as V2WallpaperStyle, label: isZh ? "極光" : "Aura" },
                { id: "swiss-grid" as V2WallpaperStyle, label: isZh ? "細格" : "Grid" },
                { id: "custom-image" as V2WallpaperStyle, label: isZh ? "圖片" : "Image" },
              ] as const
            ).map((wp) => {
              const on = config.wallpaper === wp.id;
              return (
                <button
                  key={wp.id}
                  type="button"
                  data-testid={`wallpaper-opt-${wp.id}`}
                  onClick={() => update({ wallpaper: wp.id })}
                  className="rounded-md py-1.5 text-t1 font-medium cursor-pointer transition-colors"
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
              placeholder="輸入圖片網址或點右上「圖片」上傳"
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
                onDragStateChange={onDragStateChange}
              />
              <PrecisionSlider
                label={isZh ? "背景模糊" : "Background Blur"}
                value={config.wallpaperBlur}
                min={0}
                max={24}
                step={1}
                defaultValue={SWISS_NOIR_DEFAULT.wallpaperBlur}
                formatValue={(v) => `${v}px`}
                onChange={(v) => update({ wallpaperBlur: v })}
                onDragStateChange={onDragStateChange}
              />
            </div>
          )}
        </section>

        <AdvancedSection
          title={isZh ? "進階光學微調" : "Advanced Optical"}
          open={advSurfaceOpen}
          onToggle={() => setAdvSurfaceOpen((v) => !v)}
        >
          <PrecisionSlider
            label={isZh ? "畫布黑度" : "Canvas Black"}
            value={config.bgLightness}
            min={0}
            max={10}
            step={0.5}
            defaultValue={SWISS_NOIR_DEFAULT.bgLightness}
            ticks={[0, 3, 6, 10]}
            formatValue={(v) => (v === 0 ? "純黑" : `+${v}%`)}
            onChange={(v) => update({ bgLightness: v })}
            onDragStateChange={onDragStateChange}
          />
          <PrecisionSlider
            label={isZh ? "陰影深度" : "Shadow Depth"}
            value={config.shadowDepth}
            min={0}
            max={100}
            step={5}
            defaultValue={SWISS_NOIR_DEFAULT.shadowDepth}
            ticks={[0, 35, 70, 100]}
            formatValue={(v) => (v === 0 ? "純平" : `${v}%`)}
            onChange={(v) => update({ shadowDepth: v })}
            onDragStateChange={onDragStateChange}
          />
        </AdvancedSection>
      </div>
    );
  }

  if (tab === "type") {
    return (
      <div className="space-y-5">
        <section className="space-y-2">
          <h3 className="text-t2 font-semibold text-foreground">{isZh ? "語言" : "Language"}</h3>
          <div className="grid grid-cols-2 gap-2">
            {(
              [
                { id: "zh-TW", label: "繁體中文" },
                { id: "en", label: "English" },
              ] as const
            ).map((lang) => {
              const on = config.language === lang.id;
              return (
                <button
                  key={lang.id}
                  type="button"
                  onClick={() => update({ language: lang.id })}
                  className="rounded-lg px-3 py-2 text-t2 font-medium transition-colors cursor-pointer"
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

        <PrecisionSlider
          label={isZh ? "全域文字縮放" : "Text Scale"}
          value={config.fontScale}
          min={85}
          max={125}
          step={1}
          defaultValue={SWISS_NOIR_DEFAULT.fontScale}
          ticks={[85, 92, 100, 112, 125]}
          formatValue={(v) => `${v}%`}
          onChange={(v) => update({ fontScale: v })}
          onDragStateChange={onDragStateChange}
        />

        <section className="space-y-2">
          <h3 className="text-t2 font-semibold text-foreground">{isZh ? "字體" : "Font Family"}</h3>
          <div className="space-y-1.5">
            {(
              [
                { id: "inter" as V2FontFamily, name: "Inter", sample: "淨值 $68,245.18 · 清晰無襯線", font: '"Inter", "Noto Sans TC", sans-serif' },
                { id: "plex" as V2FontFamily, name: "IBM Plex Sans", sample: "淨值 $68,245.18 · 金融無襯線", font: '"IBM Plex Sans", "Noto Sans TC", sans-serif' },
                { id: "swiss-serif" as V2FontFamily, name: "Noto Serif", sample: "帳戶總覽 · 報表襯線", font: '"Noto Serif TC", Georgia, serif' },
                { id: "jetbrains" as V2FontFamily, name: "JetBrains Mono", sample: "BTC-USDT-SWAP 96,420.50 +2.14%", font: '"JetBrains Mono", "Noto Sans TC", monospace' },
              ] as const
            ).map((f) => {
              const on = config.fontFamily === f.id;
              return (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => update({ fontFamily: f.id })}
                  className="w-full rounded-lg px-3 py-2 text-left transition-colors cursor-pointer"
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

        <AdvancedSection
          title={isZh ? "進階排版與動效" : "Advanced Display"}
          open={advTypeOpen}
          onToggle={() => setAdvTypeOpen((v) => !v)}
        >
          <PrecisionSlider
            label={isZh ? "對比增強" : "Contrast"}
            value={config.contrastBoost}
            min={70}
            max={140}
            step={2}
            defaultValue={SWISS_NOIR_DEFAULT.contrastBoost}
            ticks={[75, 100, 120, 140]}
            formatValue={(v) => `${v}%`}
            onChange={(v) => update({ contrastBoost: v })}
            onDragStateChange={onDragStateChange}
          />
          <PrecisionSlider
            label={isZh ? "數值字距" : "Number Tracking"}
            value={config.monoTracking}
            min={-0.04}
            max={0.04}
            step={0.005}
            defaultValue={SWISS_NOIR_DEFAULT.monoTracking}
            ticks={[-0.04, 0, 0.04]}
            formatValue={(v) => `${v > 0 ? "+" : ""}${v.toFixed(3)}em`}
            onChange={(v) => update({ monoTracking: v })}
            onDragStateChange={onDragStateChange}
          />
          <PrecisionSlider
            label={isZh ? "間距密度" : "Density"}
            value={config.density}
            min={85}
            max={115}
            step={1}
            defaultValue={SWISS_NOIR_DEFAULT.density}
            ticks={[85, 100, 115]}
            formatValue={(v) => `${v}%`}
            onChange={(v) => update({ density: v })}
            onDragStateChange={onDragStateChange}
          />
          <PrecisionSlider
            label={isZh ? "動畫速度" : "Motion Speed"}
            value={config.motionScale}
            min={0}
            max={100}
            step={10}
            defaultValue={SWISS_NOIR_DEFAULT.motionScale}
            ticks={[0, 50, 100]}
            formatValue={(v) => (v === 0 ? "關閉" : `${v}%`)}
            onChange={(v) => update({ motionScale: v })}
            onDragStateChange={onDragStateChange}
          />
        </AdvancedSection>
      </div>
    );
  }

  // tab === "profiles"
  return (
    <div className="space-y-5">
      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="text-t2 font-semibold text-foreground">{isZh ? "儲存目前場景" : "Save Profile"}</h3>
          <div className="flex items-center gap-1">
            <V2Tooltip label={isZh ? "匯出設定 JSON（複製到剪貼簿）" : "Export JSON"} side="top">
              <button
                type="button"
                onClick={() => void handleExportCurrent()}
                aria-label="匯出 JSON"
                className="grid size-7 place-items-center rounded-md text-muted-foreground v2-icon-hover transition-colors cursor-pointer"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <Download className="size-3.5" />
              </button>
            </V2Tooltip>
            <V2Tooltip label={isZh ? "匯入設定 JSON" : "Import JSON"} side="top">
              <button
                type="button"
                onClick={() => setShowImport((v) => !v)}
                aria-label="匯入 JSON"
                className="grid size-7 place-items-center rounded-md transition-colors cursor-pointer"
                style={{
                  border: showImport ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                  background: showImport ? "var(--v2-accent-soft)" : "transparent",
                  color: showImport ? "var(--v2-accent)" : "var(--v2-muted)",
                }}
              >
                <Upload className="size-3.5" />
              </button>
            </V2Tooltip>
          </div>
        </div>

        <div className="flex gap-2">
          <input
            type="text"
            value={profileName}
            onChange={(e) => setProfileName(e.target.value)}
            placeholder={isZh ? "例：深夜盯盤、白天研究…" : "Profile name…"}
            className="flex-1 min-w-0 rounded-lg px-3 py-1.5 text-base sm:text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
            style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
            onKeyDown={(e) => {
              if (e.key === "Enter") handleSaveProfile();
            }}
          />
          <V2Tooltip label={isZh ? "儲存目前外觀與版面" : "Save current profile"} side="top">
            <button
              type="button"
              onClick={handleSaveProfile}
              aria-label="儲存場景"
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-t2 font-semibold cursor-pointer"
              style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
            >
              <Save className="size-3.5" />
              <span>{isZh ? "儲存" : "Save"}</span>
            </button>
          </V2Tooltip>
        </div>

        <div className="v2-accordion" data-open={showImport ? "true" : "false"}>
          <div className="v2-accordion-inner">
            <div className="pt-2 space-y-2">
              <textarea
                rows={4}
                value={importText}
                onChange={(e) => setImportText(e.target.value)}
                placeholder={isZh ? "貼上外觀場景 JSON…" : "Paste profile JSON…"}
                className="v2-num w-full rounded-lg p-2.5 text-base sm:text-t2 text-foreground focus:outline-none"
                style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-surface)" }}
              />
              <button
                type="button"
                onClick={handleImportCommit}
                className="w-full rounded-lg py-1.5 text-t2 font-semibold cursor-pointer"
                style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
              >
                {isZh ? "匯入並套用" : "Import & Apply"}
              </button>
            </div>
          </div>
        </div>
      </section>

      {customProfiles.length > 0 && (
        <section className="space-y-2">
          <h3 className="text-t2 font-semibold text-foreground">{isZh ? "自訂場景" : "My Profiles"}</h3>
          <div className="space-y-1.5">
            {customProfiles.map((prof) => {
              const active = activeProfileId === prof.id;
              const hex = hslToHex(prof.theme.accentHue, prof.theme.accentSat, prof.theme.accentLight);
              return (
                <div
                  key={prof.id}
                  className="flex items-center justify-between gap-2 rounded-lg px-3 py-2"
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
                      toast.success(isZh ? `已切換「${prof.name}」` : `Applied "${prof.name}"`);
                    }}
                    className="flex flex-1 min-w-0 items-center gap-2.5 text-left cursor-pointer"
                  >
                    <span className="size-3 rounded-full shrink-0" style={{ background: hex }} />
                    <div className="min-w-0">
                      <div className="text-t2 font-medium text-foreground truncate">{prof.name}</div>
                      <div className="v2-num text-t1 text-muted-foreground">
                        {MATERIAL_LABEL_ZH[prof.theme.material]} · {prof.theme.fontScale}%
                      </div>
                    </div>
                  </button>

                  <div className="flex items-center gap-0.5 shrink-0">
                    <V2Tooltip label="以目前設定更新" side="top">
                      <button
                        type="button"
                        onClick={() => {
                          overwriteProfile(prof.id, exportLayoutSnapshot(), {
                            width: sidebarWidth,
                            collapsed: sidebarCollapsed,
                          });
                          toast.success(isZh ? `已更新「${prof.name}」` : `Updated "${prof.name}"`);
                        }}
                        aria-label="更新此場景"
                        className="grid size-7 place-items-center rounded text-muted-foreground v2-icon-hover cursor-pointer"
                      >
                        <Copy className="size-3.5" />
                      </button>
                    </V2Tooltip>
                    <V2Tooltip label="刪除此場景" side="top">
                      <button
                        type="button"
                        onClick={() => handleDeleteProfile(prof)}
                        aria-label="刪除此場景"
                        className="grid size-7 place-items-center rounded text-muted-foreground hover:text-down cursor-pointer"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </V2Tooltip>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      <section className="space-y-2">
        <h3 className="text-t2 font-semibold text-foreground">{isZh ? "系統預設" : "Presets"}</h3>
        <div className="space-y-1.5">
          {BUILTIN_PROFILES.map((prof) => {
            const active = activeProfileId === prof.id;
            const hex = hslToHex(prof.theme.accentHue, prof.theme.accentSat, prof.theme.accentLight);
            return (
              <button
                key={prof.id}
                type="button"
                onClick={() => applyProfile(prof.id)}
                className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left transition-colors cursor-pointer"
                style={{
                  border: active ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                  background: active ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                }}
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <span className="size-3 rounded-full shrink-0" style={{ background: hex }} />
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="text-t2 font-medium text-foreground truncate">{prof.name}</span>
                      <span
                        className="rounded px-1.5 py-0.5 text-t1"
                        style={{ background: "rgba(255,255,255,0.07)", color: "var(--v2-muted)" }}
                      >
                        {prof.tag}
                      </span>
                    </div>
                    <div className="v2-num text-t1 text-muted-foreground">
                      {MATERIAL_LABEL_ZH[prof.theme.material]} · {prof.theme.fontScale}% · {prof.theme.cardRadius}px
                    </div>
                  </div>
                </div>
                {active && <Check className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />}
              </button>
            );
          })}
        </div>
      </section>
    </div>
  );
}
