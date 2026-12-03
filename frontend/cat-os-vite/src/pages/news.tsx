import { useState } from "react";
import { createFileRoute } from "@tanstack/react-router";
import { AppShell } from "@/components/catos/shell";
import { CatModuleHeader, CatSubTabs, PlannedModulePanel } from "@/components/catos/cat-subtabs";

export const Route = createFileRoute("/news")({
  head: () => ({ meta: [{ title: "資訊早報 · catOS" }] }),
  component: NewsPage,
});

type NewsTab = "briefs" | "calendar" | "notices" | "wire";

function NewsPage() {
  const [tab, setTab] = useState<NewsTab>("briefs");

  return (
    <AppShell>
      <div className="mx-auto w-full max-w-[1640px] space-y-3">
        <CatModuleHeader
          eyebrow="INTEL FEED"
          title="資訊早報"
          desc="專注量化交易決策所需的高信噪比情報（AI 早報與 24H 對帳、財經與解鎖日曆、交易所公告），刻意剔除社群廣場與促銷活動。"
          tabs={
            <CatSubTabs
              value={tab}
              onChange={setTab}
              items={[
                { id: "briefs", label: "AI 早報與對帳", status: "planned" },
                { id: "calendar", label: "財經與解鎖日曆", status: "planned" },
                { id: "notices", label: "交易所公告", status: "planned" },
                { id: "wire", label: "即時快訊", status: "planned" },
              ]}
            />
          }
        />

        {tab === "briefs" && (
          <PlannedModulePanel
            code="INTEL / AI BRIEFS"
            title="每日 AI 市場早報與 24 小時自動對帳"
            summary="每日台北 08:00 產出結構化重點早報（昨日強弱、宏觀流動性變化、費率極值、今日關鍵事件），並對每條方向性觀點執行 24H 事後行情自動對帳，公開真實命中率。"
            capabilities={[
              "結構化早報卡片（強制附資料時間、已查資料來源、缺值誠實標註）",
              "方向性觀點 24 小時 1H K 線自動對帳紀錄與勝率曲線",
              "未來直接串接本機 OmniKeep / Yaozi 情報中樞，統一進 Telegram 個人通知",
            ]}
            dataSources={["OmniKeep 本機情報彙整 / Yaozi 獨立服務（待二期串接）", "CatOS 本機 OKX / FRED / Deribit 公開即時數據"]}
            extraNote="去社群化設計：刻意不納入 Sentrix 的社群貼文廣場與交易所返佣促銷，確保情報面零雜訊。"
          />
        )}

        {tab === "calendar" && (
          <PlannedModulePanel
            code="INTEL / EVENT CALENDAR"
            title="宏觀財經與代幣解鎖日曆"
            summary="整合 FOMC、CPI、非農就業、期權季交割日與大額代幣解鎖日曆，高波動事件前提醒檢視持倉槓桿或暫停自動調倉。"
            capabilities={[
              "本週事件時間軸（依衝擊等級高／中／低標色）",
              "高衝擊宏觀事件前自動在底部 OS 狀態列顯示倒數提醒",
            ]}
            dataSources={["公開財經日曆源與代幣解鎖排程（待授權）"]}
          />
        )}

        {tab === "notices" && (
          <PlannedModulePanel
            code="INTEL / EXCHANGE NOTICES"
            title="交易所重要公告監控"
            summary="過濾 OKX / Binance 合約上下架、保證金檔位調整、資金費率結算週期變更與系統維護公告。"
            capabilities={[
              "只追蹤與 CatOS 持倉標的相關的合約規則與維護公告",
              "合約下架或保證金階梯變動即時高優先告警",
            ]}
            dataSources={["OKX 公開公告端點（待授權）"]}
          />
        )}

        {tab === "wire" && (
          <PlannedModulePanel
            code="INTEL / MARKET WIRE"
            title="低雜訊即時突發快訊"
            summary="過濾重複轉貼與情緒標題，僅保留對流動性、監管、交易所安全與主流標的具實質影響的突發訊息。"
            capabilities={[
              "關鍵字與持倉標的過濾器",
              "一鍵收藏至 OmniKeep 進行深度研究",
            ]}
            dataSources={["獨立情報源（待授權與 Yaozi 整合）"]}
          />
        )}
      </div>
    </AppShell>
  );
}
