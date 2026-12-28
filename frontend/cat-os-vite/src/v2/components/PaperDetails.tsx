import { useEffect, useState } from "react";
import { corePortfolioApi as api, type CorePortfolioOverview, type PortfolioTradingResponse } from "@/adapters/core-portfolio-adapter";
import { actionStyle, PortfolioTable, RecentOrders } from "./PortfolioTable";

export default function PaperDetails() {
  const [data, setData] = useState<{ overview: CorePortfolioOverview; trading: PortfolioTradingResponse }>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [tab, setTab] = useState("策略損益");

  async function load(step: boolean, signal?: AbortSignal) {
    setBusy(true);
    setMessage("");
    let note = "";
    try {
      const result = step ? await api.paperStep(1) : null;
      note = String(result?.step.message ?? "");
      const overview = result?.overview ?? await api.overview(signal);
      const trading = await api.trading(signal);
      if (signal?.aborted) return;
      if (overview.as_of_utc !== trading.as_of_utc) throw new Error("兩份快照時間不同，請重新讀取。");
      setData({ overview, trading });
      setMessage(note);
    } catch (error) {
      if (signal?.aborted) return;
      setData(undefined);
      setMessage([note, error instanceof Error ? error.message : "讀取失敗", step && "請先重新讀取，確認進度。"].filter(Boolean).join(" "));
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  }
  useEffect(() => {
    const ctrl = new AbortController();
    void load(false, ctrl.signal);
    return () => ctrl.abort();
  }, []);

  const o = data?.overview;
  const a = o?.account;
  const t = data?.trading;
  return (
    <>
      {message && <p role="alert" className="text-t2 text-warn">{message}</p>}
      <div className="flex flex-wrap items-center gap-2 text-t2">
        <span className="mr-auto">{o && `${o.data_source_label} · ${o.as_of_utc} · 已推進 ${o.step_count} 日`}</span>
        <button className={actionStyle} disabled={busy} onClick={() => void load(false)}>重新讀取</button>
        <button className={actionStyle + " bg-primary text-primary-foreground hover:bg-primary/90"}
          disabled={busy || !o?.can_step_forward || a?.killed || a?.external_kill_switch_engaged}
          onClick={() => void load(true)}>模擬下一天</button>
      </div>
      {o && a && t && <>
        <div className="flex flex-wrap gap-x-6 gap-y-2 rounded-lg bg-secondary/50 p-3 text-t2 tabular-nums">
          <span>權益 <strong>{a.total_equity_usdt}</strong> USDT</span>
          <span>累計損益 {a.total_pnl_usdt}</span>
          <span>當日損益 {a.day_pnl_usdt}</span>
          <span>{t.reconcile.reconciled ? "本機對帳一致" : "對帳差異待查"}</span>
        </div>
        <p className="text-t2 text-muted-foreground">
          {a.external_kill_switch_engaged || a.killed ? "已停止" : a.disaster_latched ? "日損鎖定" : a.pause_new_entries ? "暫停新增" : o.can_step_forward ? "手動推進" : "已到行情末日"}
          {" · "}{o.strategies.filter(s => s.enabled).length} 個策略已開啟 · 金額單位 USDT
        </p>
        <div className="flex gap-4 text-t2">
          {["策略損益", "持倉對帳", "近期委託", "事件"].map(name =>
            <button key={name} aria-pressed={tab === name} className="border-b-2 border-transparent pb-1 text-muted-foreground aria-pressed:border-primary aria-pressed:text-foreground" onClick={() => setTab(name)}>{name}</button>)}
        </div>
        {tab === "策略損益" && <PortfolioTable columns={["策略", "持倉數", "已實現", "未實現", "手續費", "資金費", "淨損益"]}
          rows={o.strategies.map(s => [s.label + (s.enabled ? "" : " · 關閉"), s.open_legs, s.realized_pnl_usdt, s.unrealized_pnl_usdt, s.fees_paid_usdt, s.funding_pnl_usdt, s.net_pnl_usdt])}
          empty="尚無策略" />}
        {tab === "持倉對帳" && <PortfolioTable columns={["商品", "策略分配（幣）", "虛擬合計", "本機部位", "差額"]}
          rows={t.reconcile_rows.map(r => [r.inst_id, r.virtual_legs.map(l => l.label + " " + l.qty).join(" ／ "), r.virtual_sum_qty, r.exchange_qty, r.drift_qty])}
          empty="尚無持倉明細" />}
        {tab === "近期委託" && <RecentOrders orders={t.orders} />}
        {tab === "事件" && <PortfolioTable columns={["時間 UTC", "事件"]} rows={o.recent_events.map(e => [e.ts_utc, e.title])} empty="尚無事件" />}
      </>}
    </>
  );
}
