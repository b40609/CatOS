import { useState, useRef, useEffect } from "react";
import { Link } from "@tanstack/react-router";
import { useCatStore } from "@/state/catStore";
import { stateAdapter } from "@/state/stateAdapter";
import type { BotMode } from "@/contracts";
import { cn } from "@/lib/utils";
import { shortId } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Cpu,
  Radio,
  ShieldAlert,
  type LucideIcon,
} from "lucide-react";

interface ModeOption {
  key: BotMode;
  labelZh: string;
  labelEn: string;
  tag: string;
  icon: LucideIcon;
  descZh: string;
  descEn: string;
  dotColor: string;
  available: boolean;
}

const MODES: ModeOption[] = [
  {
    key: "local",
    labelZh: "本機模擬",
    labelEn: "Local Sim",
    tag: "LOCAL",
    icon: Cpu,
    descZh: "本機合成撮合與風控驗證（無交易所連線）",
    descEn: "Local synthetic exchange & risk verification",
    dotColor: "#24c078",
    available: true,
  },
  {
    key: "demo",
    labelZh: "OKX 模擬盤",
    labelEn: "OKX Demo",
    tag: "DEMO",
    icon: Radio,
    descZh: "獨立 Bot 運行於 OKX Demo，見「模擬盤 Bot」頁",
    descEn: "Dedicated OKX Demo Bot view in sidebar",
    dotColor: "#4b91f1",
    available: true,
  },
  {
    key: "live",
    labelZh: "Live 實盤",
    labelEn: "Live",
    tag: "LOCKED",
    icon: ShieldAlert,
    descZh: "v1 尚未授權實盤連線與真實資金下單",
    descEn: "Live trading is locked in v1",
    dotColor: "#ef4a5c",
    available: false,
  },
];

const SLOT_LABEL: Record<string, string> = {
  idle: "閒置",
  starting: "啟動中",
  running: "運行中",
  stopping: "停止中",
  recovery_required: "待恢復",
  unavailable: "不可用",
};

/**
 * 頂列右側執行環境膠囊與服務狀態面板（取代原 28px 燒瓶小方框）
 * - 圓角膠囊直接說明目前環境與連線狀態（靜態實心狀態點，無呼吸動畫）
 * - 展開為 316px 高對比深黑浮層：環境切換、本機槽位摘要與模擬盤 Bot 直達入口
 */
export function ModeSelector({ className }: { className?: string }) {
  const currentMode = useCatStore((s) => s.mode);
  const service = useCatStore((s) => s.service);
  const connection = useCatStore((s) => s.connection);
  const { language } = useI18n();
  const isZh = language === "zh-TW";

  const [isOpen, setIsOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  const activeModeConfig = MODES.find((m) => m.key === currentMode) || MODES[0];

  const handleSelect = (mode: BotMode) => {
    void stateAdapter.setMode(mode).catch(console.error);
    setIsOpen(false);
  };

  useEffect(() => {
    if (!isOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setIsOpen(false);
    };
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen]);

  const statusDot =
    connection.status === "ok"
      ? "bg-emerald-400"
      : connection.status === "mode_not_open"
      ? "bg-sky-400"
      : connection.status === "loading" || connection.status === "idle"
      ? "bg-zinc-500"
      : "bg-rose-400";

  const statusShort =
    connection.status === "ok"
      ? isZh
        ? "已連線"
        : "Online"
      : connection.status === "loading"
      ? isZh
        ? "連線中"
        : "Connecting"
      : connection.status === "mode_not_open"
      ? isZh
        ? "未開放"
        : "Locked"
      : isZh
      ? "異常"
      : "Offline";

  const hasIssue =
    connection.status === "error" ||
    connection.status === "unavailable" ||
    Boolean(service?.restart_required);

  return (
    <div ref={dropdownRef} className={cn("relative inline-flex items-center select-none", className)}>
      <button
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        aria-expanded={isOpen}
        aria-label={isZh ? `執行環境：${activeModeConfig.labelZh}` : `Environment: ${activeModeConfig.labelEn}`}
        className={cn(
          "inline-flex h-9 items-center gap-2 rounded-full border px-3 text-t3 font-medium transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/60",
          isOpen
            ? "border-primary/60 bg-white/[0.09] text-foreground"
            : hasIssue
            ? "border-rose-500/40 bg-rose-500/[0.08] text-rose-200 hover:bg-rose-500/[0.14]"
            : "border-white/[0.09] bg-white/[0.05] text-foreground hover:border-white/[0.18] hover:bg-white/[0.08]"
        )}
      >
        <span className={cn("size-2 shrink-0 rounded-full", statusDot)} />
        <span className="whitespace-nowrap">
          {isZh ? activeModeConfig.labelZh : activeModeConfig.labelEn}
        </span>
        <span className="hidden xl:inline text-t2 text-muted-foreground whitespace-nowrap">
          · {statusShort}
        </span>
        <ChevronDown
          className={cn(
            "size-3.5 text-muted-foreground transition-transform duration-150",
            isOpen && "rotate-180 text-foreground"
          )}
        />
      </button>

      {isOpen && (
        <div
          role="dialog"
          aria-label={isZh ? "執行環境切換" : "Execution environment"}
          onClick={(e) => e.stopPropagation()}
          className="absolute right-0 top-11 z-50 w-[316px] max-w-[calc(100vw-24px)] rounded-2xl border border-white/[0.10] bg-popover/98 p-3 shadow-[0_24px_64px_rgba(0,0,0,0.88)] backdrop-blur-2xl animate-in fade-in zoom-in-95 duration-150 space-y-3"
        >
          {/* 標題與即時服務摘要 */}
          <div className="flex items-center justify-between gap-2 px-1">
            <div>
              <div className="text-t4 font-semibold text-foreground">
                {isZh ? "執行環境" : "Execution Environment"}
              </div>
              <p className="text-t2 text-muted-foreground mt-0.5">
                {isZh ? "管理本機模擬服務與交易所邊界" : "Local engine & exchange boundary"}
              </p>
            </div>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-white/[0.06] px-2.5 py-1 text-t1 font-medium text-foreground/90">
              <span className={cn("size-1.5 rounded-full", statusDot)} />
              <span>{service ? SLOT_LABEL[service.slot] ?? service.slot : statusShort}</span>
            </span>
          </div>

          {/* 環境選項清單 */}
          <div className="space-y-1.5">
            {MODES.map((m) => {
              const isSelected = currentMode === m.key;
              const Icon = m.icon;
              return (
                <button
                  key={m.key}
                  type="button"
                  onClick={() => handleSelect(m.key)}
                  className={cn(
                    "w-full flex items-start gap-3 rounded-xl border p-2.5 text-left transition-all cursor-pointer",
                    isSelected
                      ? "border-primary/60 bg-primary/[0.09]"
                      : "border-white/[0.06] bg-white/[0.02] hover:border-white/[0.14] hover:bg-white/[0.05]"
                  )}
                >
                  <span
                    className={cn(
                      "mt-0.5 grid size-8 shrink-0 place-items-center rounded-lg border",
                      isSelected
                        ? "border-primary/40 bg-primary/15 text-primary"
                        : "border-white/[0.08] bg-white/[0.04] text-muted-foreground"
                    )}
                  >
                    <Icon className="size-4" strokeWidth={1.75} />
                  </span>

                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-t3 font-semibold text-foreground">
                        {isZh ? m.labelZh : m.labelEn}
                      </span>
                      {isSelected ? (
                        <Check className="size-3.5 text-primary shrink-0" strokeWidth={2.5} />
                      ) : !m.available ? (
                        <span className="rounded-full bg-white/[0.06] px-1.5 py-0.5 text-t1 text-muted-foreground">
                          {isZh ? "未開放" : "Locked"}
                        </span>
                      ) : null}
                    </div>
                    <p className="mt-0.5 text-t2 leading-snug text-muted-foreground">
                      {isZh ? m.descZh : m.descEn}
                    </p>
                  </div>
                </button>
              );
            })}
          </div>

          {/* 底部快速檢視：模擬盤入口與實例資訊 */}
          <div className="border-t border-white/[0.07] pt-2.5 space-y-2">
            <Link
              to="/demo-bot"
              onClick={() => setIsOpen(false)}
              className="flex h-9 items-center justify-between rounded-xl bg-white/[0.04] px-3 text-t2 font-medium text-foreground/90 transition-colors hover:bg-white/[0.08]"
            >
              <span className="flex items-center gap-2">
                <Radio className="size-3.5 text-primary" />
                <span>{isZh ? "查看 OKX 模擬盤 Bot 運行狀態" : "Inspect OKX Demo Bot"}</span>
              </span>
              <ChevronRight className="size-3.5 text-muted-foreground" />
            </Link>
            {service && (
              <div className="flex items-center justify-between px-1 text-t1 text-muted-foreground num">
                <span>127.0.0.1:8770</span>
                <span>instance {shortId(service.instance_id, 8)}</span>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
