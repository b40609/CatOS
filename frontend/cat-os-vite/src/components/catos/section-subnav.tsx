import { CatSubTabs } from "@/components/catos/cat-subtabs";

export function QuantLabSubNav({ active }: { active: "backtest" | "optimization" | "validation" | "review" }) {
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <CatSubTabs
        value={active}
        items={[
          { id: "backtest", label: "歷史回測", to: "/backtest", status: "local" },
          { id: "optimization", label: "參數優化", to: "/optimization", status: "local" },
          { id: "validation", label: "滾動驗證", to: "/validation", status: "local" },
        ]}
      />
    </div>
  );
}

export function ResearchToolsSubNav({ active }: { active: "research-lab" | "ai-lab" | "bot-studio" | "intel-hub" }) {
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <CatSubTabs
        value={active}
        items={[
          { id: "intel-hub", label: "即時市場情報", to: "/intel-hub", status: "live" },
        ]}
      />
    </div>
  );
}

export function RiskLiveSubNav({ active }: { active: "risk" | "live" }) {
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <CatSubTabs
        value={active}
        items={[
          { id: "risk", label: "帳戶風控系統", to: "/risk", status: "local" },
          { id: "live", label: "實盤檢核", to: "/live", status: "local" },
        ]}
      />
    </div>
  );
}

export function SystemSubNav({ active }: { active: "settings" | "logs" }) {
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <CatSubTabs
        value={active}
        items={[
          { id: "settings", label: "系統設定", to: "/settings" },
          { id: "logs", label: "事件日誌", to: "/logs" },
        ]}
      />
    </div>
  );
}
