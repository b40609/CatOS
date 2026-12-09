import { FlaskConical, Globe, Lock, Settings2 } from "lucide-react";
import { useRouter } from "@/lib/router";
import { useV2WorkspaceStore, type V2EnvMode } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import {
  getRouteEnvScope,
  getSharedScopeBadge,
  supportsEnvSwitcher,
  type RouteEnvScope,
} from "@/v2/lib/env-scope";
import { V2Tooltip } from "./V2Tooltip";

const SEGMENTS: Array<{
  id: V2EnvMode;
  labelZh: string;
  labelEn: string;
  locked?: boolean;
  dot?: boolean;
}> = [
  { id: "local", labelZh: "虛擬", labelEn: "Sim" },
  { id: "demo", labelZh: "OKX 模擬", labelEn: "OKX Demo", dot: true },
  { id: "live", labelZh: "OKX", labelEn: "OKX Live", locked: true },
];

function getSegmentTip(id: V2EnvMode, scope: RouteEnvScope, isZh: boolean): string {
  if (!isZh) {
    if (id === "local") return "Local synthetic simulation environment";
    if (id === "demo") return "OKX Demo portfolio environment";
    return "OKX Live hard-locked (read-only gate)";
  }
  if (scope === "strategies") {
    if (id === "local") return "切換至本機模擬盤分頁（合成撮合、零外連）";
    if (id === "demo") return "切換至 OKX 模擬盤策略視角（四大策略獨立啟停與單幣 Bot）";
    return "OKX 實盤程式層硬鎖保護中（尚未開放實盤策略部署）";
  }
  if (scope === "risk") {
    if (id === "local") return "置頂檢視本機合成模擬 R1 風控期間與曝險";
    if (id === "demo") return "置頂檢視 OKX 模擬盤四大策略組合風控與預檢";
    return "切換至 OKX 實盤前置檢核分頁（程式層硬鎖保護中）";
  }
  if (id === "local") return "本機合成模擬環境（零外連）";
  if (id === "demo") return "OKX Demo 四大策略模擬盤";
  return "實盤程式層硬鎖保護中（未授權）";
}

/**
 * 全域交易環境控制：
 * - 在總覽 / 績效 / 策略 / 風控頁：呈現三段精密凹槽切換器（虛擬 / OKX 模擬 / OKX），即時聯動頁面內容
 * - 在純研究 / 公開看盤 / 系統頁：隱藏誤導性切換器，改顯示唯讀作用域徽章（點擊可返回帳戶總覽）
 */
export function ModeCapsule() {
  const { path, navigate } = useRouter();
  const envMode = useV2WorkspaceStore((s) => s.envMode);
  const setEnvMode = useV2WorkspaceStore((s) => s.setEnvMode);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const scope = getRouteEnvScope(path);

  if (!supportsEnvSwitcher(scope)) {
    const badge = getSharedScopeBadge(scope as "research" | "market" | "system", isZh);
    const Icon = scope === "research" ? FlaskConical : scope === "market" ? Globe : Settings2;
    return (
      <V2Tooltip label={badge.label} desc={badge.tip} side="bottom">
        <button
          type="button"
          data-testid="v2-shared-scope-badge"
          data-env-scope={scope}
          onClick={() => navigate("/")}
          className="inline-flex h-8 items-center gap-1.5 rounded-[9px] px-2.5 text-t2 text-muted-foreground transition-colors hover:text-foreground hover:bg-white/[0.055] cursor-pointer shrink-0 select-none"
          style={{
            background: "rgba(255, 255, 255, 0.03)",
            border: "1px solid rgba(255, 255, 255, 0.065)",
          }}
        >
          <Icon className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
          <span className="whitespace-nowrap font-medium text-foreground/85">{badge.label}</span>
        </button>
      </V2Tooltip>
    );
  }

  const activeIdx = Math.max(0, SEGMENTS.findIndex((s) => s.id === envMode));

  return (
    <div
      role="tablist"
      data-testid="v2-env-switcher"
      data-env-scope={scope}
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
          <V2Tooltip key={seg.id} label={getSegmentTip(seg.id, scope, isZh)} side="bottom">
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
