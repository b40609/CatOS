import React, { Suspense, lazy, useEffect } from "react";
import { Toaster } from "sonner";
import { RouterProvider, useRouter } from "@/lib/router";
import {
  routeChunkLoaders,
  scheduleIdlePrefetch,
  setRoutePrefetchMode,
} from "@/lib/route-prefetch";
import { AppShellBypassProvider } from "@/lib/app-shell-bypass";
import { stateAdapter } from "@/state/stateAdapter";
import { applyV2ThemeToDom, useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { attachV2PerfBridge } from "@/v2/lib/v2PerfBridge";
import { V2Shell } from "@/v2/components/V2Shell";
import { V2Dashboard } from "@/v2/components/V2Dashboard";

setRoutePrefetchMode("v2");

// 首幀渲染後透過同源腳本啟用非阻塞 Google 字體（0 阻塞 FCP 且符合嚴格 CSP script-src 'self'）
if (typeof document !== "undefined") {
  const fontLink = document.getElementById("catos-v2-google-fonts") as HTMLLinkElement | null;
  if (fontLink && fontLink.media === "print") {
    requestAnimationFrame(() => {
      fontLink.media = "all";
    });
  }
}

// v2 原生專屬子頁（與 routeChunkLoaders 共用同一份 Promise，Hover/Idle 預載 100% 命中）
const V2PerformancePage = lazy(() =>
  routeChunkLoaders.v2Performance().then((m) => ({ default: m.V2PerformancePage }))
);
const V2IntelEnginePage = lazy(() =>
  routeChunkLoaders.v2IntelEngine().then((m) => ({ default: m.V2IntelEnginePage }))
);

// 既有專業子頁：懶載入掛進 .v2-legacy-host，維持全功能可用並支援整併分頁相容導向
const RiskPage = lazy(() => routeChunkLoaders.risk().then((m) => ({ default: m.RiskManagement })));
const RiskLiveRoutePage = lazy(() =>
  routeChunkLoaders.risk().then((m) => ({ default: () => <m.RiskManagement initialTab="live" /> }))
);
const RiskLogsRoutePage = lazy(() =>
  routeChunkLoaders.risk().then((m) => ({ default: () => <m.RiskManagement initialTab="logs" /> }))
);
const StrategiesPage = lazy(() =>
  routeChunkLoaders.strategies().then((m) => ({ default: m.StrategyCenter }))
);
const StrategiesDemoRoutePage = lazy(() =>
  routeChunkLoaders.strategies().then((m) => ({ default: () => <m.StrategyCenter initialTab="demo" /> }))
);
const StrategiesLocalRoutePage = lazy(() =>
  routeChunkLoaders.strategies().then((m) => ({ default: () => <m.StrategyCenter initialTab="local" /> }))
);
const SettingsPage = lazy(() =>
  routeChunkLoaders.settings().then((m) => ({ default: m.Route.component }))
);
const BacktestPage = lazy(() =>
  routeChunkLoaders.backtest().then((m) => ({ default: m.Route.component }))
);
const OptimizationPage = lazy(() =>
  routeChunkLoaders.optimization().then((m) => ({ default: m.Route.component }))
);
const ValidationPage = lazy(() =>
  routeChunkLoaders.validation().then((m) => ({ default: m.Route.component }))
);
const ProChartPage = lazy(() =>
  routeChunkLoaders.proChart().then((m) => ({ default: m.Route.component }))
);
const RadarPage = lazy(() =>
  routeChunkLoaders.radar().then((m) => ({ default: m.Route.component }))
);
const FlowsPage = lazy(() =>
  routeChunkLoaders.flows().then((m) => ({ default: m.Route.component }))
);
const NewsPage = lazy(() =>
  routeChunkLoaders.news().then((m) => ({ default: m.Route.component }))
);
const CopyPage = lazy(() =>
  routeChunkLoaders.copy().then((m) => ({ default: m.Route.component }))
);
const BotStudioPage = lazy(() =>
  routeChunkLoaders.botStudio().then((m) => ({ default: m.Route.component }))
);
const AiLabPage = lazy(() =>
  routeChunkLoaders.aiLab().then((m) => ({ default: m.Route.component }))
);
const ResearchLabPage = lazy(() =>
  routeChunkLoaders.researchLab().then((m) => ({ default: m.Route.component }))
);
const AccountPage = lazy(() =>
  routeChunkLoaders.account().then((m) => ({ default: m.Route.component }))
);
const StrategyDetailPage = lazy(() =>
  routeChunkLoaders.strategyDetail().then((m) => ({ default: m.Route.component }))
);
const IntelHubPage = lazy(() =>
  routeChunkLoaders.intelHub().then((m) => ({ default: m.IntelHubPage }))
);
const IntelMacroRoutePage = lazy(() =>
  routeChunkLoaders.intelHub().then((m) => ({ default: () => <m.IntelHubPage initialTab="macro" /> }))
);
const IntelOptionsRoutePage = lazy(() =>
  routeChunkLoaders.intelHub().then((m) => ({ default: () => <m.IntelHubPage initialTab="options" /> }))
);
const IntelUsStocksRoutePage = lazy(() =>
  routeChunkLoaders.intelHub().then((m) => ({ default: () => <m.IntelHubPage initialTab="us-stocks" /> }))
);

const LEGACY_ROUTES: Record<string, React.ComponentType> = {
  "/bots": StrategiesLocalRoutePage,
  "/demo-bot": StrategiesDemoRoutePage,
  "/live": RiskLiveRoutePage,
  "/risk": RiskPage,
  "/strategies": StrategiesPage,
  "/logs": RiskLogsRoutePage,
  "/settings": SettingsPage,
  "/backtest": BacktestPage,
  "/optimization": OptimizationPage,
  "/validation": ValidationPage,
  "/pro-chart": ProChartPage,
  "/markets": RadarPage,
  "/radar": RadarPage,
  "/derivatives": IntelOptionsRoutePage,
  "/flows": FlowsPage,
  "/us-stocks": IntelUsStocksRoutePage,
  "/macro": IntelMacroRoutePage,
  "/news": NewsPage,
  "/copy": CopyPage,
  "/bot-studio": BotStudioPage,
  "/ai-lab": AiLabPage,
  "/research-lab": ResearchLabPage,
  "/intel-hub": IntelHubPage,
  "/account": AccountPage,
};

function LoadingView() {
  return (
    <div className="grid h-64 place-items-center text-t2 text-muted-foreground">
      <div className="flex items-center gap-2 v2-num">
        <span className="size-1.5 rounded-full" style={{ background: "var(--v2-accent)" }} />
        <span>載入模組中…</span>
      </div>
    </div>
  );
}

export function resolveV2RouteTarget(path: string):
  | { kind: "performance" }
  | {
      kind: "intel";
      tab: "radar" | "cards" | "options" | "onchain" | "macro" | "us-stocks";
      focusProof: boolean;
    }
  | { kind: "legacy"; component: React.ComponentType }
  | { kind: "dashboard" } {
  if (path === "/performance" || path === "/review") {
    return { kind: "performance" };
  }
  if (path === "/intel-hub" || path === "/intel-v2") {
    return { kind: "intel", tab: "radar", focusProof: false };
  }
  if (path === "/intel-v2/cards") {
    return { kind: "intel", tab: "cards", focusProof: false };
  }
  if (path === "/intel-v2/proof") {
    return { kind: "intel", tab: "cards", focusProof: true };
  }
  if (path === "/intel-v2/options" || path === "/derivatives") {
    return { kind: "intel", tab: "options", focusProof: false };
  }
  if (path === "/intel-v2/onchain") {
    return { kind: "intel", tab: "onchain", focusProof: false };
  }
  if (path === "/macro") {
    return { kind: "intel", tab: "macro", focusProof: false };
  }
  if (path === "/us-stocks") {
    return { kind: "intel", tab: "us-stocks", focusProof: false };
  }
  if (path === "/") {
    return { kind: "dashboard" };
  }
  const legacy = LEGACY_ROUTES[path] ?? (path.startsWith("/strategy/") ? StrategyDetailPage : null);
  if (legacy) {
    return { kind: "legacy", component: legacy };
  }
  return { kind: "dashboard" };
}

function V2RouterView() {
  const { path, isPending } = useRouter();
  const config = useV2ThemeStore((s) => s.config);

  useEffect(() => {
    applyV2ThemeToDom(config);
  }, [config]);

  useEffect(() => {
    stateAdapter.init().catch(console.error);
    scheduleIdlePrefetch();
    return attachV2PerfBridge();
  }, []);

  const target = resolveV2RouteTarget(path);
  const isPerformance = target.kind === "performance";
  const intelRouteConfig = target.kind === "intel" ? target : null;
  const LegacyComp = target.kind === "legacy" ? target.component : null;

  return (
    <V2Shell>
      {isPending && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-x-0 top-0 z-[120] h-[2px] overflow-hidden"
        >
          <div
            className="catos-route-bar h-full w-1/3 rounded-full"
            style={{ background: "var(--v2-accent)" }}
          />
        </div>
      )}
      {/* 單一持久化外層 Suspense：搭配 router.startTransition，切頁時不新建 boundary、不閃「載入模組中…」 */}
      <Suspense fallback={<LoadingView />}>
        {isPerformance ? (
          <V2PerformancePage />
        ) : intelRouteConfig ? (
          <V2IntelEnginePage initialTab={intelRouteConfig.tab} focusProof={intelRouteConfig.focusProof} />
        ) : LegacyComp ? (
          <div className="v2-legacy-host">
            <AppShellBypassProvider>
              <LegacyComp />
            </AppShellBypassProvider>
          </div>
        ) : (
          <V2Dashboard />
        )}
      </Suspense>
    </V2Shell>
  );
}

export const V2_TOASTER_PROPS = {
  theme: "dark" as const,
  position: "bottom-right" as const,
  richColors: true,
  closeButton: true,
  duration: 6000,
  mobileOffset: { bottom: "calc(4.5rem + env(safe-area-inset-bottom, 0px))" },
};

export function V2App() {
  return (
    <RouterProvider>
      <V2RouterView />
      <Toaster {...V2_TOASTER_PROPS} />
    </RouterProvider>
  );
}

export default V2App;
