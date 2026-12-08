import React, { Suspense, lazy, useEffect } from "react";
import { Toaster } from "sonner";
import { RouterProvider, useRouter } from "@/lib/router";
import { stateAdapter } from "@/state/stateAdapter";
import { applyV2ThemeToDom, useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { V2Shell } from "@/v2/components/V2Shell";
import { V2Dashboard } from "@/v2/components/V2Dashboard";
import { AppShellBypassProvider } from "@/components/catos/shell";

// v2 原生專屬子頁（純黑瑞士私行風格）
const V2PerformancePage = lazy(() =>
  import("@/v2/pages/V2PerformancePage").then((m) => ({ default: m.V2PerformancePage }))
);

// 既有專業子頁：懶載入掛進 .v2-legacy-host，維持全功能可用並支援整併分頁相容導向
const RiskPage = lazy(() => import("@/pages/risk").then((m) => ({ default: m.RiskManagement })));
const RiskLiveRoutePage = lazy(() => import("@/pages/risk").then((m) => ({ default: () => <m.RiskManagement initialTab="live" /> })));
const RiskLogsRoutePage = lazy(() => import("@/pages/risk").then((m) => ({ default: () => <m.RiskManagement initialTab="logs" /> })));
const StrategiesPage = lazy(() => import("@/pages/strategies").then((m) => ({ default: m.StrategyCenter })));
const StrategiesDemoRoutePage = lazy(() => import("@/pages/strategies").then((m) => ({ default: () => <m.StrategyCenter initialTab="demo" /> })));
const StrategiesLocalRoutePage = lazy(() => import("@/pages/strategies").then((m) => ({ default: () => <m.StrategyCenter initialTab="local" /> })));
const SettingsPage = lazy(() => import("@/pages/settings").then((m) => ({ default: m.Route.component })));
const BacktestPage = lazy(() => import("@/pages/backtest").then((m) => ({ default: m.Route.component })));
const OptimizationPage = lazy(() => import("@/pages/optimization").then((m) => ({ default: m.Route.component })));
const ValidationPage = lazy(() => import("@/pages/validation").then((m) => ({ default: m.Route.component })));
const ProChartPage = lazy(() => import("@/pages/pro-chart").then((m) => ({ default: m.Route.component })));
const RadarPage = lazy(() => import("@/pages/radar").then((m) => ({ default: m.Route.component })));
const FlowsPage = lazy(() => import("@/pages/flows").then((m) => ({ default: m.Route.component })));
const NewsPage = lazy(() => import("@/pages/news").then((m) => ({ default: m.Route.component })));
const BotStudioPage = lazy(() => import("@/pages/bot-studio").then((m) => ({ default: m.Route.component })));
const AiLabPage = lazy(() => import("@/pages/ai-lab").then((m) => ({ default: m.Route.component })));
const ResearchLabPage = lazy(() => import("@/pages/research-lab").then((m) => ({ default: m.Route.component })));
const AccountPage = lazy(() => import("@/pages/account").then((m) => ({ default: m.Route.component })));
const StrategyDetailPage = lazy(() => import("@/pages/strategy-detail").then((m) => ({ default: m.Route.component })));
const IntelHubPage = lazy(() => import("@/pages/intel-hub").then((m) => ({ default: m.IntelHubPage })));
const IntelMacroRoutePage = lazy(() => import("@/pages/intel-hub").then((m) => ({ default: () => <m.IntelHubPage initialTab="macro" /> })));
const IntelOptionsRoutePage = lazy(() => import("@/pages/intel-hub").then((m) => ({ default: () => <m.IntelHubPage initialTab="options" /> })));
const IntelUsStocksRoutePage = lazy(() => import("@/pages/intel-hub").then((m) => ({ default: () => <m.IntelHubPage initialTab="us-stocks" /> })));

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

function V2RouterView() {
  const { path } = useRouter();
  const config = useV2ThemeStore((s) => s.config);

  useEffect(() => {
    applyV2ThemeToDom(config);
  }, [config]);

  useEffect(() => {
    stateAdapter.init().catch(console.error);
  }, []);

  const isPerformance = path === "/performance" || path === "/review";
  const LegacyComp =
    path === "/" || isPerformance
      ? null
      : LEGACY_ROUTES[path] ?? (path.startsWith("/strategy/") ? StrategyDetailPage : null);

  return (
    <V2Shell>
      {isPerformance ? (
        <Suspense fallback={<LoadingView />}>
          <V2PerformancePage />
        </Suspense>
      ) : LegacyComp ? (
        <div className="v2-legacy-host">
          <AppShellBypassProvider>
            <Suspense fallback={<LoadingView />}>
              <LegacyComp />
            </Suspense>
          </AppShellBypassProvider>
        </div>
      ) : (
        <V2Dashboard />
      )}
    </V2Shell>
  );
}

export function V2App() {
  return (
    <RouterProvider>
      <V2RouterView />
      <Toaster
        theme="dark"
        position="bottom-right"
        duration={2400}
        mobileOffset={{ bottom: "calc(4.5rem + env(safe-area-inset-bottom, 0px))" }}
      />
    </RouterProvider>
  );
}

export default V2App;
