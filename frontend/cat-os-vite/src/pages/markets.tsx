import { useCallback, useEffect, useMemo, useState } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import { ArrowUpRight, RefreshCw, Search } from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { CatModuleHeader, CatSubTabs, PlannedModulePanel } from "@/components/catos/cat-subtabs";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { fetchLiveOkxMarket, type LiveOkxMarketResponse, type LiveOkxTickerRow } from "@/adapters/pro-analytics-adapter";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/markets")({
  head: () => ({ meta: [{ title: "行情總覽 · catOS" }] }),
  component: MarketsPage,
});

type MarketTab = "all" | "movers" | "funding" | "sectors" | "unlocks";

function fmtUsdCompact(v: number): string {
  if (!Number.isFinite(v) || v === 0) return "—";
  if (Math.abs(v) >= 1e9) return `$${(v / 1e9).toFixed(2)}B`;
  if (Math.abs(v) >= 1e6) return `$${(v / 1e6).toFixed(1)}M`;
  if (Math.abs(v) >= 1e3) return `$${(v / 1e3).toFixed(1)}K`;
  return `$${v.toFixed(2)}`;
}

function fmtPrice(v: number): string {
  if (!Number.isFinite(v)) return "—";
  if (v >= 1000) return v.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  if (v >= 1) return v.toLocaleString("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
  return v.toFixed(5);
}

function MarketsPage() {
  const [tab, setTab] = useState<MarketTab>("all");
  const [data, setData] = useState<LiveOkxMarketResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [sortBy, setSortBy] = useState<"vol" | "chg" | "oi" | "apr">("vol");

  const load = useCallback(async (refresh = false) => {
    setLoading(true);
    setError(null);
    try {
      setData(await fetchLiveOkxMarket(refresh));
    } catch (e) {
      setError((e as Error).message || "讀不到 OKX 即時行情");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(false);
  }, [load]);

  const mergedRows = useMemo(() => {
    if (!data) return [] as LiveOkxTickerRow[];
    const seen = new Map<string, LiveOkxTickerRow>();
    for (const r of [...(data.core_rows ?? []), ...(data.top_volume_rows ?? [])]) {
      if (!seen.has(r.symbol)) seen.set(r.symbol, r);
    }
    let rows = Array.from(seen.values());
    const q = query.trim().toUpperCase();
    if (q) rows = rows.filter((r) => r.base.toUpperCase().includes(q) || r.symbol.toUpperCase().includes(q));
    if (tab === "movers") {
      rows.sort((a, b) => Math.abs(b.change_24h_pct) - Math.abs(a.change_24h_pct));
    } else if (tab === "funding") {
      rows.sort((a, b) => Math.abs(b.funding_apr_pct ?? 0) - Math.abs(a.funding_apr_pct ?? 0));
    } else if (sortBy === "chg") {
      rows.sort((a, b) => b.change_24h_pct - a.change_24h_pct);
    } else if (sortBy === "oi") {
      rows.sort((a, b) => b.oi_usd - a.oi_usd);
    } else if (sortBy === "apr") {
      rows.sort((a, b) => (b.funding_apr_pct ?? -999) - (a.funding_apr_pct ?? -999));
    } else {
      rows.sort((a, b) => b.vol_24h_usd - a.vol_24h_usd);
    }
    return rows;
  }, [data, query, sortBy, tab]);

  const isLiveTab = tab === "all" || tab === "movers" || tab === "funding";

  return (
    <AppShell>
      <div className="mx-auto w-full max-w-[1640px] space-y-3">
        <CatModuleHeader
          eyebrow="MARKETS"
          title="行情總覽"
          desc="直連 OKX 公開永續行情、24H 漲跌、成交量、未平倉量與即時資金費率年化。"
          actions={
            <V2Tooltip label="立即刷新 OKX 即時行情" side="bottom">
              <button
                type="button"
                disabled={loading}
                onClick={() => void load(true)}
                className="inline-flex h-7 items-center gap-1.5 rounded border border-border bg-background/80 px-2.5 font-mono text-t2 text-foreground hover:border-primary/45 hover:text-primary disabled:opacity-50 cursor-pointer"
              >
                <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
                <span>更新行情</span>
              </button>
            </V2Tooltip>
          }
          tabs={
            <CatSubTabs
              value={tab}
              onChange={setTab}
              items={[
                { id: "all", label: "即時行情", count: mergedRows.length || undefined, status: "live" },
                { id: "movers", label: "漲跌異動", status: "live" },
                { id: "funding", label: "費率與 OI", status: "live" },
                { id: "sectors", label: "加密板塊", status: "planned" },
                { id: "unlocks", label: "新幣與解鎖", status: "planned" },
              ]}
            />
          }
        />

        {isLiveTab ? (
          <section className="overflow-hidden rounded-md border border-border bg-surface">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/80 px-4 py-2.5">
              <div className="relative w-56 max-w-full">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="篩選幣種（BTC / ETH / SOL…）"
                  className="h-8 w-full rounded border border-border bg-background/80 pl-8 pr-2.5 text-t2 text-foreground outline-none focus:border-primary/60"
                />
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {tab === "all" && (
                  <CatSubTabs
                    value={sortBy}
                    onChange={setSortBy}
                    items={[
                      { id: "vol", label: "成交額" },
                      { id: "chg", label: "24H 漲幅" },
                      { id: "oi", label: "未平倉量" },
                      { id: "apr", label: "費率年化" },
                    ]}
                  />
                )}
                {data && (
                  <span className="font-mono text-t1 text-muted-foreground">
                    全場 USDT 永續 {data.total_usdt_swaps} 檔
                  </span>
                )}
              </div>
            </div>

            {error && (
              <div className="m-3 rounded border border-bad/40 bg-bad/10 px-3 py-2 text-t2 text-bad">{error}</div>
            )}

            <div className="overflow-x-auto">
              <table className="w-full min-w-[780px] text-left text-t3">
                <thead className="border-b border-border/80 text-t1 text-muted-foreground">
                  <tr>
                    <th className="px-4 py-2 font-medium">合約</th>
                    <th className="px-3 py-2 text-right font-medium">最新價</th>
                    <th className="px-3 py-2 text-right font-medium">24h 漲跌幅</th>
                    <th className="px-3 py-2 text-right font-medium">24h 成交額</th>
                    <th className="px-3 py-2 text-right font-medium">OI</th>
                    <th className="px-3 py-2 text-right font-medium">資金費率</th>
                    <th className="px-3 py-2 text-right font-medium">費率年化</th>
                    <th className="px-4 py-2 text-right font-medium">圖表</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/50 font-mono tabular-nums">
                  {mergedRows.length === 0 && (
                    <tr>
                      <td colSpan={8} className="px-4 py-10 text-center font-sans text-t3 text-muted-foreground">
                        {loading ? "讀取 OKX 即時行情中…" : "沒有符合條件的合約"}
                      </td>
                    </tr>
                  )}
                  {mergedRows.map((row) => (
                    <tr key={row.symbol} className="hover:bg-white/[0.025]">
                      <td className="px-4 py-2">
                        <div className="font-semibold text-foreground">{row.base}</div>
                        <div className="text-t1 text-muted-foreground">{row.symbol}</div>
                      </td>
                      <td className="px-3 py-2 text-right text-foreground">${fmtPrice(row.last)}</td>
                      <td
                        className={cn(
                          "px-3 py-2 text-right font-semibold",
                          row.change_24h_pct > 0 ? "text-up" : row.change_24h_pct < 0 ? "text-down" : "text-foreground",
                        )}
                      >
                        {row.change_24h_pct > 0 ? "+" : ""}
                        {row.change_24h_pct.toFixed(2)}%
                      </td>
                      <td className="px-3 py-2 text-right text-foreground/85">{fmtUsdCompact(row.vol_24h_usd)}</td>
                      <td className="px-3 py-2 text-right text-foreground/85">{fmtUsdCompact(row.oi_usd)}</td>
                      <td className="px-3 py-2 text-right text-muted-foreground">
                        {row.funding_rate_pct !== null ? `${row.funding_rate_pct.toFixed(4)}%` : "—"}
                      </td>
                      <td
                        className={cn(
                          "px-3 py-2 text-right",
                          row.funding_apr_pct !== null && row.funding_apr_pct > 15
                            ? "text-warn font-semibold"
                            : row.funding_apr_pct !== null && row.funding_apr_pct < 0
                              ? "text-down"
                              : "text-foreground/85",
                        )}
                      >
                        {row.funding_apr_pct !== null ? `${row.funding_apr_pct > 0 ? "+" : ""}${row.funding_apr_pct.toFixed(1)}%` : "—"}
                      </td>
                      <td className="px-4 py-2 text-right">
                        <Link
                          to="/pro-chart"
                          className="inline-flex items-center gap-1 rounded border border-border bg-background/70 px-2 py-0.5 text-t1 text-muted-foreground hover:border-primary/50 hover:text-primary"
                        >
                          K 線 <ArrowUpRight className="size-3" />
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ) : tab === "sectors" ? (
          <PlannedModulePanel
            code="MARKETS / SECTORS"
            title="加密板塊與報酬率熱圖"
            summary="依 L1、L2、AI、DeFi、Meme、RWA 等敘事板塊彙整市值加權漲跌幅、資金輪動強度與 7D/30D/90D 報酬率熱圖。"
            capabilities={[
              "加密板塊 24H / 7D / 30D 強弱矩陣與領漲龍頭篩選",
              "主流幣種跨週期報酬率熱力圖與技術指標過熱掃描（RSI / 布林帶寬）",
              "與本機策略庫連動，一鍵切換回測標的",
            ]}
            dataSources={["CoinGecko / DefiLlama 板塊分類（待授權）", "OKX 全市場現貨＋永續公開 K 線"]}
          />
        ) : (
          <PlannedModulePanel
            code="MARKETS / LISTINGS & UNLOCKS"
            title="新幣上線、韓所溢價與代幣解鎖"
            summary="追蹤各大交易所新幣上線投研、韓國 Upbit/Bithumb 泡菜溢價（Kimchi Premium），以及未來 30 天大額代幣解鎖供給衝擊。"
            capabilities={[
              "未來 30 天懸崖式解鎖（Cliff Unlock）占流通市值比例排行",
              "韓所溢價即時監測與極值預警",
              "新幣上線首週流動性、FDV 與資金費率追蹤",
            ]}
            dataSources={["Upbit / Bithumb 公開行情（待授權）", "Tokenomist / DefiLlama Unlocks 公開資料（待授權）"]}
          />
        )}
      </div>
    </AppShell>
  );
}
