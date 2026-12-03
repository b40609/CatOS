import { useCallback, useEffect, useState } from "react";
import { createFileRoute } from "@tanstack/react-router";
import { AppShell } from "@/components/catos/shell";
import { CatModuleHeader, CatSubTabs, PlannedModulePanel } from "@/components/catos/cat-subtabs";
import {
  HyperliquidArbPanel,
  MacroLiquidityPanel,
  OptionsGexPanel,
} from "@/components/catos/live-intel-panels";
import {
  fetchLiveHyperliquid,
  fetchLiveMacro,
  fetchLiveOkxMarket,
  fetchLiveOptions,
  type LiveHyperliquidResponse,
  type LiveMacroResponse,
  type LiveOkxMarketResponse,
  type LiveOptionsResponse,
} from "@/adapters/pro-analytics-adapter";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/derivatives")({
  head: () => ({ meta: [{ title: "衍生品中心 · catOS" }] }),
  component: DerivativesPage,
});

type DerivTab = "options" | "hyperliquid" | "funding" | "cme" | "liquidation" | "walls" | "crowding";

function DerivativesPage() {
  const [tab, setTab] = useState<DerivTab>("options");

  const [optCur, setOptCur] = useState<"BTC" | "ETH">("BTC");
  const [optMap, setOptMap] = useState<Partial<Record<"BTC" | "ETH", LiveOptionsResponse>>>({});
  const [optLoading, setOptLoading] = useState(false);
  const [optErr, setOptErr] = useState<string | null>(null);

  const [hl, setHl] = useState<LiveHyperliquidResponse | null>(null);
  const [hlLoading, setHlLoading] = useState(false);
  const [hlErr, setHlErr] = useState<string | null>(null);

  const [okx, setOkx] = useState<LiveOkxMarketResponse | null>(null);
  const [okxLoading, setOkxLoading] = useState(false);
  const [okxErr, setOkxErr] = useState<string | null>(null);

  const [macro, setMacro] = useState<LiveMacroResponse | null>(null);
  const [macroLoading, setMacroLoading] = useState(false);
  const [macroErr, setMacroErr] = useState<string | null>(null);

  const loadOpt = useCallback((cur: "BTC" | "ETH", refresh = false) => {
    setOptLoading(true);
    setOptErr(null);
    fetchLiveOptions(cur, refresh)
      .then((res) => setOptMap((prev) => ({ ...prev, [cur]: res })))
      .catch((e: Error) => setOptErr(e.message || "讀不到期權資料"))
      .finally(() => setOptLoading(false));
  }, []);

  const loadHl = useCallback((refresh = false) => {
    setHlLoading(true);
    setHlErr(null);
    fetchLiveHyperliquid(refresh)
      .then(setHl)
      .catch((e: Error) => setHlErr(e.message || "讀不到 Hyperliquid 資料"))
      .finally(() => setHlLoading(false));
  }, []);

  const loadOkx = useCallback((refresh = false) => {
    setOkxLoading(true);
    setOkxErr(null);
    fetchLiveOkxMarket(refresh)
      .then(setOkx)
      .catch((e: Error) => setOkxErr(e.message || "讀不到 OKX 費率資料"))
      .finally(() => setOkxLoading(false));
  }, []);

  const loadMacro = useCallback((refresh = false) => {
    setMacroLoading(true);
    setMacroErr(null);
    fetchLiveMacro(refresh)
      .then(setMacro)
      .catch((e: Error) => setMacroErr(e.message || "讀不到 CFTC CME 持倉"))
      .finally(() => setMacroLoading(false));
  }, []);

  useEffect(() => {
    if (tab === "options" && !optMap[optCur] && !optLoading) loadOpt(optCur, false);
    if (tab === "hyperliquid" && !hl && !hlLoading) loadHl(false);
    if (tab === "funding" && !okx && !okxLoading) loadOkx(false);
    if (tab === "cme" && !macro && !macroLoading) loadMacro(false);
  }, [tab, optCur, optMap, optLoading, hl, hlLoading, okx, okxLoading, macro, macroLoading, loadOpt, loadHl, loadOkx, loadMacro]);

  return (
    <AppShell>
      <div className="mx-auto w-full max-w-[1640px] space-y-3">
        <CatModuleHeader
          eyebrow="DERIVATIVES"
          title="衍生品中心"
          desc="加密期權 GEX 與最大痛點、Hyperliquid 跨所費率差、OKX 永續費率與未平倉量、CFTC CME 機構持倉。"
          tabs={
            <CatSubTabs
              value={tab}
              onChange={setTab}
              items={[
                { id: "options", label: "加密期權 GEX", status: "live" },
                { id: "hyperliquid", label: "Hyperliquid 監控", status: "live" },
                { id: "funding", label: "資金費率與 OI", status: "live" },
                { id: "cme", label: "CME 持倉", status: "live" },
                { id: "liquidation", label: "清算地圖", status: "planned" },
                { id: "walls", label: "大額掛單牆", status: "planned" },
                { id: "crowding", label: "擁擠與鯨魚象限", status: "planned" },
              ]}
            />
          }
        />

        {tab === "options" && (
          <OptionsGexPanel
            currency={optCur}
            onCurrencyChange={setOptCur}
            data={optMap[optCur] ?? null}
            loading={optLoading}
            error={optErr}
            onRefresh={() => loadOpt(optCur, true)}
          />
        )}

        {tab === "hyperliquid" && (
          <HyperliquidArbPanel data={hl} loading={hlLoading} error={hlErr} onRefresh={() => loadHl(true)} />
        )}

        {tab === "funding" && (
          <section className="overflow-hidden rounded-md border border-border bg-surface">
            <header className="flex items-center justify-between border-b border-border/80 px-4 py-2.5">
              <span className="text-t4 font-semibold text-foreground">OKX 核心永續合約資金費率與未平倉排行</span>
              <button
                type="button"
                disabled={okxLoading}
                onClick={() => loadOkx(true)}
                className="rounded border border-border bg-background/80 px-2.5 py-1 font-mono text-t1 text-foreground hover:border-primary/45 cursor-pointer disabled:opacity-50"
              >
                {okxLoading ? "刷新中…" : "立即刷新"}
              </button>
            </header>
            {okxErr && <div className="m-3 rounded border border-bad/40 bg-bad/10 px-3 py-2 text-t2 text-bad">{okxErr}</div>}
            <div className="overflow-x-auto">
              <table className="w-full min-w-[680px] text-left font-mono text-t2 tabular-nums">
                <thead className="border-b border-border/80 text-t1 text-muted-foreground">
                  <tr>
                    <th className="px-4 py-2 font-sans font-medium">合約</th>
                    <th className="px-3 py-2 text-right font-sans font-medium">標記現價</th>
                    <th className="px-3 py-2 text-right font-sans font-medium">當期費率</th>
                    <th className="px-3 py-2 text-right font-sans font-medium">年化費率</th>
                    <th className="px-4 py-2 text-right font-sans font-medium">未平倉 OI (USD)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/50">
                  {(okx?.core_rows ?? []).map((r) => (
                    <tr key={r.symbol} className="hover:bg-white/[0.02]">
                      <td className="px-4 py-2 font-semibold text-foreground">{r.symbol}</td>
                      <td className="px-3 py-2 text-right">${r.last.toLocaleString("en-US", { maximumFractionDigits: 4 })}</td>
                      <td className="px-3 py-2 text-right">{r.funding_rate_pct !== null ? `${r.funding_rate_pct.toFixed(4)}%` : "—"}</td>
                      <td
                        className={cn(
                          "px-3 py-2 text-right font-semibold",
                          (r.funding_apr_pct ?? 0) > 15 ? "text-warn" : (r.funding_apr_pct ?? 0) < 0 ? "text-down" : "text-up",
                        )}
                      >
                        {r.funding_apr_pct !== null ? `${r.funding_apr_pct > 0 ? "+" : ""}${r.funding_apr_pct.toFixed(2)}%` : "—"}
                      </td>
                      <td className="px-4 py-2 text-right">${(r.oi_usd / 1e6).toFixed(2)}M</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {tab === "cme" && (
          <MacroLiquidityPanel data={macro} loading={macroLoading} error={macroErr} onRefresh={() => loadMacro(true)} />
        )}

        {tab === "liquidation" && (
          <PlannedModulePanel
            code="DERIVATIVES / LIQUIDATION"
            title="全網清算熱圖與磁吸價位"
            summary="統計 1H / 4H / 24H 全網多空爆倉額與槓桿清算密集價位區（Liquidation Clusters），協助策略設定保護性止損與避免追高殺低。"
            capabilities={[
              "多空爆倉熱力價位帶與上下方最大磁吸區距離%",
              "主流幣種 24H 爆倉榜與極端插針回溯",
              "與專業圖表 (/pro-chart) 疊加清算區圖層",
            ]}
            dataSources={["Binance / OKX / Bybit 公開爆倉流（待授權）"]}
          />
        )}

        {tab === "walls" && (
          <PlannedModulePanel
            code="DERIVATIVES / ORDERBOOK WALLS"
            title="大額掛單牆與盤口失衡"
            summary="偵測現貨與永續 ±2% / ±5% 深度內的機構大額委買／委賣牆、撤單假牆與 Taker 主動買賣差（CVD）。"
            capabilities={[
              "跨所聚合 ±1% 與 ±5% 掛單失衡比率",
              "大額支撐／壓力掛單牆價位清單與距現價 %",
              "累積成交量差（CVD）與價格背離警示",
            ]}
            dataSources={["OKX / Binance 公開 L2 訂單簿深度（待授權）"]}
          />
        )}

        {tab === "crowding" && (
          <PlannedModulePanel
            code="DERIVATIVES / CROWDING & WHALES"
            title="多空擁擠排行與鯨魚 vs 散戶象限"
            summary="交叉比對大戶帳戶多空比、散戶人數多空比與費率極值，揪出高機率發生軋空或連環多殺多的擁擠合約。"
            capabilities={[
              "雙向軋空／多殺多擁擠度排行條圖",
              "鯨魚淨方向 vs 散戶多空比四象限分佈圖",
              "與本機策略風控連動，極端擁擠時提示降槓桿",
            ]}
            dataSources={["OKX / Binance 公開大戶多空比端點（待授權）", "Hyperliquid 大戶淨倉位聚合"]}
          />
        )}
      </div>
    </AppShell>
  );
}
