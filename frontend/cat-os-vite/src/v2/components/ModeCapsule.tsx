import { Lock } from "lucide-react";
import { useV2WorkspaceStore, type V2EnvMode } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { V2Tooltip } from "./V2Tooltip";

const SEGMENTS: Array<{
  id: V2EnvMode;
  labelZh: string;
  labelEn: string;
  tipZh: string;
  locked?: boolean;
  dot?: boolean;
}> = [
  { id: "local", labelZh: "虛擬", labelEn: "Sim", tipZh: "本機合成模擬環境（零外連）" },
  { id: "demo", labelZh: "OKX 模擬", labelEn: "OKX Demo", tipZh: "OKX Demo 四大策略模擬盤", dot: true },
  { id: "live", labelZh: "OKX", labelEn: "OKX Live", tipZh: "實盤程式層硬鎖保護中（未授權）", locked: true },
];

/**
 * 全域三段交易環境切換控制（與全站 .v2-seg 統一 9px 精密凹槽＋中性微亮滑塊，含 V2Tooltip）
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
      className="relative inline-grid grid-cols-3 h-8 items-center rounded-[9px] p-[2px] select-none shrink-0"
      style={{
        background: "rgba(255, 255, 255, 0.03)",
        border: "1px solid rgba(255, 255, 255, 0.065)",
      }}
    >
      <span
        aria-hidden="true"
        className="pointer-events-none absolute top-[2px] bottom-[2px] left-[2px] rounded-[7px] transition-transform duration-200 ease-out"
        style={{
          width: "calc((100% - 4px) / 3)",
          transform: `translateX(${activeIdx * 100}%)`,
          background:
            envMode === "live"
              ? "rgba(240, 90, 103, 0.14)"
              : "rgba(255, 255, 255, 0.095)",
          boxShadow:
            envMode === "live"
              ? "inset 0 1px 0 rgba(240, 90, 103, 0.22)"
              : "inset 0 1px 0 rgba(255, 255, 255, 0.08)",
        }}
      />

      {SEGMENTS.map((seg) => {
        const active = envMode === seg.id;
        return (
          <V2Tooltip key={seg.id} label={seg.tipZh} side="bottom">
            <button
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setEnvMode(seg.id)}
              className="relative z-10 inline-flex h-full items-center justify-center gap-1.5 rounded-[7px] px-2 sm:px-3 text-t2 whitespace-nowrap transition-colors hover:text-foreground cursor-pointer"
              style={{
                color: active
                  ? seg.id === "live"
                    ? "var(--v2-down)"
                    : "var(--v2-fg)"
                  : "var(--v2-muted)",
                fontWeight: active ? 600 : 500,
              }}
            >
              {seg.dot && (
                <span
                  className="size-1.5 rounded-full shrink-0"
                  style={{
                    background: active ? "var(--v2-accent)" : "rgba(36, 201, 139, 0.75)",
                  }}
                />
              )}
              {seg.locked && <Lock className="size-3 shrink-0 opacity-75" />}
              <span>{isZh ? seg.labelZh : seg.labelEn}</span>
            </button>
          </V2Tooltip>
        );
      })}
    </div>
  );
}
