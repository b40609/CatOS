import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import {
  Activity,
  ArrowRightLeft,
  BarChart3,
  Globe,
  TrendingUp,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import {
  HyperliquidArbPanel,
  MacroLiquidityPanel,
  OptionsGexPanel,
  UsStocksRotationPanel,
} from "@/components/catos/live-intel-panels";
import {
  fetchLiveHyperliquid,
  fetchLiveMacro,
  fetchLiveOptions,
  fetchLiveUsStocks,
  getCachedLiveHyperliquid,
  getCachedLiveMacro,
  getCachedLiveOptions,
  getCachedLiveUsStocks,
  type LiveHyperliquidResponse,
  type LiveMacroResponse,
  type LiveOptionsResponse,
  type LiveUsStocksResponse,
} from "@/adapters/pro-analytics-adapter";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/intel-hub")({
  component: IntelHubPage,
});

export type IntelTab = "macro" | "options" | "hyperliquid" | "us-stocks";

const INTEL_TABS: { id: IntelTab; label: string; icon: typeof Globe }[] = [
  { id: "macro", label: "總經流動性", icon: Globe },
  { id: "options", label: "期權衍生品", icon: BarChart3 },
  { id: "hyperliquid", label: "Hyperliquid 套利", icon: ArrowRightLeft },
  { id: "us-stocks", label: "美股板塊輪動", icon: TrendingUp },
];

export function IntelHubPage({ initialTab = "macro" }: { initialTab?: IntelTab } = {}) {
  const [tab, setTab] = useState<IntelTab>(initialTab);
  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  // Macro
  const [macro, setMacro] = useState<LiveMacroResponse | null>(() => getCachedLiveMacro() ?? null);
  const [macroLoading, setMacroLoading] = useState(false);
  const [macroErr, setMacroErr] = useState<string | null>(null);

  // Options
  const [optCur, setOptCur] = useState<"BTC" | "ETH">("BTC");
  const [optionsMap, setOptionsMap] = useState<Partial<Record<"BTC" | "ETH", LiveOptionsResponse>>>(() => {
    const initial: Partial<Record<"BTC" | "ETH", LiveOptionsResponse>> = {};
    const btc = getCachedLiveOptions("BTC");
    const eth = getCachedLiveOptions("ETH");
    if (btc) initial.BTC = btc;
    if (eth) initial.ETH = eth;
    return initial;
  });
  const [optLoading, setOptLoading] = useState(false);
  const [optErr, setOptErr] = useState<string | null>(null);

  // Hyperliquid
  const [hl, setHl] = useState<LiveHyperliquidResponse | null>(() => getCachedLiveHyperliquid() ?? null);
  const [hlLoading, setHlLoading] = useState(false);
  const [hlErr, setHlErr] = useState<string | null>(null);

  // US Stocks
  const [us, setUs] = useState<LiveUsStocksResponse | null>(() => getCachedLiveUsStocks() ?? null);
  const [usLoading, setUsLoading] = useState(false);
  const [usErr, setUsErr] = useState<string | null>(null);

  const loadMacro = (refresh = false) => {
    setMacroLoading(true);
    setMacroErr(null);
    fetchLiveMacro(refresh)
      .then((res) => setMacro(res))
      .catch((e: Error) => setMacroErr(e.message || "無法連線 FRED / CFTC"))
      .finally(() => setMacroLoading(false));
  };

  const loadOptions = (cur: "BTC" | "ETH", refresh = false) => {
    setOptLoading(true);
    setOptErr(null);
    fetchLiveOptions(cur, refresh)
      .then((res) => setOptionsMap((prev) => ({ ...prev, [cur]: res })))
      .catch((e: Error) => setOptErr(e.message || "無法連線 Deribit / OKX 期權"))
      .finally(() => setOptLoading(false));
  };

  const loadHl = (refresh = false) => {
    setHlLoading(true);
    setHlErr(null);
    fetchLiveHyperliquid(refresh)
      .then((res) => setHl(res))
      .catch((e: Error) => setHlErr(e.message || "無法連線 Hyperliquid"))
      .finally(() => setHlLoading(false));
  };

  const loadUs = (refresh = false) => {
    setUsLoading(true);
    setUsErr(null);
    fetchLiveUsStocks(refresh)
      .then((res) => setUs(res))
      .catch((e: Error) => setUsErr(e.message || "無法連線 Yahoo Finance"))
      .finally(() => setUsLoading(false));
  };

  useEffect(() => {
    if (tab === "macro" && !macro && !macroLoading) loadMacro(false);
    if (tab === "options" && !optionsMap[optCur] && !optLoading) loadOptions(optCur, false);
    if (tab === "hyperliquid" && !hl && !hlLoading) loadHl(false);
    if (tab === "us-stocks" && !us && !usLoading) loadUs(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, optCur]);

  return (
    <AppShell>
      <div className="space-y-4">
        <section className="panel p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-base font-semibold text-foreground">
              <Activity className="size-4.5 text-primary shrink-0" />
              <span>即時市場情報</span>
            </div>
            <span className="text-t1 text-muted-foreground">
              零金鑰公開唯讀端點 · 附快取與降級保護 · 不碰憑證與帳本
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 border-t border-white/[0.07] pt-3" role="tablist" aria-label="即時市場情報分頁">
            {INTEL_TABS.map((t) => {
              const Icon = t.icon;
              const active = tab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setTab(t.id)}
                  className={cn(
                    "inline-flex min-h-[34px] items-center gap-1.5 rounded-full px-3.5 text-t2 font-medium transition-colors cursor-pointer",
                    active
                      ? "bg-primary/20 text-primary font-semibold"
                      : "bg-white/[0.04] text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Icon className="size-3.5" />
                  <span>{t.label}</span>
                </button>
              );
            })}
          </div>
        </section>

        {tab === "macro" && (
          <MacroLiquidityPanel
            data={macro}
            loading={macroLoading}
            error={macroErr}
            onRefresh={() => loadMacro(true)}
          />
        )}

        {tab === "options" && (
          <OptionsGexPanel
            currency={optCur}
            onCurrencyChange={(c) => setOptCur(c)}
            data={optionsMap[optCur] ?? null}
            loading={optLoading}
            error={optErr}
            onRefresh={() => loadOptions(optCur, true)}
          />
        )}

        {tab === "hyperliquid" && (
          <HyperliquidArbPanel
            data={hl}
            loading={hlLoading}
            error={hlErr}
            onRefresh={() => loadHl(true)}
          />
        )}

        {tab === "us-stocks" && (
          <UsStocksRotationPanel
            data={us}
            loading={usLoading}
            error={usErr}
            onRefresh={() => loadUs(true)}
          />
        )}
      </div>
    </AppShell>
  );
}
