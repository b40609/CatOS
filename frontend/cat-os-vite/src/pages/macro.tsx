import { useCallback, useEffect, useState } from "react";
import { createFileRoute } from "@tanstack/react-router";
import { AppShell } from "@/components/catos/shell";
import { CatModuleHeader, CatSubTabs, PlannedModulePanel } from "@/components/catos/cat-subtabs";
import { MacroLiquidityPanel } from "@/components/catos/live-intel-panels";
import { fetchLiveMacro, type LiveMacroResponse } from "@/adapters/pro-analytics-adapter";

export const Route = createFileRoute("/macro")({
  head: () => ({ meta: [{ title: "宏觀總經 · catOS" }] }),
  component: MacroPage,
});

type MacroTab = "liquidity" | "cot" | "us-data";

function MacroPage() {
  const [tab, setTab] = useState<MacroTab>("liquidity");
  const [macro, setMacro] = useState<LiveMacroResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback((refresh = false) => {
    setLoading(true);
    setError(null);
    fetchLiveMacro(refresh)
      .then(setMacro)
      .catch((e: Error) => setError(e.message || "無法連線 FRED / CFTC"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!macro && !loading) load(false);
  }, [macro, loading, load]);

  return (
    <AppShell>
      <div className="mx-auto w-full max-w-[1640px] space-y-3">
        <CatModuleHeader
          eyebrow="MACRO"
          title="宏觀總經"
          desc="聯準會淨流動性（WALCL − TGA − RRP）、SOFR/IORB 短端利差、10Y/30Y 美債殖利率與 CFTC CME 比特幣期貨持倉報告。"
          tabs={
            <CatSubTabs
              value={tab}
              onChange={setTab}
              items={[
                { id: "liquidity", label: "全球宏觀與流動性", status: "live" },
                { id: "cot", label: "CFTC 機構持倉", status: "live" },
                { id: "us-data", label: "美國關鍵數據日曆", status: "planned" },
              ]}
            />
          }
        />

        {(tab === "liquidity" || tab === "cot") && (
          <MacroLiquidityPanel data={macro} loading={loading} error={error} onRefresh={() => load(true)} />
        )}

        {tab === "us-data" && (
          <PlannedModulePanel
            code="MACRO / US DATA"
            title="美國關鍵總經數據與事件排程"
            summary="整合 CPI、核心 PCE、非農就業（NFP）、FOMC 利率決議與初領失業金數據，顯示市場預期值、前值與公布倒數。"
            capabilities={[
              "高影響力美國宏觀數據倒數與公布前風險提示（可搭配一鍵「暫停自動調倉」）",
              "歷史公布值 vs 預期差值與 BTC 24H 波動統計",
              "與資訊早報 (/news) 的財經日曆同步",
            ]}
            dataSources={["FRED 公開統計序列", "BLS / BEA / Fed FOMC 官方日曆（待授權）"]}
          />
        )}
      </div>
    </AppShell>
  );
}
