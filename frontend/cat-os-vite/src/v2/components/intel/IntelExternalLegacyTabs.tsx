import { useEffect, useState } from "react";
import {
  HyperliquidArbPanel,
  MacroLiquidityPanel,
  UsStocksRotationPanel,
} from "@/components/catos/live-intel-panels";
import {
  fetchLiveHyperliquid,
  fetchLiveMacro,
  fetchLiveUsStocks,
  getCachedLiveHyperliquid,
  getCachedLiveMacro,
  getCachedLiveUsStocks,
  type LiveHyperliquidResponse,
  type LiveMacroResponse,
  type LiveUsStocksResponse,
} from "@/adapters/pro-analytics-adapter";

export function IntelExternalMacroTab() {
  const [macro, setMacro] = useState<LiveMacroResponse | null>(() => getCachedLiveMacro() ?? null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = (refresh = false) => {
    setLoading(true);
    setError(null);
    fetchLiveMacro(refresh)
      .then((res) => setMacro(res))
      .catch((e: Error) => setError(e.message || "無法連線 FRED / CFTC"))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (!macro && !loading) load(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return <MacroLiquidityPanel data={macro} loading={loading} error={error} onRefresh={() => load(true)} />;
}

export function IntelExternalUsStocksTab() {
  const [us, setUs] = useState<LiveUsStocksResponse | null>(() => getCachedLiveUsStocks() ?? null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = (refresh = false) => {
    setLoading(true);
    setError(null);
    fetchLiveUsStocks(refresh)
      .then((res) => setUs(res))
      .catch((e: Error) => setError(e.message || "無法連線 Yahoo Finance"))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (!us && !loading) load(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return <UsStocksRotationPanel data={us} loading={loading} error={error} onRefresh={() => load(true)} />;
}

export function IntelExternalHlArbPanel() {
  const [hl, setHl] = useState<LiveHyperliquidResponse | null>(() => getCachedLiveHyperliquid() ?? null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = (refresh = false) => {
    setLoading(true);
    setError(null);
    fetchLiveHyperliquid(refresh)
      .then((res) => setHl(res))
      .catch((e: Error) => setError(e.message || "無法連線 Hyperliquid 跨所費率"))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (!hl && !loading) load(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return <HyperliquidArbPanel data={hl} loading={loading} error={error} onRefresh={() => load(true)} />;
}
