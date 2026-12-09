/**
 * 總覽頁資料來源（2026-12-04）：8888 卡片一律讀四大策略的 OKX 模擬盤帳本。
 *
 * - 即時模式：`/api/portfolio/instances` 真帳本，環境標「OKX 模擬盤 · 四大策略」。
 * - 預覽模式（?preview=pick）：同一條渲染路徑，資料換成 showcase-instances 假資料，環境標「預覽資料」。
 * - 沒有包 Provider 的地方（舊 local-sim 頁）回 null，卡片沿用原本的 catStore 路徑。
 */
import { createContext, useContext, useMemo, type ReactNode } from 'react';
import type { InstancesResponse } from '@/adapters/strategy-instances-adapter';
import { useInstances } from '@/state/instancesStore';
import { PORTFOLIO_ENV_LABEL } from '@/lib/portfolio-dashboard';

export interface PortfolioDashboard {
  data: InstancesResponse | null;
  error: string | null;
  loading: boolean;
  fetchedAt?: number | null;
  hydratedFromCache?: boolean;
  pollMs?: number;
  reload: () => void;
  showcase: boolean;
  envLabel: string;
}

const PortfolioDashboardContext = createContext<PortfolioDashboard | null>(null);

export function PortfolioDashboardProvider({ children, pollMs = 15000 }: { children: ReactNode; pollMs?: number }) {
  // 若已被全站外層 PortfolioDashboardProvider 包裹，直接透傳避免雙重訂閱與 Context 重建
  const existing = useContext(PortfolioDashboardContext);
  if (existing) return <>{children}</>;
  return <PortfolioDashboardProviderInner pollMs={pollMs}>{children}</PortfolioDashboardProviderInner>;
}

function PortfolioDashboardProviderInner({ children, pollMs = 15000 }: { children: ReactNode; pollMs?: number }) {
  const { data, error, loading, fetchedAt, hydratedFromCache, reload, showcase } = useInstances(pollMs);
  const value = useMemo<PortfolioDashboard>(
    () => ({
      data,
      error,
      loading,
      fetchedAt,
      hydratedFromCache,
      pollMs,
      reload: () => void reload(),
      showcase,
      envLabel: showcase ? '預覽資料（非真實帳本）' : PORTFOLIO_ENV_LABEL,
    }),
    [data, error, loading, fetchedAt, hydratedFromCache, pollMs, reload, showcase],
  );
  return <PortfolioDashboardContext.Provider value={value}>{children}</PortfolioDashboardContext.Provider>;
}

/** 總覽卡片呼叫；回 null 代表不在總覽（沿用 catStore） */
export function usePortfolioDashboard(): PortfolioDashboard | null {
  return useContext(PortfolioDashboardContext);
}

/** 供鎖定預覽態（如 OKX 實盤硬鎖示範）注入唯讀假資料，不打真 API */
export function StaticPortfolioDashboardProvider({
  data,
  envLabel = '預覽示範資料（非真實實盤）',
  showcase = true,
  children,
}: {
  data: InstancesResponse;
  envLabel?: string;
  showcase?: boolean;
  children: ReactNode;
}) {
  const value = useMemo<PortfolioDashboard>(
    () => ({
      data,
      error: null,
      loading: false,
      fetchedAt: null,
      hydratedFromCache: false,
      pollMs: 15000,
      reload: () => {},
      showcase,
      envLabel,
    }),
    [data, envLabel, showcase],
  );
  return <PortfolioDashboardContext.Provider value={value}>{children}</PortfolioDashboardContext.Provider>;
}
