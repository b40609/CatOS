import { useEffect, useState, type ReactNode } from "react";
import { ArrowUpRight, Lock } from "lucide-react";
import { useRouter } from "@/lib/router";
import {
  PortfolioDashboardProvider,
  StaticPortfolioDashboardProvider,
} from "@/state/dashboardData";
import type { InstancesResponse } from "@/adapters/strategy-instances-adapter";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";

let cachedLiveShowcase: InstancesResponse | null = null;

function LiveShowcaseBanner() {
  const { navigate } = useRouter();
  return (
    <div
      data-testid="v2-live-showcase-banner"
      role="status"
      className="mx-3 mt-2 mb-1 flex flex-wrap items-center justify-between gap-2 rounded-lg px-3.5 py-2 text-t1"
      style={{
        background: "rgba(217, 83, 96, 0.08)",
        border: "1px solid rgba(217, 83, 96, 0.28)",
      }}
    >
      <div className="flex items-center gap-2 min-w-0">
        <Lock className="size-3.5 shrink-0" style={{ color: "var(--v2-down)" }} />
        <span className="font-medium text-foreground">OKX 實盤 · 程式層硬鎖</span>
        <span className="text-muted-foreground">
          目前顯示示範假資料供預覽，尚未連線真實實盤帳戶，亦不會對外送出任何實盤委託。
        </span>
      </div>
      <button
        type="button"
        onClick={() => navigate("/live")}
        className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-t1 font-medium cursor-pointer shrink-0"
        style={{ background: "rgba(217, 83, 96, 0.16)", color: "#F2A1A9" }}
      >
        <span>查看前置檢核</span>
        <ArrowUpRight className="size-3" />
      </button>
    </div>
  );
}

/**
 * 全站三軌環境資料提供者（供總覽儀表板與 /performance 績效頁共用）：
 * - 虛擬 (local)：本機模擬真資料 (catStore)
 * - OKX 模擬 (demo)：OKX Demo 四大策略帳本 (PortfolioDashboardProvider)
 * - OKX 實盤 (live)：程式層硬鎖示範假資料（按需動態載入 showcase-instances，正常首屏 0 KB 負擔）
 */
export function V2EnvDataScope({
  children,
  showLiveBanner = true,
}: {
  children: ReactNode;
  showLiveBanner?: boolean;
}) {
  const envMode = useV2WorkspaceStore((s) => s.envMode);
  const [showcaseData, setShowcaseData] = useState<InstancesResponse | null>(() => cachedLiveShowcase);

  useEffect(() => {
    if (envMode !== "live" || cachedLiveShowcase) return;
    let alive = true;
    void import("@/adapters/showcase-instances").then((m) => {
      cachedLiveShowcase = m.buildShowcaseInstances();
      if (alive) setShowcaseData(cachedLiveShowcase);
    });
    return () => {
      alive = false;
    };
  }, [envMode]);

  if (envMode === "live") {
    if (!showcaseData) {
      return (
        <>
          {showLiveBanner && <LiveShowcaseBanner />}
          {children}
        </>
      );
    }
    return (
      <StaticPortfolioDashboardProvider
        data={showcaseData}
        envLabel="OKX 實盤硬鎖 · 示範假資料"
      >
        {showLiveBanner && <LiveShowcaseBanner />}
        {children}
      </StaticPortfolioDashboardProvider>
    );
  }

  if (envMode === "demo") {
    return (
      <PortfolioDashboardProvider pollMs={15000}>
        {children}
      </PortfolioDashboardProvider>
    );
  }

  return <>{children}</>;
}
