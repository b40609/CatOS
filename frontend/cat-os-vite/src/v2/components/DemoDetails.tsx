import { useEffect, useState, type FormEvent } from "react";
import { instancesApi } from "@/adapters/strategy-instances-adapter";
import { StopDialog } from "@/components/catos/instance-dialogs";
import { invalidateInstancesCache } from "@/state/instancesStore";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { actionStyle, PortfolioTable, RecentOrders } from "./PortfolioTable";

type Connection = { mode: "memory" | "file"; connected: boolean; uid_suffix: string; market_error: string | null };
const sessionUrl = "/api/portfolio/demo/session";

export default function DemoDetails() {
  const portfolio = usePortfolioDashboard();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [tab, setTab] = useState("策略分配");
  const [action, setAction] = useState<string>();

  const [session, setSession] = useState<Connection>();
  const [connectionError, setConnectionError] = useState("");
  const connected = session?.mode === "file" || !!session?.connected;
  useEffect(() => {
    const ctrl = new AbortController();
    fetch(sessionUrl, { signal: ctrl.signal, cache: "no-store" }).then(async res => {
      if (!res.ok) throw new Error();
      const info = await res.json();
      if (!ctrl.signal.aborted) setSession(info);
    }).catch(() => {
      if (!ctrl.signal.aborted) setConnectionError("無法讀取連線狀態，請確認服務版本後重新開啟。");
    });
    return () => ctrl.abort();
  }, []);

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = JSON.stringify(Object.fromEntries(new FormData(form)));
    form.reset();
    setBusy(true);
    setConnectionError("");
    try {
      const response = await fetch(sessionUrl, {
        method: "POST", headers: { "Content-Type": "application/json" }, body,
        cache: "no-store", redirect: "error", credentials: "omit",
      });
      const result = await response.json();
      if (!response.ok) {
        setConnectionError(typeof result.detail === "string" ? result.detail : "連線未確認");
        return;
      }
      setSession(result);
      setTab("持倉對帳");
      await refresh();
    } catch {
      setConnectionError("連線未確認，請重新開啟查看狀態。");
    } finally {
      setBusy(false);
    }
  }
  const data = portfolio?.data;
  const selected = data?.instances.find(s => s.strategy_id === action);

  const names = new Map(data?.instances.map(s => [s.strategy_id, s.label]));
  const stale = failed || portfolio?.error || portfolio?.hydratedFromCache;
  const account = connected && !stale ? data?.account : null;

  const reload = () => {
    invalidateInstancesCache();
    portfolio?.reload();
  };

  async function refresh() {
    setBusy(true);
    try {
      await instancesApi.refreshAccount();
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      reload();
      setBusy(false);
    }
  }

  return (
    <>
      {connectionError && <p className="text-t2 text-warn" role="alert">{connectionError}</p>}
      {session?.mode === "memory" && !connected && (
        <form method="post" action={sessionUrl} className="grid gap-3 rounded-lg border border-border p-3 text-t2" autoComplete="off" onSubmit={connect}>
          <p>請用自己的 OKX 模擬金鑰，建議只開讀取權限。金鑰只留在本機服務記憶體，重啟後須重填。請勿儲存到瀏覽器或貼給代理。</p>
          <div className="grid gap-2 sm:grid-cols-3">
            {[["api_key", "API Key"], ["secret", "Secret Key"], ["passphrase", "Passphrase"]].map(([name, label]) =>
              <label key={name} className="grid min-w-0 gap-1 text-muted-foreground">{label}
                <input required type="password" autoComplete="new-password" spellCheck={false} name={name} maxLength={512}
                  className="min-w-0 rounded-md border border-border bg-background px-2 py-1.5 text-foreground focus:border-primary" />
              </label>)}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <p className="mr-auto text-muted-foreground">首次驗證後綁定帳戶。重連會恢復既有運行中策略的排程，可能送出模擬委託。</p>
            <button type="submit" disabled={busy} className={actionStyle + " bg-primary text-primary-foreground hover:bg-primary/90"}>連線模擬帳戶</button>
          </div>
        </form>
      )}
      <div className="flex flex-wrap items-center gap-2 text-t2">
        <strong>{session?.mode === "file" ? "指定金鑰檔" : connected ? "已連線 · UID 末碼 " + session?.uid_suffix : "尚未連線"}</strong>
        <span className="mr-auto">{account ? "帳戶快照 " + account.ts : "持倉未知"}</span>
        <button className={actionStyle} disabled={busy || !connected} onClick={() => void refresh()}>重新核對帳戶</button>
      </div>
      {stale && <p role="alert" className="text-t2 text-warn">持倉未知。請檢查連線後重新核對。</p>}
      {data && <>
        <div className="flex flex-wrap gap-x-5 gap-y-2 rounded-lg bg-secondary/50 p-3 text-t2 tabular-nums">
          <span>權益 {account?.equity_usdt ?? "未取得"} USDT</span>
          <span>累計手續費 {data.fees_total_usdt ?? "—"}</span>
          <span>已對帳資金費 {data.funding_total_usdt ?? "—"}</span>
          <span>掛單 / 保護單 {account ? account.pending_orders.length + " / " + account.algo_orders.length : "未取得"}</span>
        </div>
        <div className="flex gap-4 text-t2">
          {["策略分配", "持倉對帳", "近期委託"].map(name =>
            <button key={name} aria-pressed={tab === name} className="border-b-2 border-transparent pb-1 text-muted-foreground aria-pressed:border-primary aria-pressed:text-foreground" onClick={() => setTab(name)}>{name}</button>)}
        </div>
        {tab === "策略分配" && <PortfolioTable columns={["策略", "狀態", "配置", "倍率", "虛擬損益 USDT", "操作"]}
          rows={data.instances.map(s => {
            const kept = s.state === "stopped" && s.stop_mode === "keep" && Object.keys(s.last_qty).length > 0;
            const state = kept ? "停止 · 留倉" : s.pending_run ? "待執行" : s.state === "running" ? "運行中" : s.state === "paused" ? "暫停" : "已停止";
            return [s.label, state, s.alloc_pct + "%", s.multiplier + "×", s.pnl_usdt,
              s.state === "stopped" ? "—" : <button className={actionStyle} disabled={busy}
                onClick={() => setAction(s.strategy_id)}>停止</button>];
          })}
          empty="尚無策略資料" />}
        {tab === "持倉對帳" && <>
          <p className="text-t2 text-muted-foreground">以幣為單位，負數為空。各策略可互相抵銷。差額為快照部位減去策略合計，缺報時需另查。</p>
          <PortfolioTable columns={["商品", "策略虛擬數量", "OKX 快照", "差額"]}
            rows={account ? data.attribution.map(r => [r.inst_id, r.shares.map(s => (names.get(s.strategy_id) ?? s.strategy_id) + " " + s.qty).join(" ／ ") || "—",
              r.position ? r.qty : "未知", r.position ? (/^0(?:\.0+)?(?:E-?\d+)?$/.test(r.other_qty) ? "0" : r.other_qty) : "待核對"]) : []}
            empty={account ? "持倉未知，快照沒有部位明細。" : "持倉未知，請重新核對帳戶。"} />
        </>}
        {tab === "近期委託" && <RecentOrders orders={data.recent_orders} />}
        {selected && <StopDialog instance={selected} open onOpenChange={() => setAction(undefined)} onDone={reload} />}
      </>}
      <p className="text-t2 text-muted-foreground">停止機器人會保留持倉和掛單，平倉請回 OKX 模擬盤操作。</p>
    </>
  );
}
