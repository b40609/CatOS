import { useState } from "react";
import { createFileRoute } from "@tanstack/react-router";
import { AppShell } from "@/components/catos/shell";
import { CatModuleHeader, CatSubTabs, PlannedModulePanel } from "@/components/catos/cat-subtabs";

export const Route = createFileRoute("/flows")({
  head: () => ({ meta: [{ title: "資金流中心 · catOS" }] }),
  component: FlowsPage,
});

type FlowTab = "desk" | "etf" | "spot" | "exchanges" | "stablecoins" | "treasuries";

function FlowsPage() {
  const [tab, setTab] = useState<FlowTab>("desk");

  return (
    <AppShell>
      <div className="mx-auto w-full max-w-[1640px] space-y-3">
        <CatModuleHeader
          eyebrow="CAPITAL FLOW"
          title="資金流中心"
          desc="追蹤現貨 ETF 淨流入、交易所鏈上流向、穩定幣鑄造與公鏈 TVL、以及上市公司持幣動態。"
          tabs={
            <CatSubTabs
              value={tab}
              onChange={setTab}
              items={[
                { id: "desk", label: "資金動向總覽", status: "planned" },
                { id: "etf", label: "現貨 ETF", status: "planned" },
                { id: "spot", label: "現貨淨流入", status: "planned" },
                { id: "exchanges", label: "交易所鏈上流向", status: "planned" },
                { id: "stablecoins", label: "穩定幣與公鏈", status: "planned" },
                { id: "treasuries", label: "上市公司持幣", status: "planned" },
              ]}
            />
          }
        />

        {tab === "desk" && (
          <PlannedModulePanel
            code="FLOWS / DESK"
            title="全市場資金動向總覽"
            summary="將 BTC/ETH 現貨 ETF 淨流向、穩定幣淨鑄造、交易所餘額變動與跨市場資金匯整為單一資金溫度計，作為動能策略的宏觀濾網。"
            capabilities={[
              "ETF 每日淨申購＋穩定幣 7D 變化＋交易所淨提幣三維資金分數",
              "主流資產跨市場相對資金強弱（BTC / ETH / SOL / 黃金 / QQQ）",
              "與宏觀淨流動性 (/macro) 交叉對照，辨識增量市 vs 存量博弈",
            ]}
            dataSources={["DeFiLlama 公開穩定幣與公鏈 API（待授權）", "公開 ETF 日流量源（待授權）"]}
          />
        )}

        {tab === "etf" && (
          <PlannedModulePanel
            code="FLOWS / SPOT ETF"
            title="美國 BTC / ETH 現貨 ETF 每日淨流入"
            summary="追蹤 IBIT、FBTC、ARKB、BITB、GBTC 等現貨 ETF 逐日申購／贖回淨額與累計持倉，對照現貨價格走勢。"
            capabilities={[
              "各發行商逐日淨流入表格與累積持幣面積圖",
              "連續淨流入／淨流出天數統計與轉折警示",
            ]}
            dataSources={["公開 ETF 每日流量統計端點（待授權）"]}
          />
        )}

        {tab === "spot" && (
          <PlannedModulePanel
            code="FLOWS / SPOT NETFLOW"
            title="主流幣現貨淨流入與大額轉帳"
            summary="監控主流交易所現貨主動買賣淨額與鏈上大額異常轉帳，辨識主力現貨承接或派發。"
            capabilities={[
              "1H / 4H / 24H 現貨淨流入排行",
              "單筆大額鏈上轉入／轉出交易所地址警報",
            ]}
            dataSources={["OKX / Binance 現貨成交流與公開區塊瀏覽器端點（待授權）"]}
          />
        )}

        {tab === "exchanges" && (
          <PlannedModulePanel
            code="FLOWS / EXCHANGES"
            title="交易所鏈上儲備與資金流向"
            summary="追蹤各大交易所 BTC/ETH/USDT 儲備餘額變化與淨流入／淨流出趨勢。"
            capabilities={[
              "主要交易所儲備餘額 7D / 30D 變化率",
              "異常巨額儲備異動與提幣潮監測",
            ]}
            dataSources={["DeFiLlama CEX Transparency / 公開鏈上瀏覽器（待授權）"]}
          />
        )}

        {tab === "stablecoins" && (
          <PlannedModulePanel
            code="FLOWS / STABLECOINS & CHAINS"
            title="穩定幣市值擴張與公鏈資金遷徙"
            summary="追蹤 USDT、USDC、USDe 等穩定幣總市值增發速度，以及 Ethereum、Solana、Arbitrum、Base、Hyperliquid 等公鏈淨流入與 TVL。"
            capabilities={[
              "穩定幣 7D / 30D 淨增發曲線（場外增量資金核心領先指標）",
              "跨鏈橋淨流入與公鏈 TVL / 活躍地址排行",
            ]}
            dataSources={["DeFiLlama Stablecoins & Chains 公開唯讀 API（零金鑰，待授權接入）"]}
          />
        )}

        {tab === "treasuries" && (
          <PlannedModulePanel
            code="FLOWS / CORPORATE TREASURIES"
            title="上市公司持幣與 Strategy (MSTR) 買入紀錄"
            summary="彙整公開上市公司比特幣／以太幣資產負債表儲備、平均持倉成本與歷次增持時間點對照。"
            capabilities={[
              "上市公司 BTC 持倉量排行、持倉均價與佔流通量比例",
              "Strategy 歷次買入時點疊加 BTC 價格走勢對照",
            ]}
            dataSources={["公開財報／SEC 8-K 申報彙整源（待授權）"]}
          />
        )}
      </div>
    </AppShell>
  );
}
