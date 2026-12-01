import React, { Suspense, lazy, useEffect } from 'react';
import { RouterProvider, useRouter } from '@/lib/router';
import { stateAdapter } from '@/state/stateAdapter';

// 首頁總覽同步直載（進站零二次載入）；其餘子頁路由級懶載入，大幅縮減首屏 JS 下載體積
import { Route as DashboardRoute } from '@/pages/index';

const BotsPage = lazy(() => import('@/pages/bots').then((m) => ({ default: m.Route.component })));
const DemoBotPage = lazy(() => import('@/pages/demo-bot').then((m) => ({ default: m.Route.component })));
const RiskPage = lazy(() => import('@/pages/risk').then((m) => ({ default: m.Route.component })));
const StrategiesPage = lazy(() => import('@/pages/strategies').then((m) => ({ default: m.Route.component })));
const LogsPage = lazy(() => import('@/pages/logs').then((m) => ({ default: m.Route.component })));
const SettingsPage = lazy(() => import('@/pages/settings').then((m) => ({ default: m.Route.component })));
const BacktestPage = lazy(() => import('@/pages/backtest').then((m) => ({ default: m.Route.component })));
const OptimizationPage = lazy(() => import('@/pages/optimization').then((m) => ({ default: m.Route.component })));
const ValidationPage = lazy(() => import('@/pages/validation').then((m) => ({ default: m.Route.component })));
const ReviewPage = lazy(() => import('@/pages/review').then((m) => ({ default: m.Route.component })));

const routeMap: Record<string, React.ComponentType> = {
  '/': DashboardRoute.component,
  '/bots': BotsPage,
  '/demo-bot': DemoBotPage,
  '/risk': RiskPage,
  '/strategies': StrategiesPage,
  '/logs': LogsPage,
  '/settings': SettingsPage,
  '/backtest': BacktestPage,
  '/optimization': OptimizationPage,
  '/validation': ValidationPage,
  '/review': ReviewPage,
};

function RouteFallback() {
  return (
    <div className="min-h-[100dvh] w-full bg-background text-muted-foreground flex items-center justify-center">
      <div className="flex items-center gap-2.5 rounded-full border border-white/[0.08] bg-surface px-4 py-2 text-xs font-sans">
        <span className="size-2 rounded-full bg-primary" />
        <span>載入模組中…</span>
      </div>
    </div>
  );
}

function RouterView() {
  const { path } = useRouter();
  const Component = routeMap[path] || DashboardRoute.component;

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
    </RouterProvider>
  );
}

export default App;
