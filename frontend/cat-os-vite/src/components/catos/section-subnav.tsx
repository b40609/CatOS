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
          { id: "review", label: "策略覆盤", to: "/review", status: "local" },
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
          { id: "research-lab", label: "研究與計算機", to: "/research-lab", status: "local" },
          { id: "ai-lab", label: "AI 結構審查", to: "/ai-lab", status: "local" },
          { id: "bot-studio", label: "機器人工作室", to: "/bot-studio", status: "local" },
          { id: "intel-hub", label: "模組篩選器", to: "/intel-hub", status: "live" },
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
          { id: "risk", label: "風控中心", to: "/risk", status: "local" },
          { id: "live", label: "實盤閘門", to: "/live", status: "local" },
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
          { id: "settings", label: "作業系統設定", to: "/settings" },
          { id: "logs", label: "系統日誌", to: "/logs" },
        ]}
      />
    </div>
  );
}
