import { useEffect } from "react";
import { useRouterState } from "@tanstack/react-router";
import { Lock } from "lucide-react";
import { useRouter } from "@/lib/router";
import { useCatStore } from "@/state/catStore";
import { stateAdapter } from "@/state/stateAdapter";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

/**
 * 頂列三段交易模式控制器（CatOS 三軌執行環境）
 * - 1. 本機模擬：FakeExchange 離線模擬與研究工作台（/ 或研究子頁）
 * - 2. OKX 模擬盤：已授權之 OKX Demo Bot 唯讀監控（/demo-bot）
 * - 3. OKX 實盤：未授權安全鎖定之實盤前置檢核頁（/live，不發送任何實盤委託）
 */
export function ModeSelector({ className }: { className?: string }) {
  const currentMode = useCatStore((s) => s.mode);
  const connection = useCatStore((s) => s.connection);
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const { navigate } = useRouter();
  const { language } = useI18n();
  const isZh = language === "zh-TW";

  // 保持底層 stateAdapter 穩定輪詢 local 控制面，不誤觸 mode_not_open 錯誤條
  useEffect(() => {
    if (currentMode !== "local" || connection.status === "mode_not_open") {
      void stateAdapter.setMode("local").catch(console.error);
    }
  }, [currentMode, connection.status]);

  const activeSegment: "local" | "demo" | "live" =
    pathname === "/demo-bot"
      ? "demo"
      : pathname === "/live"
      ? "live"
      : "local";

  const selectLocal = () => {
    if (currentMode !== "local") {
      void stateAdapter.setMode("local").catch(console.error);
    }
    if (activeSegment !== "local") {
      navigate("/");
    }
  };

  const selectDemo = () => {
    if (currentMode !== "local") {
      void stateAdapter.setMode("local").catch(console.error);
    }
    if (pathname !== "/demo-bot") {
      navigate("/demo-bot");
    }
  };

  const selectLive = () => {
    if (pathname !== "/live") {
      navigate("/live");
    }
  };

  return (
    <div
      role="group"
      aria-label={isZh ? "三種交易模式切換" : "Trading mode switcher"}
      className={cn(
        "inline-flex h-9 items-center rounded-full border border-white/[0.08] bg-white/[0.04] p-0.5 select-none",
        className
      )}
    >
      <button
        type="button"
        onClick={selectLocal}
        aria-pressed={activeSegment === "local"}
        className={cn(
          "h-full rounded-full px-2.5 text-t2 font-medium transition-all cursor-pointer whitespace-nowrap",
          activeSegment === "local"
            ? "bg-white/[0.14] text-foreground font-semibold shadow-2xs"
            : "text-muted-foreground hover:text-foreground"
        )}
      >
        {isZh ? "本機模擬" : "Local Sim"}
      </button>

      <button
        type="button"
        onClick={selectDemo}
        aria-pressed={activeSegment === "demo"}
        className={cn(
          "inline-flex h-full items-center gap-1.5 rounded-full px-2.5 text-t2 font-medium transition-all cursor-pointer whitespace-nowrap",
          activeSegment === "demo"
            ? "bg-primary/20 text-primary font-semibold shadow-2xs"
            : "text-muted-foreground hover:text-foreground"
        )}
      >
        <span
          className={cn(
            "size-1.5 rounded-full shrink-0",
            activeSegment === "demo" ? "bg-primary" : "bg-emerald-400"
          )}
        />
        <span>{isZh ? "OKX 模擬" : "OKX Demo"}</span>
      </button>

      <button
        type="button"
        onClick={selectLive}
        aria-pressed={activeSegment === "live"}
        title={isZh ? "OKX 實盤（目前未授權，僅檢視安全前置檢核）" : "OKX Live (locked, pre-live checks only)"}
        className={cn(
          "inline-flex h-full items-center gap-1 rounded-full px-2.5 text-t2 font-medium transition-all cursor-pointer whitespace-nowrap",
          activeSegment === "live"
            ? "bg-rose-500/20 text-rose-300 font-semibold shadow-2xs"
            : "text-muted-foreground hover:text-foreground"
        )}
      >
        <Lock className="size-3 shrink-0 opacity-80" />
        <span>{isZh ? "OKX 實盤" : "OKX Live"}</span>
      </button>
    </div>
  );
}
