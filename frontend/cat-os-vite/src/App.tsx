import React, { Suspense, lazy, useEffect } from 'react';
import { Toaster } from 'sonner';
import { RouterProvider, useRouter } from '@/lib/router';
import { stateAdapter } from '@/state/stateAdapter';

// 首頁總覽同步直載（進站零二次載入）；其餘子頁路由級懶載入，大幅縮減首屏 JS 下載體積
import { Route as DashboardRoute } from '@/pages/index';

const PerformancePage = lazy(() => import('@/pages/performance').then((m) => ({ default: m.Route.component })));
const RiskPage = lazy(() => import('@/pages/risk').then((m) => ({ default: m.RiskManagement })));
const RiskLiveRoutePage = lazy(() => import('@/pages/risk').then((m) => ({ default: () => <m.RiskManagement initialTab="live" /> })));
const RiskLogsRoutePage = lazy(() => import('@/pages/risk').then((m) => ({ default: () => <m.RiskManagement initialTab="logs" /> })));
const StrategiesPage = lazy(() => import('@/pages/strategies').then((m) => ({ default: m.StrategyCenter })));
const StrategiesDemoRoutePage = lazy(() => import('@/pages/strategies').then((m) => ({ default: () => <m.StrategyCenter initialTab="demo" /> })));
const StrategiesLocalRoutePage = lazy(() => import('@/pages/strategies').then((m) => ({ default: () => <m.StrategyCenter initialTab="local" /> })));
const SettingsPage = lazy(() => import('@/pages/settings').then((m) => ({ default: m.Route.component })));
const BacktestPage = lazy(() => import('@/pages/backtest').then((m) => ({ default: m.Route.component })));
const OptimizationPage = lazy(() => import('@/pages/optimization').then((m) => ({ default: m.Route.component })));
const ValidationPage = lazy(() => import('@/pages/validation').then((m) => ({ default: m.Route.component })));
const ProChartPage = lazy(() => import('@/pages/pro-chart').then((m) => ({ default: m.Route.component })));
const RadarPage = lazy(() => import('@/pages/radar').then((m) => ({ default: m.Route.component })));
const FlowsPage = lazy(() => import('@/pages/flows').then((m) => ({ default: m.Route.component })));
const NewsPage = lazy(() => import('@/pages/news').then((m) => ({ default: m.Route.component })));
const CopyMirrorPage = lazy(() => import('@/pages/copy').then((m) => ({ default: m.Route.component })));
const BotStudioPage = lazy(() => import('@/pages/bot-studio').then((m) => ({ default: m.Route.component })));
const AiLabPage = lazy(() => import('@/pages/ai-lab').then((m) => ({ default: m.Route.component })));
const ResearchLabPage = lazy(() => import('@/pages/research-lab').then((m) => ({ default: m.Route.component })));
const AccountPage = lazy(() => import('@/pages/account').then((m) => ({ default: m.Route.component })));
const StrategyDetailPage = lazy(() => import('@/pages/strategy-detail').then((m) => ({ default: m.Route.component })));
const IntelHubPage = lazy(() => import('@/pages/intel-hub').then((m) => ({ default: m.IntelHubPage })));
const IntelMacroRoutePage = lazy(() => import('@/pages/intel-hub').then((m) => ({ default: () => <m.IntelHubPage initialTab="macro" /> })));
const IntelOptionsRoutePage = lazy(() => import('@/pages/intel-hub').then((m) => ({ default: () => <m.IntelHubPage initialTab="options" /> })));
const IntelUsStocksRoutePage = lazy(() => import('@/pages/intel-hub').then((m) => ({ default: () => <m.IntelHubPage initialTab="us-stocks" /> })));

const routeMap: Record<string, React.ComponentType> = {
  '/': DashboardRoute.component,
  '/performance': PerformancePage,
  '/bots': StrategiesLocalRoutePage,
  '/demo-bot': StrategiesDemoRoutePage,
  '/live': RiskLiveRoutePage,
  '/risk': RiskPage,
  '/strategies': StrategiesPage,
  '/logs': RiskLogsRoutePage,
  '/settings': SettingsPage,
  '/backtest': BacktestPage,
  '/optimization': OptimizationPage,
  '/validation': ValidationPage,
  '/review': PerformancePage,
  '/pro-chart': ProChartPage,
  '/markets': RadarPage,
  '/radar': RadarPage,
  '/derivatives': IntelOptionsRoutePage,
  '/flows': FlowsPage,
  '/us-stocks': IntelUsStocksRoutePage,
  '/macro': IntelMacroRoutePage,
  '/news': NewsPage,
  '/copy': CopyMirrorPage,
  '/bot-studio': BotStudioPage,
  '/ai-lab': AiLabPage,
  '/research-lab': ResearchLabPage,
  '/intel-hub': IntelHubPage,
  '/account': AccountPage,
};

function RouteFallback() {
  return (
    <div className="min-h-[100dvh] w-full bg-background text-muted-foreground flex items-center justify-center">
      <div className="flex items-center gap-2.5 rounded-md border border-border bg-surface px-4 py-2 text-xs font-mono">
        <span className="size-2 rounded-xs bg-primary" />
        <span>載入中…</span>
      </div>
    </div>
  );
}

function RouterView() {
  const { path } = useRouter();
  const Component = routeMap[path] || (path.startsWith('/strategy/') ? StrategyDetailPage : DashboardRoute.component);

  // Initialize CatOS authoritative state once
  useEffect(() => {
    stateAdapter.init().catch(console.error);
  }, []);

  return (
    <Suspense fallback={<RouteFallback />}>
      <Component />
    </Suspense>
  );
}

export function App() {
  return (
    <RouterProvider>
      <RouterView />
      {/* 全站操作回饋：所有 toast.success／toast.error 都靠這個容器顯示 */}
      <Toaster
        theme="dark"
        position="bottom-right"
        richColors
        closeButton
        duration={6000}
        mobileOffset={{ bottom: "calc(5rem + env(safe-area-inset-bottom, 0px))" }}
      />
    </RouterProvider>
  );
}

export default App;
