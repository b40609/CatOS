import { useEffect, useState, type FormEvent } from "react";
import { instancesApi } from "@/adapters/strategy-instances-adapter";
import { corePortfolioApi } from "@/adapters/core-portfolio-adapter";
import { EnableDialog, StopDialog } from "@/components/catos/instance-dialogs";
import { describeFlattenResult } from "@/lib/portfolio-text";
import { BUILDER_CODE_NOTICE } from "@/lib/builder-code";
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
  const [action, setAction] = useState<{ sid: string; enable: boolean }>();
  const [confirm, setConfirm] = useState<string | null>(null);
  const [notice, setNotice] = useState<ReturnType<typeof describeFlattenResult>>();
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
  const selected = data?.instances.find(s => s.strategy_id === action?.sid);
  const account = data?.account;
  const names = new Map(data?.instances.map(s => [s.strategy_id, s.label]));
  const stale = failed || portfolio?.error || portfolio?.hydratedFromCache;

  const pending = stale || !account || account.positions.length || account.spot.length ||
    account.pending_orders.length || account.algo_orders.length || data?.attribution.length;

  const reload = () => {
    invalidateInstancesCache();
    portfolio?.reload();
  };

  async function flatten() {
    if (confirm !== "全平模擬盤" || busy) return;
    setBusy(true);
    setNotice(undefined);
    try {
      const result = await corePortfolioApi.demoFlatten(confirm);
      setNotice(describeFlattenResult(result.flatten));
    } catch {
      setNotice({ ok: false, message: "全平結果未確認，請核對 OKX 模擬盤部位及委託，勿重複送單。" });
    } finally {
      setConfirm(null);
      setBusy(false);
      reload();
    }
  }

  async function refresh() {
    setBusy(true);
    setNotice(undefined);
    try {
      await instancesApi.refreshAccount();
      setFailed(false);
      reload();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {connectionError && <p className="text-t2 text-warn" role="alert">{connectionError}</p>}
      {session?.mode === "memory" && !connected && (
        <form method="post" action={sessionUrl} className="grid gap-3 rounded-lg border border-border p-3 text-t2" autoComplete="off" onSubmit={connect}>
          <p>請用自己的 OKX 模擬金鑰，僅開讀取與交易權限。金鑰只留在本機服務記憶體，重啟後須重填。請勿儲存到瀏覽器或貼給代理。</p>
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
      {session?.market_error && <details className="break-words text-t2 text-warn"><summary className="cursor-pointer">歷史行情未就緒 · 可查帳戶，暫不能啟用策略。展開下載步驟</summary>
        <p className="mt-2 select-text">{session.market_error}</p></details>}
      <div className="flex flex-wrap items-center gap-2 text-t2">
        <strong>{session?.mode === "file" ? "指定金鑰檔" : connected ? "已連線 · UID 末碼 " + session?.uid_suffix : "尚未連線"}</strong>
        <span className="mr-auto">{account ? "帳戶快照 " + account.ts : "尚未取得帳戶快照"}</span>
        <button className={actionStyle} disabled={busy || !connected} onClick={() => void refresh()}>重新核對帳戶</button>
      </div>
      {stale && <p role="alert" className="text-t2 text-warn">尚未核實最新狀態，舊快照僅供參考。請檢查連線後重新核對。</p>}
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
            const enable = s.state === "stopped" && !kept;
            const state = kept ? "停止 · 留倉" : s.pending_run ? "待執行" : s.state === "running" ? "運行中" : s.state === "paused" ? "暫停" : "已停止";
            return [s.label, state, s.alloc_pct + "%", s.multiplier + "×", s.pnl_usdt,
              <button className={actionStyle} disabled={busy || (kept && !connected) || (enable && (!connected || !!session?.market_error || !!stale || !account || s.pending_run || !!Object.keys(s.last_qty).length))}
                onClick={() => { setNotice(undefined); setConfirm(null); setAction({ sid: s.strategy_id, enable }); }}>{enable ? "啟用" : kept ? "平倉" : "停止"}</button>];
          })}
          empty="尚無策略資料" />}
        {tab === "持倉對帳" && <>
          <p className="text-t2 text-muted-foreground">以幣為單位，負數為空。各策略可互相抵銷。差額為快照部位減去策略合計，缺報時需另查。</p>
          <PortfolioTable columns={["商品", "策略虛擬數量", "OKX 快照", "差額"]}
            rows={data.attribution.map(r => [r.inst_id, r.shares.map(s => (names.get(s.strategy_id) ?? s.strategy_id) + " " + s.qty).join(" ／ ") || "—",
              r.position ? r.qty : "未回報", r.position ? (/^0(?:\.0+)?(?:E-?\d+)?$/.test(r.other_qty) ? "0" : r.other_qty) : "待核對"])}
            empty={account ? "這份快照沒有部位明細，請另核對委託及成交。" : "尚未取得帳戶，無法核對部位。"} />
        </>}
        {tab === "近期委託" && <RecentOrders orders={data.recent_orders} />}
        {selected && (action?.enable
          ? <EnableDialog instance={selected} usedPct={data.alloc_used_pct} open onOpenChange={() => setAction(undefined)} onDone={reload} />
          : <StopDialog instance={selected} open onOpenChange={() => setAction(undefined)} onDone={reload} />)}
      </>}
      {notice && <p role="status" className="text-t2">上次全平結果 · {notice.ok && pending
        ? "平倉待確認，請重新核對帳戶、部位與委託。"
        : notice.message}</p>}
      {confirm === null
        ? <button disabled={busy || !connected} className={actionStyle + " justify-self-end text-down"} onClick={() => setConfirm("")}>組合全平</button>
        : <div className="flex flex-wrap gap-2 text-t2">
            <p className="w-full text-warn">只處理本組合的委託及部位，保留外部倉位。全平不會停止策略，運行中策略可能再開倉。請輸入「全平模擬盤」。</p>
            <p className="w-full text-muted-foreground">{BUILDER_CODE_NOTICE}</p>
            <input aria-label="全平模擬盤確認字" className="min-w-0 rounded border border-border bg-transparent px-2" value={confirm} onChange={e => setConfirm(e.target.value)} />
            <button className={actionStyle} disabled={busy} onClick={() => setConfirm(null)}>取消</button>
            <button className={actionStyle + " text-down"} disabled={busy || confirm !== "全平模擬盤"} onClick={() => void flatten()}>確認全平模擬盤</button>
          </div>}
    </>
  );
}
