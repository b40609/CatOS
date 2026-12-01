import {
  Check,
  ChevronDown,
  ChevronRight,
  ChevronsUpDown,
  Copy,
  Globe,
  Palette,
  Radio,
  TrendingUp,
  User,
} from "lucide-react";
import { useState } from "react";
import { useRouter } from "@/lib/router";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useI18n } from "@/lib/i18n";
import { ACCENT_PALETTE, SURFACE_PALETTE, usePersonalOs } from "@/state/personalOsStore";
import { useCatStore, type ConnectionStatus } from "@/state/catStore";
import { shortId } from "@/lib/format";
import { PersonalOsModal } from "@/components/catos/personal-os-modal";
import { cn } from "@/lib/utils";

const STATUS_ZH: Record<ConnectionStatus, string> = {
  idle: "待機中",
  loading: "連線中",
  ok: "本機模擬 · 已連線",
  error: "連線異常",
  unavailable: "服務不可用",
  mode_not_open: "模式未開放",
};

const STATUS_EN: Record<ConnectionStatus, string> = {
  idle: "Idle",
  loading: "Connecting",
  ok: "Local · Online",
  error: "Error",
  unavailable: "Unavailable",
  mode_not_open: "Locked",
};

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
 * 左下角個人檔案與偏好選單（對標 Sentrix 帳號面板結構與視覺層級）
 * - 觸發器：Sentrix 同款漸層球形頭像 + 單行零破版狀態（靜態實心狀態點，無呼吸動畫）
 * - 彈出面板 320px：身分標頭 → 雙格執行摘要卡 → 4 組清晰入口 → 語言分段 → 預設收合的實例診斷資訊
 */
export function AccountMenu({ isFolded = false }: { isFolded?: boolean }) {
  const service = useCatStore((s) => s.service);
  const connection = useCatStore((s) => s.connection);
  const { language, setLanguage } = useI18n();
  const { navigate } = useRouter();
  const isZh = language === "zh-TW";

  const engineOnline = connection.status === "ok";
  const statusLine = isZh ? STATUS_ZH[connection.status] : STATUS_EN[connection.status];
  const instanceId = service?.instance_id ?? null;
  const instanceShort = instanceId ? shortId(instanceId, 8) : "—";

  const [copied, setCopied] = useState(false);
  const [diagOpen, setDiagOpen] = useState(false);

  const {
    avatar,
    displayName,
    subAccountAlias,
    traderBadge,
    surfaceTone,
    accentColor,
    colorConvention,
    fontScale,
  } = usePersonalOs();

  const [isModalOpen, setIsModalOpen] = useState(false);
  const [modalTab, setModalTab] = useState<"presets" | "identity" | "theme" | "trading" | "api">("presets");

  const openPreferences = (tab: "presets" | "identity" | "theme" | "trading" | "api") => {
    setModalTab(tab);
    setIsModalOpen(true);
  };

  const effectiveName = displayName || "CatOS";
  const avatarGlyph = avatar?.trim() ? avatar.trim() : Array.from(effectiveName)[0]?.toUpperCase() || "C";
  const activeAccent = ACCENT_PALETTE[accentColor] || ACCENT_PALETTE.amber;
  const activeSurface = SURFACE_PALETTE[surfaceTone] || SURFACE_PALETTE.oled;

  const dotClass = engineOnline
    ? "bg-emerald-400"
    : connection.status === "loading" || connection.status === "idle"
    ? "bg-zinc-500"
    : connection.status === "mode_not_open"
    ? "bg-sky-400"
    : "bg-rose-400";

  const convLabel =
    colorConvention === "green-up"
      ? isZh ? "綠漲" : "Green+"
      : colorConvention === "red-up"
      ? isZh ? "紅漲" : "Red+"
      : colorConvention === "blue-up"
      ? isZh ? "藍漲" : "Blue+"
      : isZh ? "金漲" : "Gold+";

  const scalePct = fontScale.split("-")[1] || "100";

  return (
    <>
      <div className={cn(isFolded ? "px-1.5" : "px-2.5")}>
        <DropdownMenu>
          <DropdownMenuTrigger
            aria-label={isZh ? "開啟個人檔案與設定選單" : "Open profile menu"}
            className={cn(
              "group flex items-center rounded-xl outline-none select-none text-left transition-colors cursor-pointer focus-visible:ring-2 focus-visible:ring-primary/60",
              isFolded
                ? "mx-auto size-11 justify-center hover:bg-white/[0.06]"
                : "h-12 w-full gap-2.5 px-2 hover:bg-white/[0.05]"
            )}
            title={isFolded ? `${effectiveName} · ${statusLine}` : undefined}
          >
            {/* 漸層圓形頭像 + 靜態實心狀態點 */}
            <div className="relative shrink-0">
              <span
                className={cn(
                  "catos-avatar-orb grid place-items-center rounded-full font-semibold leading-none transition-transform duration-150 group-hover:scale-105",
                  isFolded ? "size-9 text-sm" : "size-8 text-xs"
                )}
              >
                {avatarGlyph}
              </span>
              <span
                className={cn(
                  "absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full ring-2 ring-sidebar",
                  dotClass
                )}
                title={statusLine}
              />
            </div>

            {!isFolded && (
              <>
                <div className="min-w-0 flex-1 leading-tight">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className="truncate text-t4 font-semibold text-foreground">
                      {effectiveName}
                    </span>
                    <span className="shrink-0 rounded-full bg-white/[0.07] px-1.5 py-0.5 text-t1 font-medium text-muted-foreground">
                      {traderBadge}
                    </span>
                  </div>
                  <div className="mt-0.5 truncate text-t2 text-muted-foreground">
                    {statusLine}
                  </div>
                </div>
                <ChevronsUpDown className="size-3.5 shrink-0 text-muted-foreground/70 transition-colors group-hover:text-foreground" />
              </>
            )}
          </DropdownMenuTrigger>

          <DropdownMenuContent
            side={isFolded ? "right" : "top"}
            align={isFolded ? "end" : "start"}
            sideOffset={10}
            className="w-[320px] rounded-2xl border border-white/[0.10] bg-popover/98 p-3 shadow-[0_24px_64px_rgba(0,0,0,0.88)] backdrop-blur-2xl"
          >
            {/* 1. 身分標頭區（乾淨無 debug ID） */}
            <div className="flex items-center gap-3 px-1 pb-3">
              <button
                type="button"
                onClick={() => openPreferences("identity")}
                title={isZh ? "編輯交易員個人檔案" : "Edit trader profile"}
                className="catos-avatar-orb grid size-11 shrink-0 place-items-center rounded-full text-base font-bold transition-transform hover:scale-105 active:scale-95 cursor-pointer"
              >
                {avatarGlyph}
              </button>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 min-w-0">
                  <p className="truncate text-sm font-semibold text-foreground">{effectiveName}</p>
                  <span className="shrink-0 rounded-full bg-primary/15 px-2 py-0.5 text-t1 font-semibold text-primary">
                    {traderBadge}
                  </span>
                </div>
                <p className="mt-0.5 truncate text-t2 text-muted-foreground">
                  {subAccountAlias} · {isZh ? "本機量化終端" : "Local Quant Terminal"}
                </p>
              </div>
            </div>

            {/* 2. Sentrix 同款淺層雙格摘要卡（把原本生硬雜訊整理成清晰狀態） */}
            <div className="mb-2.5 grid grid-cols-2 gap-2 rounded-xl border border-white/[0.06] bg-white/[0.04] p-2.5">
              <div className="min-w-0">
                <div className="text-t1 text-muted-foreground">
                  {isZh ? "執行服務" : "Engine"}
                </div>
                <div className="mt-1 flex items-center gap-1.5 text-t3 font-semibold text-foreground">
                  <span className={cn("size-2 shrink-0 rounded-full", dotClass)} />
                  <span className="truncate">
                    {engineOnline
                      ? isZh ? "已連線" : "Online"
                      : isZh ? "未就緒" : connection.status}
                  </span>
                </div>
              </div>
              <div className="min-w-0 border-l border-white/[0.07] pl-2.5">
                <div className="text-t1 text-muted-foreground">
                  {isZh ? "模擬槽位" : "Slot"}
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

            {/* 3. 分組任務入口 */}
            <DropdownMenuGroup className="space-y-0.5">
              <DropdownMenuItem
                onClick={() => openPreferences("identity")}
                className={menuRowCls}
              >
                <User />
                <span>{isZh ? "交易員個人檔案" : "Trader Profile"}</span>
                <span className="ml-auto truncate max-w-[110px] text-t2 text-muted-foreground">
                  {effectiveName}
                </span>
              </DropdownMenuItem>

              <DropdownMenuItem
                onClick={() => openPreferences("theme")}
                className={menuRowCls}
              >
                <Palette />
                <span>{isZh ? "主題與強調輔色" : "Theme & Accent"}</span>
                <span className="ml-auto inline-flex items-center gap-1.5 text-t2 text-muted-foreground">
                  <span
                    className="size-2 rounded-full"
                    style={{ backgroundColor: activeAccent.hex }}
                  />
                  <span>
                    {activeSurface.nameZh.split(" ")[0]} · {activeAccent.nameZh}
                  </span>
                </span>
              </DropdownMenuItem>

              <DropdownMenuItem
                onClick={() => openPreferences("trading")}
                className={menuRowCls}
              >
                <TrendingUp />
                <span>{isZh ? "看盤漲跌色與字級" : "Market Colors & Scale"}</span>
                <span className="ml-auto text-t2 font-medium text-up num">
                  {convLabel} · {scalePct}%
                </span>
              </DropdownMenuItem>

              <DropdownMenuItem
                onClick={() => navigate("/demo-bot")}
                className={menuRowCls}
              >
                <Radio />
                <span>{isZh ? "OKX 模擬盤 Bot" : "OKX Demo Bot"}</span>
                <ChevronRight className="ml-auto size-3.5 text-muted-foreground/70" />
              </DropdownMenuItem>
            </DropdownMenuGroup>

            {/* 4. 介面語言分段切換 */}
            <div className="mt-2.5 flex items-center justify-between rounded-xl bg-white/[0.04] px-2.5 py-2">
              <span className="flex items-center gap-2 text-t2 font-medium text-muted-foreground">
                <Globe className="size-3.5" />
                <span>{isZh ? "介面語言" : "Language"}</span>
              </span>
              <div className="flex items-center rounded-lg bg-black/40 p-0.5">
                <button
                  type="button"
                  onClick={() => setLanguage("zh-TW")}
                  className={cn(
                    "rounded-md px-2.5 py-1 text-t2 font-medium transition-colors cursor-pointer",
                    language === "zh-TW"
                      ? "bg-white/[0.14] text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  繁中
                </button>
                <button
                  type="button"
                  onClick={() => setLanguage("en")}
                  className={cn(
                    "rounded-md px-2.5 py-1 text-t2 font-medium transition-colors cursor-pointer",
                    language === "en"
                      ? "bg-white/[0.14] text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  EN
                </button>
              </div>
            </div>

            {/* 5. 底部可折疊「實例診斷資訊」（預設收合，零視覺干擾） */}
            <div className="mt-2.5 border-t border-white/[0.07] pt-2">
              <button
                type="button"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setDiagOpen((v) => !v);
                }}
                aria-expanded={diagOpen}
                className="flex h-8 w-full items-center justify-between rounded-lg px-2 text-t2 text-muted-foreground transition-colors hover:bg-white/[0.05] hover:text-foreground cursor-pointer"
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
                    <span className="text-muted-foreground">Status</span>
                    <span className={engineOnline ? "text-emerald-400" : "text-muted-foreground"}>
                      {connection.status}
                      {connection.http_status ? ` · ${connection.http_status}` : ""}
                    </span>
                  </div>
                </div>
              )}
            </div>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <PersonalOsModal
        isOpen={isModalOpen}
        onClose={() => setIsModalOpen(false)}
        initialTab={modalTab}
      />
    </>
  );
}
