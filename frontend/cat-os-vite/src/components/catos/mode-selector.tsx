import { useEffect } from "react";
import { useRouterState } from "@tanstack/react-router";
import { useRouter } from "@/lib/router";
import { useCatStore } from "@/state/catStore";
import { stateAdapter } from "@/state/stateAdapter";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

/**
 * 頂列唯一環境分段切換器（1:1 對標 Sentrix 頂部 36px 雙段膠囊控制器）
 * - 徹底消滅重複的模擬盤切換入口與會造成「模式未開放」的假 Live 選單
 * - 左段「本機模擬」：維持 local 引擎並檢視本機研究／模擬工作台
 * - 右段「OKX 模擬盤」：直接進入真實運行中的 /demo-bot 監控頁
 */
export function ModeSelector({ className }: { className?: string }) {
  const currentMode = useCatStore((s) => s.mode);
  const connection = useCatStore((s) => s.connection);
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const { navigate } = useRouter();
  const { language } = useI18n();
  const isZh = language === "zh-TW";

  // 自動從舊版下拉殘留的 demo/live（mode_not_open）恢復為可用的本機模擬連線
  useEffect(() => {
    if (currentMode !== "local" || connection.status === "mode_not_open") {
      void stateAdapter.setMode("local").catch(console.error);
    }
  }, [currentMode, connection.status]);

  const isDemoActive = pathname === "/demo-bot";

  const selectLocal = () => {
    if (currentMode !== "local") {
      void stateAdapter.setMode("local").catch(console.error);
    }
    if (isDemoActive) {
      navigate("/");
    }
  };

  const selectDemo = () => {
    if (currentMode !== "local") {
      void stateAdapter.setMode("local").catch(console.error);
    }
    if (!isDemoActive) {
      navigate("/demo-bot");
    }
  };

  return (
    <div
      role="group"
      aria-label={isZh ? "工作模式切換" : "Workspace mode"}
      className={cn(
        "inline-flex h-9 items-center rounded-full border border-white/[0.08] bg-white/[0.04] p-0.5 select-none",
        className
      )}
    >
      <button
        type="button"
        onClick={selectLocal}
        aria-pressed={!isDemoActive}
        className={cn(
          "h-full rounded-full px-3 text-t2 font-medium transition-all cursor-pointer whitespace-nowrap",
          !isDemoActive
            ? "bg-white/[0.14] text-foreground font-semibold shadow-2xs"
            : "text-muted-foreground hover:text-foreground"
        )}
      >
        {isZh ? "本機模擬" : "Local"}
      </button>

      <button
        type="button"
        onClick={selectDemo}
        aria-pressed={isDemoActive}
        className={cn(
          "inline-flex h-full items-center gap-1.5 rounded-full px-3 text-t2 font-medium transition-all cursor-pointer whitespace-nowrap",
          isDemoActive
            ? "bg-primary/20 text-primary font-semibold shadow-2xs"
            : "text-muted-foreground hover:text-foreground"
        )}
      >
        <span
          className={cn(
            "size-1.5 rounded-full shrink-0",
            isDemoActive ? "bg-primary" : "bg-emerald-400"
          )}
        />
        <span>{isZh ? "OKX 模擬盤" : "OKX Demo"}</span>
      </button>
    </div>
  );
}
