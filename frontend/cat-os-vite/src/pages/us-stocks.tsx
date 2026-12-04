import { useCallback, useEffect, useState } from "react";
import { createFileRoute } from "@tanstack/react-router";
import { AppShell } from "@/components/catos/shell";
import { CatModuleHeader, CatSubTabs, PlannedModulePanel } from "@/components/catos/cat-subtabs";
import { UsStocksRotationPanel } from "@/components/catos/live-intel-panels";
import { fetchLiveUsStocks, type LiveUsStocksResponse } from "@/adapters/pro-analytics-adapter";

export const Route = createFileRoute("/us-stocks")({
  head: () => ({ meta: [{ title: "美股市場 · catOS" }] }),
  component: UsStocksPage,
});

type UsTab = "overview" | "screener" | "etf-options" | "holders" | "chains";

function UsStocksPage() {
  const [tab, setTab] = useState<UsTab>("overview");
  const [data, setData] = useState<LiveUsStocksResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback((refresh = false) => {
    setLoading(true);
    setError(null);
    fetchLiveUsStocks(refresh)
      .then(setData)
      .catch((e: Error) => setError(e.message || "無法連線 Yahoo Finance 公開報價"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (tab === "overview" && !data && !loading) load(false);
  }, [tab, data, loading, load]);

  return (
    <AppShell>
      <div className="mx-auto w-full max-w-[1640px] space-y-3">
        <CatModuleHeader
          eyebrow="US EQUITIES"
          title="美股市場"
          desc="美股四大指數、加密概念股（MSTR / COIN / MARA 等）與 11 大板塊 ETF 相對強弱（RRG）跨市場輪動。"
          tabs={
            <CatSubTabs
              value={tab}
              onChange={setTab}
              items={[
                { id: "overview", label: "大盤與板塊 RRG", status: "live" },
                { id: "screener", label: "強弱與選股器", status: "planned" },
                { id: "etf-options", label: "美股 ETF 與期權", status: "planned" },
                { id: "holders", label: "機構 13F 與內部人", status: "planned" },
                { id: "chains", label: "AI 與加密產業鏈", status: "planned" },
              ]}
            />
          }
        />

        {tab === "overview" && (
          <UsStocksRotationPanel data={data} loading={loading} error={error} onRefresh={() => load(true)} />
        )}

        {tab === "screener" && (
          <PlannedModulePanel
            code="US / SCREENER & HEATMAP"
            title="個股相對強弱、熱力圖與條件選股器"
            summary="提供美股多維條件選股（動能、估值、獲利成長、量價異動）、市值熱力圖與主力資金流向。"
            capabilities={[
              "S&P 500 / Nasdaq 100 市值加權漲跌熱力圖",
              "條件選股器（RS 強度、均線排列、籌碼與主力資金 CMF/OBV）",
              "與 BTC 相關係數矩陣對照（跨資產風險預算）",
            ]}
            dataSources={["Yahoo Finance 公開圖表端點", "Finnhub / FMP / FINRA ATS（待授權）"]}
          />
        )}

        {tab === "etf-options" && (
          <PlannedModulePanel
            code="US / ETF & OPTIONS"
            title="美股 ETF 資金流、代幣化股票與期權異常"
            summary="追蹤 SPY/QQQ/IBIT/FBTC 資金流向、代幣化美股溢價以及美股異常期權大單掃貨（Unusual Options Activity）。"
            capabilities={[
              "美股與加密現貨 ETF 單日／週度申購贖回淨流向",
              "科技巨頭與加密概念股異常期權大單監控",
              "Put/Call Ratio 與隱含波動率分位",
            ]}
            dataSources={["公開 ETF 流量報表與期權鏈源（待授權）"]}
          />
        )}

        {tab === "holders" && (
          <PlannedModulePanel
            code="US / 13F & INSIDERS"
            title="機構 13F 持倉、內部人 Form 4 與國會交易"
            summary="解析 SEC EDGAR 季度 13F 頂級機構持股變動、公司內部人 Form 4 買賣與美國國會議員申報紀錄。"
            capabilities={[
              "SEC 13F 機構增減持與加密相關持股排行",
              "Form 4 高管集中買入／減持警示",
              "與個人 UAnalyze 研究清單跨專案對照",
            ]}
            dataSources={["SEC EDGAR 公開申報資料（待授權）", "US House Clerk 公開申報（待授權）"]}
          />
        )}

        {tab === "chains" && (
          <PlannedModulePanel
            code="US / SUPPLY CHAINS"
            title="美股與台美供應鏈圖譜"
            summary="對照 AI 算力、比特幣礦機與金融基礎設施上下游供應鏈同向訊號。"
            capabilities={[
              "AI 伺服器／算力／加密礦業／穩定幣發行商上下游對照表",
              "板塊龍頭同向動能匯流指標",
            ]}
            dataSources={["與 UAnalyze 供應鏈圖譜架構對齊（待二期串接）"]}
          />
        )}
      </div>
    </AppShell>
  );
}
