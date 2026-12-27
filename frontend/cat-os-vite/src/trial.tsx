import { lazy, Suspense, useEffect, useState, type ComponentType } from "react";
import { createRoot } from "react-dom/client";
import { Toaster } from "sonner";
import { ChartNoAxesCombined, ChevronRight, Pause, Play, RotateCcw } from "lucide-react";
import { RouterProvider, useRouter } from "./lib/router";
import { applyV2ThemeToDom, useV2ThemeStore } from "./v2/store/v2ThemeStore";
import "./v2/v2.css";
import "./styles/scrollbar.css";
import "./trial.css";

const pages: Record<string, ComponentType> = {
  "/demo": lazy(() => import("./v2/components/DemoTrial").then(m => ({default: m.DemoTrial}))),
  "/intel-hub": lazy(() => import("./pages/radar").then(m => ({default: m.Route.component}))),
  "/radar": lazy(() => import("./pages/radar").then(m => ({default: m.Route.component}))),
  "/pro-chart": lazy(() => import("./pages/pro-chart").then(m => ({default: m.Route.component}))),
  "/backtest": lazy(() => import("./pages/backtest").then(m => ({default: m.Route.component}))),
  "/optimization": lazy(() => import("./pages/optimization").then(m => ({default: m.Route.component}))),
  "/validation": lazy(() => import("./pages/validation").then(m => ({default: m.Route.component}))),
  "/research-lab": lazy(() => import("./pages/research-lab").then(m => ({default: m.Route.component}))),
  "/ai-lab": lazy(() => import("./pages/ai-lab").then(m => ({default: m.Route.component}))),
};
const nav = [["/", "本機虛擬帳戶"], ["/demo", "OKX 模擬盤"], ["/radar", "市場雷達"], ["/pro-chart", "公開行情"],
  ["/backtest", "歷史回測"], ["/optimization", "參數優化"], ["/validation", "滾動驗證"], ["/research-lab", "研究工具"]];

type Row = Record<string, string>;
type Account = {
  game: string; daily_locked: boolean; step_count: number; complete: boolean; as_of_utc: string;
  sample: {version: string; sha256: string};
  stop: {stopped: boolean; stop_id: string | null};
  account: {total_equity_usdt: string; total_pnl_usdt: string; total_pnl_pct: string; killed: boolean; disaster_latched: boolean};
  equity_curve: {total_equity: number}[];
  strategies: (Row & {enabled: boolean})[]; positions: Row[]; fills: Row[]; fundings: Row[];
};

function Curve({data}: {data: number[]}) {
  const min = Math.min(...data) - 0.25, max = Math.max(...data) + 0.25;
  const y = (v: number) => 102 - (v - min) * 94 / (max - min);
  const points = data.map((v,i) => [i * 600 / 31, y(v)].join(",")).join(" ");
  return <svg viewBox="-5 0 610 110" preserveAspectRatio="none" className="trial-curve" role="img" aria-label="帳戶權益曲線">
    <path stroke="var(--v2-muted)" strokeDasharray="4 5" d={`M0 ${y(1000)} H600`} />
    <polyline fill="none" stroke="currentColor" strokeWidth="2" points={points} />
    <circle fill="currentColor" cx={(data.length - 1) * 600 / 31} cy={y(data[data.length - 1])} r="4" />
  </svg>;
}

const details = {
  positions: ["持倉", {inst_id:"商品", exchange_qty:"淨數量", mark_px:"估值價格", exchange_notional_usdt:"部位價值"}],
  fills: ["成交", {inst_id:"商品", side:"方向", qty:"數量", price:"成交價格", fee_usdt:"手續費"}],
  fundings: ["資金費", {as_of_date:"日期", inst_id:"商品", rate:"費率", amount_usdt:"金額"}],
} as const;

function Paper() {
  const [data, set] = useState<Account>();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [tab, select] = useState<keyof typeof details>("positions");
  const [resume, ask] = useState<string | null>(null);
  async function load(action = "", params = {}) {
    wait(true);
    fail("");
    try {
      const response = await fetch("/api/paper" + (action ? "/" + action : ""), action ? {
        method: "POST", headers: {"Content-Type":"application/json"},
        body: JSON.stringify({game: data?.game, ...params})
      } : {});
      const value = await response.json();
      if (!response.ok) throw new Error(value.detail || "操作失敗，請重新整理");
      set(value);
    } catch (e) {
      fail(e instanceof Error ? e.message : "操作失敗，請重新整理");
    } finally {
      wait(false);
    }
  }
  useEffect(() => { void load(); }, []);
  if (error) return <div className="trial-panel" role="alert">操作失敗 · {error} <button onClick={() => load()}>重新讀取帳戶</button></div>;
  if (!data) return <p>讀取模擬帳戶中…</p>;
  const a = data.account;
  const ended = data.complete || a.killed;
  const stopped = data.stop.stopped;
  const status = stopped ? "已停止，持倉保留" : data.daily_locked ? "日損保護中" : a.killed ? "本局已全平" : data.complete ? "樣本已完成" : "手動推進";
  const [name, columns] = details[tab];
  const rows = data[tab].filter(r => tab !== "positions" || Number(r.exchange_qty) !== 0);
  return <div className="trial-paper">
    <section className="trial-panel">
      <div className="trial-line"><h1>本機模擬帳戶 <span>合成行情</span></h1><strong>{status}</strong></div>
      <div className="trial-hero">
        <div><small>帳戶權益 · USDT</small>
          <div className="trial-value">{Number(a.total_equity_usdt).toLocaleString("en-US", {minimumFractionDigits:2})}</div>
          <small>累計損益　<b className={Number(a.total_pnl_usdt) < 0 ? "text-down" : "text-up"}>{a.total_pnl_usdt} USDT　{a.total_pnl_pct}%</b></small>
        </div>
        <div><Curve data={data.equity_curve.map(p => p.total_equity)} />
          <div className="trial-line"><small>起始 1,000 USDT</small><small>第 {data.step_count} / 31 天　{data.step_count ? data.as_of_utc : "尚未開始"}</small></div>
        </div>
      </div>
      {data.daily_locked && <p role="alert">已觸發日損保護。確認全平後，台北時間隔日可再嘗試推進。</p>}
      <div className="trial-line">
        <div className="trial-actions">
          {stopped ? <button disabled={busy} onClick={() => ask(data.stop.stop_id)}><Play size={15}/>解除停止</button> :
            ended ? <button className="primary" disabled={busy} onClick={() => load("new")}><RotateCcw size={15}/>保留結果，重新開一局</button> : <>
              <button className="primary" disabled={busy || data.daily_locked} onClick={() => load("step")}>模擬下一天<ChevronRight size={16}/></button>
              <button disabled={busy} onClick={() => load("stop")}><Pause size={15}/>停止</button>
              {data.step_count > 0 && <button disabled={busy} onClick={() => {
                if (window.confirm("以合成價格平掉本局所有持倉並結束本局？")) void load("flatten", {confirm:"本機全平"});
              }}>本機全平</button>}
            </>}
        </div>
        <small>每按一次推進一天，關閉後保留進度。全程不會向交易所下單。</small>
      </div>
      {resume && <form onSubmit={e => {
        e.preventDefault();
        const inputs = new FormData(e.currentTarget);
        void load("resume", {reason:inputs.get("reason"), confirm:inputs.get("confirm"), stop_id:resume, request_id:crypto.randomUUID()});
        ask(null);
      }} className="trial-actions">
        <input name="reason" required placeholder="解除原因" aria-label="解除原因"/>
        <input name="confirm" required placeholder="輸入「解除停止」" aria-label="確認字"/>
        <button type="submit">確認解除</button><button type="button" onClick={() => ask(null)}>取消</button>
      </form>}
    </section>
    <section className="trial-panel">
      <div className="trial-line"><h2>四大策略</h2>
        {!data.step_count && !stopped && !ended && <label className="flex gap-2 items-center">
          <input type="checkbox" checked={!!data.strategies.find(s => s.strategy_id === "carry_3_spot_swap")?.enabled}
            disabled={busy} onChange={e => load("carry", {enabled:e.target.checked})}/>
          加入三幣資金費策略（現貨配置 10%）
        </label>}
        <small>金額單位 USDT</small></div>
      <div className="overflow-x-auto"><table><thead><tr>{["策略","持倉數","已實現","未實現","手續費","資金費","淨損益"].map(n => <th key={n}>{n}</th>)}</tr></thead>
        <tbody>{data.strategies.map(s => <tr key={s.strategy_id}><td>{s.label} {!s.enabled && <small>未啟用</small>}</td>
          {["open_legs","realized_pnl_usdt","unrealized_pnl_usdt","fees_paid_usdt","funding_pnl_usdt","net_pnl_usdt"].map(k => <td key={k}>{s[k]}</td>)}
        </tr>)}</tbody></table></div>
    </section>
    <section className="trial-panel">
      <div className="trial-line"><div className="trial-actions">{(Object.keys(details) as (keyof typeof details)[]).map(k =>
        <button key={k} aria-pressed={k === tab} onClick={() => select(k)}>{details[k][0]}</button>)}</div>{tab !== "positions" && <small>最近 60 筆</small>}</div>
      {rows.length ? <div className="overflow-x-auto"><table><thead><tr>{Object.values(columns).map(n => <th key={n}>{n}</th>)}</tr></thead>
        <tbody>{rows.map((r,i) => <tr key={i}>{Object.keys(columns).map(k => <td key={k}>{k === "side" ? (r[k] === "buy" ? "買入" : "賣出") : r[k]}</td>)}</tr>)}</tbody>
      </table></div> : <p className="text-muted-foreground py-4">目前沒有{name}紀錄</p>}
    </section>
    <details><summary>固定合成樣本 · {data.sample.version}　內容指紋</summary><code className="break-all">SHA-256 {data.sample.sha256}</code></details>
  </div>;
}

function Workspace() {
  const {path} = useRouter();
  const Page = Object.hasOwn(pages, path) ? pages[path] : Paper;
  return <div className="trial">
    <nav><strong><ChartNoAxesCombined size={20}/>CatOS</strong>
      {nav.map(([to,label]) => <a key={to} href={"#"+to} aria-current={path === to ? "page" : undefined}>{label}</a>)}
    </nav>
    <main className="v2-legacy-host"><Suspense fallback="載入中…"><Page/></Suspense></main>
  </div>;
}

applyV2ThemeToDom(useV2ThemeStore.getState().config);
createRoot(document.getElementById("root")!).render(<RouterProvider><Workspace/><Toaster theme="dark"/></RouterProvider>);
