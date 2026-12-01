import { useState, useEffect } from "react";
import { SlidersHorizontal } from "lucide-react";
import { useLayoutStore } from "@/state/layoutStore";
import { WidgetGalleryDrawer } from "./widget-gallery-drawer";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

/**
 * 總覽頁頂部版面控制入口（與頂列 36px 嚴格等高、對標 Sentrix 無框線質感）
 * - 點擊展開右側版面配置抽屜，支援全域快捷鍵 Alt + M / Alt + W
 */
export function LayoutModeToolbar() {
  const { profiles, currentProfileId } = useLayoutStore();
  const [isHubOpen, setIsHubOpen] = useState(false);
  const { language } = useI18n();
  const isZh = language === "zh-TW";

  const activeProfile = profiles.find((p) => p.id === currentProfileId) || profiles[0];

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && (e.key.toLowerCase() === "m" || e.key.toLowerCase() === "w")) {
        e.preventDefault();
        setIsHubOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  return (
    <>
      <div className="flex items-center shrink-0 select-none">
        <button
          type="button"
          onClick={() => setIsHubOpen((prev) => !prev)}
          aria-expanded={isHubOpen}
          aria-label={isZh ? "總覽版面配置" : "Overview layout"}
          title={
            isZh
              ? `總覽版面配置 · 目前：${activeProfile?.shortName || activeProfile?.name || "標準"} (Alt+M)`
              : `Layout · ${activeProfile?.shortName || "Default"} (Alt+M)`
          }
          className={cn(
            "inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-t3 font-medium transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/60",
            isHubOpen
              ? "bg-white/[0.12] text-foreground"
              : "text-muted-foreground hover:bg-white/[0.08] hover:text-foreground"
          )}
        >
          <SlidersHorizontal className="size-4" strokeWidth={1.75} />
          <span className="hidden sm:inline whitespace-nowrap">
            {isZh ? "版面" : "Layout"}
          </span>
        </button>
      </div>

      <WidgetGalleryDrawer
        isOpen={isHubOpen}
        onClose={() => setIsHubOpen(false)}
      />
    </>
  );
}
