import React, { Suspense, lazy, useEffect } from 'react';
import { Toaster } from 'sonner';
import { RouterProvider, useRouter } from '@/lib/router';
import { routeChunkLoaders, scheduleIdlePrefetch } from '@/lib/route-prefetch';
import { PersistentShell } from '@/components/catos/shell';
import { PortfolioDashboardProvider } from '@/state/dashboardData';
import { stateAdapter } from '@/state/stateAdapter';

// 首頁總覽同步直載（進站零二次載入）；其餘子頁與 hover prefetch 共用同一組 loader，實現 0ms 瞬切
import { Route as DashboardRoute } from '@/pages/index';

const PerformancePage = lazy(() => routeChunkLoaders.performance().then((m) => ({ default: m.Route.component })));
const RiskPage = lazy(() => routeChunkLoaders.risk().then((m) => ({ default: m.RiskManagement })));
const RiskLiveRoutePage = lazy(() => routeChunkLoaders.risk().then((m) => ({ default: () => <m.RiskManagement initialTab="live" /> })));
const RiskLogsRoutePage = lazy(() => routeChunkLoaders.risk().then((m) => ({ default: () => <m.RiskManagement initialTab="logs" /> })));
const StrategiesPage = lazy(() => routeChunkLoaders.strategies().then((m) => ({ default: m.StrategyCenter })));
const StrategiesDemoRoutePage = lazy(() => routeChunkLoaders.strategies().then((m) => ({ default: () => <m.StrategyCenter initialTab="demo" /> })));
const StrategiesLocalRoutePage = lazy(() => routeChunkLoaders.strategies().then((m) => ({ default: () => <m.StrategyCenter initialTab="local" /> })));
const SettingsPage = lazy(() => routeChunkLoaders.settings().then((m) => ({ default: m.Route.component })));
const BacktestPage = lazy(() => routeChunkLoaders.backtest().then((m) => ({ default: m.Route.component })));
const OptimizationPage = lazy(() => routeChunkLoaders.optimization().then((m) => ({ default: m.Route.component })));
const ValidationPage = lazy(() => routeChunkLoaders.validation().then((m) => ({ default: m.Route.component })));
const ProChartPage = lazy(() => routeChunkLoaders.proChart().then((m) => ({ default: m.Route.component })));
const RadarPage = lazy(() => routeChunkLoaders.radar().then((m) => ({ default: m.Route.component })));
const FlowsPage = lazy(() => routeChunkLoaders.flows().then((m) => ({ default: m.Route.component })));
const NewsPage = lazy(() => routeChunkLoaders.news().then((m) => ({ default: m.Route.component })));
const CopyMirrorPage = lazy(() => routeChunkLoaders.copy().then((m) => ({ default: m.Route.component })));
const BotStudioPage = lazy(() => routeChunkLoaders.botStudio().then((m) => ({ default: m.Route.component })));
const AiLabPage = lazy(() => routeChunkLoaders.aiLab().then((m) => ({ default: m.Route.component })));
const ResearchLabPage = lazy(() => routeChunkLoaders.researchLab().then((m) => ({ default: m.Route.component })));
const AccountPage = lazy(() => routeChunkLoaders.account().then((m) => ({ default: m.Route.component })));
const StrategyDetailPage = lazy(() => routeChunkLoaders.strategyDetail().then((m) => ({ default: m.Route.component })));
const IntelHubPage = lazy(() => routeChunkLoaders.intelHub().then((m) => ({ default: m.IntelHubPage })));
const IntelMacroRoutePage = lazy(() => routeChunkLoaders.intelHub().then((m) => ({ default: () => <m.IntelHubPage initialTab="macro" /> })));
const IntelOptionsRoutePage = lazy(() => routeChunkLoaders.intelHub().then((m) => ({ default: () => <m.IntelHubPage initialTab="options" /> })));
const IntelUsStocksRoutePage = lazy(() => routeChunkLoaders.intelHub().then((m) => ({ default: () => <m.IntelHubPage initialTab="us-stocks" /> })));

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

/** 僅在冷開直達未載入子頁時出現在 <main> 內部的輕量骨架（絕不遮蔽側邊欄與頂欄） */
function ContentFallback() {
  return (
    <div className="space-y-3 py-1" aria-busy="true">
      <div className="h-11 w-full rounded-[6px] border border-white/[0.06] bg-surface/70" />
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <div className="h-[340px] rounded-[6px] border border-white/[0.06] bg-surface/60 xl:col-span-7" />
        <div className="h-[340px] rounded-[6px] border border-white/[0.06] bg-surface/60 xl:col-span-5" />
      </div>
    </div>
  );
}

function RouterView() {
  const { path } = useRouter();
  const Component = routeMap[path] || (path.startsWith('/strategy/') ? StrategyDetailPage : DashboardRoute.component);

  // Initialize CatOS authoritative state once + idle-prefetch hot routes
  useEffect(() => {
    stateAdapter.init().catch(console.error);
    scheduleIdlePrefetch();
  }, []);

  return (
    <Suspense fallback={<ContentFallback />}>
      <Component />
    </Suspense>
  );
}

export function App() {
  return (
    <RouterProvider>
      <PortfolioDashboardProvider>
        <PersistentShell>
          <RouterView />
        </PersistentShell>
      </PortfolioDashboardProvider>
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
