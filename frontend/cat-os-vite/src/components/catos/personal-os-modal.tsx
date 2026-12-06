import { useState, useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Camera, Check, X } from "lucide-react";
import {
  usePersonalOs,
  THEME_PRESETS,
  ACCENT_PALETTE,
  SURFACE_PALETTE,
  COLOR_CONVENTIONS,
  FONT_SCALES,
  FONT_FAMILIES,
  type AccentColor,
  type SurfaceTone,
  type FontScale,
  type ColorConvention,
  type FontFamily,
} from "@/state/personalOsStore";
import { CatAvatar } from "@/components/catos/cat-avatar";
import { useCatStore } from "@/state/catStore";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

type LegacyTab = "presets" | "theme" | "trading" | "identity" | "api";
type Tab = "theme" | "trading" | "identity" | "api";

const TABS: { id: Tab; zh: string; en: string }[] = [
  { id: "theme", zh: "外觀", en: "Look" },
  { id: "trading", zh: "看盤", en: "Market" },
  { id: "identity", zh: "個人資料", en: "Profile" },
  { id: "api", zh: "連線", en: "Service" },
];

const normalizeTab = (tab: LegacyTab): Tab => (tab === "presets" ? "theme" : tab);

/** 「綠漲紅跌 (國際標準)」→ ["綠漲紅跌", "國際標準"]；「IBM Plex Sans（旗艦推薦）」→ ["IBM Plex Sans", "旗艦推薦"] */
const splitLabel = (label: string): [string, string] => {
  const m = label.match(/^(.*?)\s*[（(](.*?)[）)]\s*$/);
  return m ? [m[1], m[2]] : [label, ""];
};

function Section({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="space-y-2">
      <div className="flex items-baseline justify-between gap-3 px-1">
        <h3 className="text-sm font-medium text-muted-foreground sm:text-t3">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

function List({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="overflow-hidden rounded-[6px] border border-white/[0.07] bg-surface divide-y divide-white/[0.06]"
    >
      {children}
    </div>
  );
}

function OptionRow({
  selected,
  onSelect,
  leading,
  title,
  hint,
  trailing,
}: {
  selected: boolean;
  onSelect: () => void;
  leading?: ReactNode;
  title: ReactNode;
  hint?: ReactNode;
  trailing?: ReactNode;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      onClick={onSelect}
      className={cn(
        "flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left transition-colors cursor-pointer sm:min-h-12 sm:py-2.5",
        selected ? "bg-white/[0.04]" : "hover:bg-white/[0.04]"
      )}
    >
      {leading && <span className="flex shrink-0 items-center">{leading}</span>}
      <span className="min-w-0 flex-1">
        <span className={cn("block text-base leading-snug sm:text-sm", selected ? "font-semibold text-foreground" : "text-foreground/90")}>
          {title}
        </span>
        {hint && <span className="mt-0.5 block text-t4 leading-snug text-muted-foreground sm:text-t2">{hint}</span>}
      </span>
      {trailing && <span className="flex shrink-0 items-center gap-2">{trailing}</span>}
      <span className="grid size-5 shrink-0 place-items-center">
        {selected && <Check className="size-[18px] text-primary" strokeWidth={2.6} />}
      </span>
    </button>
  );
}

function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
  columns,
}: {
  label: string;
  value: T;
  options: { id: T; label: ReactNode }[];
  onChange: (v: T) => void;
  columns: number;
}) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="grid gap-0.5 rounded-[6px] border border-white/[0.08] bg-white/[0.04] p-0.5"
      style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
    >
      {options.map((opt) => {
        const selected = opt.id === value;
        return (
          <button
            key={opt.id}
            type="button"
            role="radio"
            aria-checked={selected}
            onClick={() => onChange(opt.id)}
            className={cn(
              "h-10 whitespace-nowrap rounded-[4px] px-1 text-sm transition-colors cursor-pointer sm:h-9 sm:text-t3",
              selected
                ? "bg-white/[0.14] font-semibold text-foreground"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

export function PersonalOsModal({
  isOpen,
  onClose,
  initialTab = "presets",
}: {
  isOpen: boolean;
  onClose: () => void;
  initialTab?: LegacyTab;
}) {
  const { language } = useI18n();
  const isZh = language === "zh-TW";
  const [activeTab, setActiveTab] = useState<Tab>(normalizeTab(initialTab));

  const {
    avatarId,
    customAvatarUrl,
    setCustomAvatarUrl,
    displayName,
    setDisplayName,
    surfaceTone,
    setSurfaceTone,
    accentColor,
    setAccentColor,
    fontFamily,
    setFontFamily,
    colorConvention,
    setColorConvention,
    fontScale,
    setFontScale,
    applyPreset,
  } = usePersonalOs();
  const connection = useCatStore((s) => s.connection);
  const service = useCatStore((s) => s.service);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [nameInput, setNameInput] = useState(displayName);
  const [savedToast, setSavedToast] = useState(false);

  const handleAvatarUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !file.type.startsWith("image/")) return;
    const reader = new FileReader();
    reader.onload = () => {
      const src = typeof reader.result === "string" ? reader.result : "";
      if (!src) return;
      const img = new Image();
      img.onload = () => {
        const size = 160;
        const canvas = document.createElement("canvas");
        canvas.width = size;
        canvas.height = size;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        const minSide = Math.min(img.width, img.height);
        const sx = (img.width - minSide) / 2;
        const sy = (img.height - minSide) / 2;
        ctx.drawImage(img, sx, sy, minSide, minSide, 0, 0, size, size);
        try {
          setCustomAvatarUrl(canvas.toDataURL("image/webp", 0.88));
        } catch {
          setCustomAvatarUrl(canvas.toDataURL("image/png"));
        }
      };
      img.src = src;
    };
    reader.readAsDataURL(file);
    e.target.value = "";
  };

  useEffect(() => {
    if (isOpen) {
      setActiveTab(normalizeTab(initialTab));
      setNameInput(displayName);
    }
  }, [isOpen, initialTab, displayName]);

  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [isOpen, onClose]);

  if (!isOpen || typeof document === "undefined") return null;

  const handleSaveIdentity = (e: React.FormEvent) => {
    e.preventDefault();
    if (nameInput.trim()) setDisplayName(nameInput.trim());
    setSavedToast(true);
    setTimeout(() => setSavedToast(false), 1500);
  };

  const currentScale = FONT_SCALES[fontScale] || FONT_SCALES["standard-100"];

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/70 sm:items-center sm:p-4 animate-in fade-in duration-150">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="personal-os-title"
        className="relative flex h-[85dvh] w-full flex-col overflow-hidden rounded-t-[10px] border-t border-white/[0.08] bg-background text-foreground shadow-2xl sm:h-[min(680px,86dvh)] sm:max-w-[560px] sm:rounded-[6px] sm:border"
      >
        {/* 標題列：標題＋完成（iOS 表單慣例，按鈕永遠單行） */}
        <header className="shrink-0 border-b border-white/[0.07] px-4 pt-2.5 pb-3 sm:px-5 sm:pt-4">
          <div className="mx-auto mb-2.5 h-1 w-9 rounded-full bg-white/20 sm:hidden" aria-hidden="true" />
          <div className="flex items-center justify-between gap-3">
            <h2 id="personal-os-title" className="text-lg font-semibold text-foreground sm:text-base">
              {isZh ? "外觀與偏好" : "Preferences"}
            </h2>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={onClose}
                className="h-9 whitespace-nowrap rounded-[6px] bg-primary px-4 text-sm font-semibold text-primary-foreground transition-colors hover:bg-primary/90 cursor-pointer sm:text-t3"
              >
                {isZh ? "完成" : "Done"}
              </button>
              <button
                type="button"
                onClick={onClose}
                aria-label={isZh ? "關閉" : "Close"}
                className="hidden size-9 place-items-center rounded-[6px] text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground cursor-pointer sm:grid"
              >
                <X className="size-4" />
              </button>
            </div>
          </div>
          <div className="mt-3">
            <Segmented
              label={isZh ? "設定分類" : "Sections"}
              value={activeTab}
              columns={TABS.length}
              onChange={setActiveTab}
              options={TABS.map((t) => ({ id: t.id, label: isZh ? t.zh : t.en }))}
            />
          </div>
        </header>

        {/* 內容區：單欄分組清單，選項名稱完整顯示 */}
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-4 pb-[max(1.25rem,var(--safe-bottom))] sm:px-5 space-y-5">
          {activeTab === "theme" && (
            <>
              <Section title={isZh ? "快速套用" : "Presets"}>
                <List label={isZh ? "快速套用" : "Presets"}>
                  {THEME_PRESETS.map((preset) => {
                    const pSurf = SURFACE_PALETTE[preset.surfaceTone];
                    const pAcc = ACCENT_PALETTE[preset.accentColor];
                    const pConv = COLOR_CONVENTIONS[preset.colorConvention];
                    const isCurrent =
                      surfaceTone === preset.surfaceTone &&
                      accentColor === preset.accentColor &&
                      colorConvention === preset.colorConvention;
                    const [name, note] = splitLabel(isZh ? preset.nameZh : preset.nameEn);
                    return (
                      <OptionRow
                        key={preset.id}
                        selected={isCurrent}
                        onSelect={() => applyPreset(preset.id)}
                        leading={
                          <span
                            className="grid size-8 place-items-center rounded-[6px] border border-white/[0.12]"
                            style={{ backgroundColor: pSurf.bg }}
                          >
                            <span className="size-3 rounded-full" style={{ backgroundColor: pAcc.hex }} />
                          </span>
                        }
                        title={name}
                        hint={note || undefined}
                        trailing={
                          <span className="flex items-center gap-1">
                            <span className="size-2 rounded-full" style={{ backgroundColor: pConv.upHex }} />
                            <span className="size-2 rounded-full" style={{ backgroundColor: pConv.downHex }} />
                          </span>
                        }
                      />
                    );
                  })}
                </List>
              </Section>

              <Section
                title={isZh ? "強調色" : "Accent"}
                aside={<span className="text-t2 text-foreground/80">{ACCENT_PALETTE[accentColor]?.nameZh}</span>}
              >
                <div role="radiogroup" aria-label={isZh ? "強調色" : "Accent"} className="grid grid-cols-4 gap-2 sm:grid-cols-8">
                  {(Object.keys(ACCENT_PALETTE) as AccentColor[]).map((accKey) => {
                    const item = ACCENT_PALETTE[accKey];
                    const selected = accentColor === accKey;
                    return (
                      <button
                        key={accKey}
                        type="button"
                        role="radio"
                        aria-checked={selected}
                        aria-label={isZh ? item.nameZh : item.nameEn}
                        title={isZh ? item.nameZh : item.nameEn}
                        onClick={() => setAccentColor(accKey)}
                        className={cn(
                          "flex h-16 flex-col items-center justify-center gap-2 rounded-[6px] border transition-colors cursor-pointer sm:h-14",
                          selected
                            ? "border-white/[0.22] bg-white/[0.08]"
                            : "border-white/[0.07] bg-surface hover:bg-white/[0.05]"
                        )}
                      >
                        <span
                          className={cn("grid size-5 place-items-center rounded-full", selected && "ring-2 ring-offset-2 ring-offset-popover")}
                          style={{ backgroundColor: item.hex, ["--tw-ring-color" as string]: item.hex }}
                        >
                          {selected && <Check className="size-3" style={{ color: item.foreground }} strokeWidth={3} />}
                        </span>
                        <span className={cn("whitespace-nowrap text-t3 sm:text-t1", selected ? "text-foreground" : "text-muted-foreground")}>{isZh ? item.nameZh : item.nameEn}</span>
                      </button>
                    );
                  })}
                </div>
              </Section>

              <Section title={isZh ? "背景" : "Background"}>
                <List label={isZh ? "背景" : "Background"}>
                  {(Object.keys(SURFACE_PALETTE) as SurfaceTone[]).map((toneKey) => {
                    const item = SURFACE_PALETTE[toneKey];
                    return (
                      <OptionRow
                        key={toneKey}
                        selected={surfaceTone === toneKey}
                        onSelect={() => setSurfaceTone(toneKey)}
                        leading={
                          <span
                            className="size-6 rounded-full border border-white/[0.16]"
                            style={{ backgroundColor: item.bg }}
                          />
                        }
                        title={isZh ? item.nameZh : item.nameEn}
                      />
                    );
                  })}
                </List>
              </Section>

              <Section title={isZh ? "字體" : "Typeface"}>
                <List label={isZh ? "字體" : "Typeface"}>
                  {(Object.keys(FONT_FAMILIES) as FontFamily[]).map((fKey) => {
                    const item = FONT_FAMILIES[fKey];
                    const [name] = splitLabel(isZh ? item.nameZh : item.nameEn);
                    return (
                      <OptionRow
                        key={fKey}
                        selected={fontFamily === fKey}
                        onSelect={() => setFontFamily(fKey)}
                        title={<span style={{ fontFamily: item.cssFamily }}>{name}</span>}
                        trailing={
                          <span className="text-t3 text-muted-foreground" style={{ fontFamily: item.cssFamily }}>
                            Aa 123
                          </span>
                        }
                      />
                    );
                  })}
                </List>
              </Section>
            </>
          )}

          {activeTab === "trading" && (
            <>
              <Section title={isZh ? "漲跌顏色" : "Price colors"}>
                <List label={isZh ? "漲跌顏色" : "Price colors"}>
                  {(Object.keys(COLOR_CONVENTIONS) as ColorConvention[]).map((convKey) => {
                    const item = COLOR_CONVENTIONS[convKey];
                    const [name, note] = splitLabel(item.nameZh);
                    return (
                      <OptionRow
                        key={convKey}
                        selected={colorConvention === convKey}
                        onSelect={() => setColorConvention(convKey)}
                        title={name}
                        hint={note || undefined}
                        trailing={
                          <span className="flex items-center gap-2 font-mono text-t3 font-semibold tabular-nums">
                            <span style={{ color: item.upHex }}>+12%</span>
                            <span style={{ color: item.downHex }}>-8%</span>
                          </span>
                        }
                      />
                    );
                  })}
                </List>
              </Section>

              <Section
                title={isZh ? "字級" : "Text size"}
                aside={<span className="text-t2 text-foreground/80">{currentScale.nameZh.split(" ")[1] ?? ""}</span>}
              >
                <Segmented
                  label={isZh ? "字級" : "Text size"}
                  value={fontScale}
                  columns={5}
                  onChange={(v) => setFontScale(v)}
                  options={(Object.keys(FONT_SCALES) as FontScale[]).map((k) => ({
                    id: k,
                    label: <span className="font-mono tabular-nums">{FONT_SCALES[k].nameZh.split(" ")[0]}</span>,
                  }))}
                />
              </Section>
            </>
          )}

          {activeTab === "identity" && (
            <form onSubmit={handleSaveIdentity} className="flex flex-col items-center pt-2">
              <input ref={fileInputRef} type="file" accept="image/*" onChange={handleAvatarUpload} className="hidden" />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                aria-label={isZh ? "更換頭像" : "Change photo"}
                className="relative rounded-full cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/60"
              >
                <CatAvatar avatarId={avatarId} customUrl={customAvatarUrl} size="2xl" />
                <span className="absolute -bottom-0.5 -right-0.5 grid size-8 place-items-center rounded-full border border-white/[0.12] bg-surface text-foreground/90">
                  <Camera className="size-4" />
                </span>
              </button>
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="mt-3 text-sm text-foreground/85 hover:text-foreground cursor-pointer"
              >
                {isZh ? "更換頭像" : "Change photo"}
              </button>
              {customAvatarUrl && (
                <button
                  type="button"
                  onClick={() => setCustomAvatarUrl("")}
                  className="mt-1.5 text-sm font-medium text-bad cursor-pointer"
                >
                  {isZh ? "移除頭像" : "Remove photo"}
                </button>
              )}

              <label className="mt-6 block w-full space-y-1.5">
                <span className="block px-1 text-sm font-medium text-muted-foreground sm:text-t3">{isZh ? "名稱" : "Name"}</span>
                <input
                  type="text"
                  value={nameInput}
                  onChange={(e) => setNameInput(e.target.value)}
                  maxLength={24}
                  className="h-12 w-full rounded-[6px] border border-white/[0.1] bg-surface px-3.5 text-base text-foreground focus:border-primary/70 focus:outline-none sm:h-10 sm:text-t4"
                  placeholder="CatOS"
                />
                <span className="block px-1 text-t3 text-muted-foreground sm:text-t2">
                  {isZh ? "顯示在頂欄與帳號選單，只存在這台裝置。" : "Shown in the top bar and account menu; stored on this device only."}
                </span>
              </label>

              <div className="mt-6 grid w-full grid-cols-2 gap-3">
                <button
                  type="button"
                  onClick={() => setNameInput(displayName)}
                  disabled={nameInput === displayName}
                  className="h-12 whitespace-nowrap rounded-[6px] border border-white/[0.12] text-base font-medium text-foreground transition-colors hover:bg-white/[0.05] disabled:opacity-40 cursor-pointer sm:h-10 sm:text-t3"
                >
                  {isZh ? "取消" : "Cancel"}
                </button>
                <button
                  type="submit"
                  disabled={!nameInput.trim() || nameInput.trim() === displayName}
                  className="inline-flex h-12 items-center justify-center gap-1.5 whitespace-nowrap rounded-[6px] bg-primary text-base font-semibold text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-40 cursor-pointer sm:h-10 sm:text-t3"
                >
                  {savedToast && <Check className="size-4" />}
                  {savedToast ? (isZh ? "已儲存" : "Saved") : isZh ? "儲存" : "Save"}
                </button>
              </div>
            </form>
          )}

          {activeTab === "api" && (
            <Section title={isZh ? "本機服務" : "Local service"}>
              <dl className="overflow-hidden rounded-[6px] border border-white/[0.07] bg-surface divide-y divide-white/[0.06]">
                {[
                  {
                    k: isZh ? "連線" : "Connection",
                    v: (
                      <span className={cn("font-semibold", connection.status === "ok" ? "text-up" : "text-muted-foreground")}>
                        {connection.status === "ok" ? (isZh ? "正常" : "OK") : connection.status}
                      </span>
                    ),
                  },
                  { k: isZh ? "位址" : "Address", v: <span className="font-mono">{window.location.host}</span> },
                  { k: isZh ? "儲存" : "Storage", v: <span className="font-mono">SQLite (WAL)</span> },
                  ...(service
                    ? [{ k: isZh ? "實例" : "Instance", v: <span className="font-mono break-all">{service.instance_id}</span> }]
                    : []),
                ].map((row) => (
                  <div key={row.k} className="flex min-h-14 items-center justify-between gap-4 px-4 py-3 text-base sm:min-h-12 sm:text-sm">
                    <dt className="shrink-0 text-muted-foreground">{row.k}</dt>
                    <dd className="min-w-0 text-right text-foreground">{row.v}</dd>
                  </div>
                ))}
              </dl>
              <p className="px-1 text-t4 leading-relaxed text-muted-foreground sm:text-t2">
                {isZh
                  ? "OKX 金鑰只由本機服務讀取，網頁不輸入、不保存。"
                  : "OKX keys are read by the local service only; this page never asks for or stores them."}
              </p>
            </Section>
          )}
        </div>
      </div>
    </div>,
    document.body
  );
}
