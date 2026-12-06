import { createFileRoute, Link } from "@tanstack/react-router";
import { AppShell, PageHead, Panel } from "@/components/catos/shell";
import { QuantLabSubNav } from "@/components/catos/section-subnav";

export const Route = createFileRoute("/review")({
  head: () => ({
    meta: [
      { title: "策略覆盤 · catOS Quant Terminal" },
      { name: "description", content: "catOS 策略覆盤：跨策略績效歸因與月度收益報表（尚未開放）。" },
      { property: "og:title", content: "策略覆盤 · catOS Quant Terminal" },
      { property: "og:description", content: "Strategy performance review (not enabled yet)." },
    ],
  }),
  component: StrategyReviewPage,
});

// 跨策略歸因覆盤報表尚未接上；不顯示任何示範數字，指向已有真實資料的頁面
const WHERE_TO_LOOK = [
  { to: "/", label: "系統總覽", desc: "OKX 模擬盤組合權益、策略實例持倉與每日調倉紀錄" },
  { to: "/demo-bot", label: "OKX 模擬盤 Bot", desc: "單幣模擬盤 Bot 的運行狀態、價位梯與成交事件" },
  { to: "/backtest", label: "回測", desc: "研究 HTTP 回測的權益、水下回撤與往返績效" },
  { to: "/bots", label: "本機模擬實例", desc: "本機合成 run 的狀態、部位、成交與風控投影" },
  { to: "/risk", label: "風控中心", desc: "R1 風控期間基準、鎖存狀態與曝險預算" },
];

function StrategyReviewPage() {
  return (
    <AppShell>
      <QuantLabSubNav active="review" />
      <PageHead
        code="review // performance"
        title="策略覆盤"
        desc="跨策略績效歸因、回撤修復週期與月度收益報表"
        right={
          <span className="rounded border border-warn/30 bg-warn/10 px-2 py-0.5 font-mono text-t2 font-semibold text-warn">
            尚未開放
          </span>
        }
      />

      <Panel title="歸因覆盤報表尚未開放">
        <p className="text-xs leading-relaxed text-muted-foreground">
          此處將彙整模擬盤與未來實盤的跨策略歸因、回撤修復週期與月度收益報表；目前報表尚未啟用，本頁不顯示示範數字。既有的即時模擬盤與回測紀錄請至下列頁面檢視：
        </p>
        <ul className="mt-3 space-y-1.5 font-mono text-xs">
          {WHERE_TO_LOOK.map((item) => (
            <li key={item.to} className="flex items-baseline gap-2">
              <Link to={item.to} className="font-semibold text-primary hover:underline">
                {item.label}
              </Link>
              <span className="text-muted-foreground">{item.desc}</span>
            </li>
          ))}
        </ul>
      </Panel>
    </AppShell>
  );
}
