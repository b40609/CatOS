import { lazy, Suspense, useEffect, useState } from "react";
import { SlidersHorizontal } from "lucide-react";
import { useLayoutStore } from "@/state/layoutStore";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

const loadWidgetGalleryDrawer = () =>
  import("./widget-gallery-drawer").then((m) => ({ default: m.WidgetGalleryDrawer }));
const LazyWidgetGalleryDrawer = lazy(loadWidgetGalleryDrawer);

/**
 * 總覽頁頂部版面配置純淨圖示按鈕（與 Sentrix 右上 36px 無框線圖示群完全對齊）
 * - 點擊展開右側版面配置抽屜，支援全域快捷鍵 Alt + M / Alt + W
 */
export function LayoutModeToolbar() {
  const profiles = useLayoutStore((s) => s.profiles);
  const currentProfileId = useLayoutStore((s) => s.currentProfileId);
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
          onPointerEnter={() => { void loadWidgetGalleryDrawer(); }}
          aria-expanded={isHubOpen}
          aria-label={isZh ? "總覽版面配置" : "Overview layout"}
          title={
            isZh
              ? `總覽版面配置 · 目前：${activeProfile?.shortName || activeProfile?.name || "標準"} (Alt+M)`
              : `Layout · ${activeProfile?.shortName || "Default"} (Alt+M)`
          }
          className={cn(
            "grid size-9 place-items-center rounded-full transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/60",
            isHubOpen
              ? "bg-white/[0.12] text-foreground"
              : "text-foreground/85 hover:bg-white/[0.08] hover:text-foreground"
          )}
        >
          <SlidersHorizontal className="size-[18px]" strokeWidth={1.75} />
        </button>
      </div>

      {isHubOpen && (
        <Suspense fallback={null}>
          <LazyWidgetGalleryDrawer
            isOpen={isHubOpen}
            onClose={() => setIsHubOpen(false)}
          />
        </Suspense>
      )}
    </>
  );
}
