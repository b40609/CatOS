import {
  Activity,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Palette,
  Settings2,
  ShieldCheck,
  User,
  X,
} from "lucide-react";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useIsMobile } from "@/hooks/use-mobile";
import { useRouter } from "@/lib/router";
import { useI18n } from "@/lib/i18n";
import { ACCENT_PALETTE, SURFACE_PALETTE, usePersonalOs } from "@/state/personalOsStore";
import { useCatStore } from "@/state/catStore";
import { shortId } from "@/lib/format";
import { CatAvatar } from "@/components/catos/cat-avatar";
const loadPersonalOsModal = () =>
  import("@/components/catos/personal-os-modal").then((m) => ({ default: m.PersonalOsModal }));
const LazyPersonalOsModal = lazy(loadPersonalOsModal);
import { cn } from "@/lib/utils";

const SLOT_ZH: Record<string, string> = {
  idle: "閒置",
  starting: "啟動中",
  running: "運行中",
  stopping: "停止中",
  recovery_required: "待恢復",
  unavailable: "不可用",
};

const menuRowCls =
  "flex h-10 items-center gap-2.5 rounded-xl px-2.5 text-t3 font-medium text-foreground/90 transition-colors hover:bg-white/[0.06] focus:bg-white/[0.08] focus:text-foreground [&_svg]:size-4 [&_svg]:text-muted-foreground cursor-pointer";

/**
 * 頂列最右側帳號入口與分層彈出選單（1:1 對標 Sentrix 右上漸層圓球頭像與 320px 帳號面板）
 * - 觸發器為純淨 34x34px 立體漸層光球（不印符號或亂碼，滑過顯示名稱）
 * - 下拉 320px 面板：身分標頭 → 66px 雙格引擎/槽位摘要卡 → 5 組常用任務列 → 預設收合的實例診斷資訊
 */
export function AccountMenu() {
  const service = useCatStore((s) => s.service);
  const connStatus = useCatStore((s) => s.connection.status);
  const connHttpStatus = useCatStore((s) => s.connection.http_status);
  const { language } = useI18n();
  const { navigate } = useRouter();
  const isZh = language === "zh-TW";

  const engineOnline = connStatus === "ok";
  const instanceId = service?.instance_id ?? null;
  const instanceShort = instanceId ? shortId(instanceId, 8) : "—";

  const [copied, setCopied] = useState(false);
  const [diagOpen, setDiagOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [desktopOpen, setDesktopOpen] = useState(false);
  const desktopWrapRef = useRef<HTMLDivElement>(null);
  const isMobile = useIsMobile();

  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobileOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [mobileOpen]);

  useEffect(() => {
    if (!desktopOpen) return;
    const onMouseDown = (e: MouseEvent) => {
      if (desktopWrapRef.current && !desktopWrapRef.current.contains(e.target as Node)) {
        setDesktopOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDesktopOpen(false);
    };
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [desktopOpen]);

  const avatarId = usePersonalOs((s) => s.avatarId);
  const customAvatarUrl = usePersonalOs((s) => s.customAvatarUrl);
  const displayName = usePersonalOs((s) => s.displayName);
  const surfaceTone = usePersonalOs((s) => s.surfaceTone);
  const accentColor = usePersonalOs((s) => s.accentColor);

  const [isModalOpen, setIsModalOpen] = useState(false);
  const [modalTab, setModalTab] = useState<"presets" | "identity" | "theme" | "trading" | "api">("presets");

  const openPreferences = (tab: "presets" | "identity" | "theme" | "trading" | "api") => {
    setMobileOpen(false);
    setDesktopOpen(false);
    setModalTab(tab);
    setIsModalOpen(true);
  };

  const effectiveName = displayName || "CatOS";
  const activeAccent = ACCENT_PALETTE[accentColor] || ACCENT_PALETTE.amber;
  const activeSurface = SURFACE_PALETTE[surfaceTone] || SURFACE_PALETTE.oled;

  const dotClass = engineOnline
    ? "bg-emerald-400"
    : connStatus === "loading" || connStatus === "idle"
    ? "bg-zinc-500"
    : "bg-rose-400";

  const menuOpen = isMobile ? mobileOpen : desktopOpen;

  const renderHeaderIdentity = () => (
    <div className="flex items-center gap-3 px-1 pb-3">
      <button
        type="button"
        onClick={() => openPreferences("identity")}
        title={isZh ? "更換頭貼或編輯個人檔案" : "Change avatar or edit profile"}
        className="rounded-full transition-transform hover:scale-105 active:scale-95 cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/60"
      >
        <CatAvatar avatarId={avatarId} customUrl={customAvatarUrl} size="lg" />
      </button>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-semibold text-foreground">{effectiveName}</p>
        <button
          type="button"
          onClick={() => openPreferences("identity")}
          className="mt-0.5 inline-flex items-center gap-0.5 text-t2 text-muted-foreground hover:text-foreground cursor-pointer"
        >
          {isZh ? "編輯個人資料" : "Edit profile"}
          <ChevronRight className="size-3" />
        </button>
      </div>
      {isMobile && (
        <button
          type="button"
          onClick={() => setMobileOpen(false)}
          aria-label={isZh ? "關閉帳號選單" : "Close account menu"}
          className="touch-hit grid size-8 shrink-0 place-items-center rounded-full bg-white/[0.07] text-muted-foreground hover:text-foreground cursor-pointer"
        >
          <X className="size-4" />
        </button>
      )}
    </div>
  );

  const renderStatusGrid = () => (
    <div className="mb-2.5 grid grid-cols-2 gap-2 rounded-xl border border-white/[0.06] bg-white/[0.04] p-2.5">
      <div className="min-w-0">
        <div className="text-t1 text-muted-foreground">
          {isZh ? "本機引擎" : "Local Engine"}
        </div>
        <div className="mt-1 flex items-center gap-1.5 text-t3 font-semibold text-foreground">
          <span className={cn("size-2 shrink-0 rounded-full", dotClass)} />
          <span className="truncate">
            {engineOnline
              ? isZh ? "已連線" : "Online"
              : connStatus === "loading" || connStatus === "idle"
              ? isZh ? "連線中" : "Connecting"
              : isZh ? "異常" : "Offline"}
          </span>
        </div>
      </div>
      <div className="min-w-0 border-l border-white/[0.07] pl-2.5">
        <div className="text-t1 text-muted-foreground">
          {isZh ? "執行槽位" : "Slot"}
        </div>
        <div className="mt-1 truncate text-t3 font-semibold text-foreground">
          {service
            ? isZh
              ? SLOT_ZH[service.slot] ?? service.slot
              : service.slot
            : "—"}
        </div>
      </div>
    </div>
  );

  const renderDiagSection = () => (
    <div className="mt-2.5 border-t border-white/[0.07] pt-2">
      <button
        type="button"
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setDiagOpen((v) => !v);
        }}
        aria-expanded={diagOpen}
        className="flex h-9 md:h-8 w-full items-center justify-between rounded-lg px-2 text-t2 text-muted-foreground transition-colors hover:bg-white/[0.05] hover:text-foreground cursor-pointer"
      >
        <span>{isZh ? "實例診斷資訊" : "Instance diagnostics"}</span>
        <ChevronDown
          className={cn(
            "size-3.5 transition-transform duration-150",
            diagOpen && "rotate-180"
          )}
        />
      </button>

      {diagOpen && (
        <div className="mt-1.5 space-y-1.5 rounded-xl bg-black/35 px-2.5 py-2 text-t1 num">
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Instance</span>
            <div className="flex items-center gap-1.5 text-foreground/90">
              <span>{instanceShort}</span>
              {instanceId && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    navigator.clipboard?.writeText(instanceId);
                    setCopied(true);
                    setTimeout(() => setCopied(false), 1200);
                  }}
                  className="rounded p-0.5 text-muted-foreground hover:text-foreground cursor-pointer"
                  title={isZh ? "複製完整 instance id" : "Copy full instance id"}
                >
                  {copied ? <Check className="size-3 text-emerald-400" /> : <Copy className="size-3" />}
                </button>
              )}
            </div>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Build</span>
            <span className="text-foreground/90">
              {service ? `${shortId(service.build_id, 8)}${service.restart_required ? " · drift" : ""}` : "—"}
            </span>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Endpoint</span>
            <span className={engineOnline ? "text-emerald-400" : "text-muted-foreground"}>
              127.0.0.1:8770{connHttpStatus ? ` · ${connHttpStatus}` : ""}
            </span>
          </div>
        </div>
      )}
    </div>
  );

  return (
    <>
      {isMobile ? (
        <>
          <button
            type="button"
            onClick={() => setMobileOpen((v) => !v)}
            aria-expanded={mobileOpen}
            aria-label={isZh ? "開啟帳號與個人檔案選單" : "Open account menu"}
            title={effectiveName}
            className="touch-hit group relative grid size-9 shrink-0 place-items-center rounded-full outline-none select-none cursor-pointer focus-visible:ring-2 focus-visible:ring-primary/70"
          >
            <CatAvatar
              avatarId={avatarId}
              customUrl={customAvatarUrl}
              size="md"
              className="transition-transform duration-150 group-hover:scale-105 group-active:scale-95 group-hover:ring-primary/50"
            />
          </button>

          {mobileOpen &&
            typeof document !== "undefined" &&
            createPortal(
              <div className="fixed inset-0 z-50 flex flex-col justify-end">
                <div
                  onClick={() => setMobileOpen(false)}
                  className="fixed inset-0 bg-black/65 backdrop-blur-xs"
                />
                <div
                  role="dialog"
                  aria-label={isZh ? "帳號與個人檔案" : "Account & Profile"}
                  className="relative z-10 w-full max-h-[84dvh] overflow-y-auto overscroll-contain rounded-t-2xl border-t border-white/[0.12] bg-popover px-4 pt-2.5 pb-[max(1.5rem,env(safe-area-inset-bottom))] shadow-2xl"
                >
                  <div className="mx-auto mb-2.5 h-1 w-9 rounded-full bg-white/20" aria-hidden="true" />
                  {renderHeaderIdentity()}
                  {renderStatusGrid()}
                  <div className="space-y-0.5">
                    <button type="button" onClick={() => openPreferences("identity")} className={cn(menuRowCls, "w-full h-11")}>
                      <User />
                      <span>{isZh ? "個人檔案與名稱" : "Profile & Name"}</span>
                      <span className="ml-auto truncate max-w-[110px] text-t2 text-muted-foreground">{effectiveName}</span>
                    </button>
                    <button type="button" onClick={() => openPreferences("theme")} className={cn(menuRowCls, "w-full h-11")}>
                      <Palette />
                      <span>{isZh ? "外觀與偏好" : "Preferences"}</span>
                      <span className="ml-auto inline-flex items-center gap-1.5 text-t2 text-muted-foreground">
                        <span className="size-2 rounded-full" style={{ backgroundColor: activeAccent.hex }} />
                        <span>{activeSurface.nameZh.split(" ")[0]} · {activeAccent.nameZh}</span>
                      </span>
                    </button>
                    <button type="button" onClick={() => { setMobileOpen(false); navigate("/strategies"); }} className={cn(menuRowCls, "w-full h-11")}>
                      <Activity />
                      <span>{isZh ? "策略中心" : "Strategy Hub"}</span>
                      <ChevronRight className="ml-auto size-3.5 text-muted-foreground/70" />
                    </button>
                    <button type="button" onClick={() => { setMobileOpen(false); navigate("/risk"); }} className={cn(menuRowCls, "w-full h-11")}>
                      <ShieldCheck />
                      <span>{isZh ? "風控中心" : "Risk Control"}</span>
                      <ChevronRight className="ml-auto size-3.5 text-muted-foreground/70" />
                    </button>
                    <button type="button" onClick={() => { setMobileOpen(false); navigate("/settings"); }} className={cn(menuRowCls, "w-full h-11")}>
                      <Settings2 />
                      <span>{isZh ? "系統設定" : "System Settings"}</span>
                      <ChevronRight className="ml-auto size-3.5 text-muted-foreground/70" />
                    </button>
                  </div>
                  {renderDiagSection()}
                </div>
              </div>,
              document.body,
            )}
        </>
      ) : (
        <div ref={desktopWrapRef} className="relative inline-flex items-center select-none">
          <button
            type="button"
            onClick={() => setDesktopOpen((v) => !v)}
            aria-expanded={desktopOpen}
            aria-haspopup="menu"
            aria-label={isZh ? "開啟帳號與個人檔案選單" : "Open account menu"}
            title={effectiveName}
            onPointerEnter={() => { void loadPersonalOsModal(); }}
            className="touch-hit group relative grid size-9 shrink-0 place-items-center rounded-full outline-none select-none cursor-pointer focus-visible:ring-2 focus-visible:ring-primary/70"
          >
            <CatAvatar
              avatarId={avatarId}
              customUrl={customAvatarUrl}
              size="md"
              className="transition-transform duration-150 group-hover:scale-105 group-active:scale-95 group-hover:ring-primary/50"
            />
          </button>

          {menuOpen && (
            <div
              role="menu"
              aria-label={isZh ? "帳號與個人檔案" : "Account & Profile"}
              className="absolute right-0 top-11 z-50 w-[min(320px,calc(100vw-24px))] rounded-2xl border border-white/[0.10] bg-popover p-3 shadow-[0_20px_56px_rgba(0,0,0,0.85)] catos-pop-enter"
            >
              {renderHeaderIdentity()}
              {renderStatusGrid()}

              <div className="space-y-0.5">
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => openPreferences("identity")}
                  className={cn(menuRowCls, "w-full text-left")}
                >
                  <User />
                  <span>{isZh ? "個人檔案與名稱" : "Profile & Name"}</span>
                  <span className="ml-auto truncate max-w-[110px] text-t2 text-muted-foreground">
                    {effectiveName}
                  </span>
                </button>

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => openPreferences("theme")}
                  className={cn(menuRowCls, "w-full text-left")}
                >
                  <Palette />
                  <span>{isZh ? "外觀與偏好" : "Preferences"}</span>
                  <span className="ml-auto inline-flex items-center gap-1.5 text-t2 text-muted-foreground">
                    <span
                      className="size-2 rounded-full"
                      style={{ backgroundColor: activeAccent.hex }}
                    />
                    <span>
                      {activeSurface.nameZh.split(" ")[0]} · {activeAccent.nameZh}
                    </span>
                  </span>
                </button>

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setDesktopOpen(false);
                    navigate("/strategies");
                  }}
                  className={cn(menuRowCls, "w-full text-left")}
                >
                  <Activity />
                  <span>{isZh ? "策略中心" : "Strategy Hub"}</span>
                  <ChevronRight className="ml-auto size-3.5 text-muted-foreground/70" />
                </button>

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setDesktopOpen(false);
                    navigate("/risk");
                  }}
                  className={cn(menuRowCls, "w-full text-left")}
                >
                  <ShieldCheck />
                  <span>{isZh ? "風控中心" : "Risk Control"}</span>
                  <ChevronRight className="ml-auto size-3.5 text-muted-foreground/70" />
                </button>

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setDesktopOpen(false);
                    navigate("/settings");
                  }}
                  className={cn(menuRowCls, "w-full text-left")}
                >
                  <Settings2 />
                  <span>{isZh ? "系統設定" : "System Settings"}</span>
                  <ChevronRight className="ml-auto size-3.5 text-muted-foreground/70" />
                </button>
              </div>

              {renderDiagSection()}
            </div>
          )}
        </div>
      )}

      {isModalOpen && (
        <Suspense fallback={null}>
          <LazyPersonalOsModal
            isOpen={isModalOpen}
            onClose={() => setIsModalOpen(false)}
            initialTab={modalTab}
          />
        </Suspense>
      )}
    </>
  );
}
