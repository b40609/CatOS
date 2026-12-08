import { Lock } from "lucide-react";
import { useV2WorkspaceStore, type V2EnvMode } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";

const SEGMENTS: Array<{ id: V2EnvMode; labelZh: string; labelEn: string; locked?: boolean; dot?: boolean }> = [
  { id: "local", labelZh: "虛擬", labelEn: "Sim" },
  { id: "demo", labelZh: "OKX 模擬", labelEn: "OKX Demo", dot: true },
  { id: "live", labelZh: "OKX", labelEn: "OKX Live", locked: true },
];

/**
 * 需求 8：(虛擬、OKX模擬、OKX) 全域三段切換膠囊
 * 留在總覽原地切換資料上下文，實盤維持程式層硬鎖小鎖頭
 */
export function ModeCapsule() {
  const envMode = useV2WorkspaceStore((s) => s.envMode);
  const setEnvMode = useV2WorkspaceStore((s) => s.setEnvMode);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const activeIdx = Math.max(0, SEGMENTS.findIndex((s) => s.id === envMode));

  return (
    <div
      role="tablist"
      aria-label={isZh ? "交易環境切換" : "Trading Environment"}
      className="relative inline-grid grid-cols-3 h-8 items-center rounded-full p-0.5 select-none shrink-0"
      style={{
        background: "var(--v2-surface)",
        border: "1px solid var(--v2-border-strong)",
      }}
    >
      {/* 平滑滑動膠囊背板 */}
      <span
        aria-hidden="true"
        className="pointer-events-none absolute top-0.5 bottom-0.5 left-0.5 rounded-full transition-transform duration-200 ease-out"
        style={{
          width: "calc((100% - 4px) / 3)",
          transform: `translateX(${activeIdx * 100}%)`,
          background:
            envMode === "demo"
              ? "var(--v2-accent-soft)"
              : envMode === "live"
              ? "rgba(217, 83, 96, 0.14)"
              : "rgba(244, 236, 220, 0.11)",
          border:
            envMode === "demo"
              ? "1px solid var(--v2-accent-ring)"
              : envMode === "live"
              ? "1px solid rgba(217, 83, 96, 0.36)"
              : "1px solid rgba(244, 236, 220, 0.18)",
        }}
      />

      {SEGMENTS.map((seg) => {
        const active = envMode === seg.id;
        return (
          <button
            key={seg.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => setEnvMode(seg.id)}
            className="relative z-10 inline-flex h-full items-center justify-center gap-1 rounded-full px-3 text-t2 font-medium whitespace-nowrap transition-colors cursor-pointer"
            style={{
              color: active
                ? seg.id === "demo"
                  ? "var(--v2-accent)"
                  : seg.id === "live"
                  ? "var(--v2-down)"
                  : "var(--v2-fg)"
                : "var(--v2-muted)",
              fontWeight: active ? 600 : 500,
            }}
          >
            {seg.dot && (
              <span
                className="size-1.5 rounded-full shrink-0"
                style={{ background: active ? "var(--v2-accent)" : "var(--v2-up)" }}
              />
            )}
            {seg.locked && <Lock className="size-3 shrink-0 opacity-80" />}
            <span>{isZh ? seg.labelZh : seg.labelEn}</span>
          </button>
        );
      })}
    </div>
  );
}
