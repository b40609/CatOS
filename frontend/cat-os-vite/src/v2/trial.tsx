import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import "./v2.css";
import "../styles/scrollbar.css";
import { applyV2ThemeToDom, useV2ThemeStore } from "./store/v2ThemeStore";
import { actionStyle, PortfolioTable } from "./components/PortfolioTable";

type View = {
  offline: boolean; connected: boolean; suffix: string;
  locked?: string; active?: boolean; fault?: boolean;
  positions?: string[][] | null;
  bots?: {id: string; state: string; keep: boolean; ok: boolean}[];
};

function Viewer() {
  const [view, setView] = useState<View>();
  const [busy, setBusy] = useState(true);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  async function start(id: string) {
    if (!confirm("準備核心日線策略？將下載並驗證 390 天 OKX 公開行情（10 個永續與 3 個現貨的 4 小時 K 線、永續資金費）。完成後還要確認才會送出模擬委託。")) return;
    setBusy(true);
    setProgress("正在檢查已存行情並下載缺少的資料，首次需幾分鐘。可在 CatOS 黑色視窗查看 13 個商品的進度。");
    setError("");
    try {
      const r = await fetch("/api/portfolio/prepare", {
        method: "POST", headers: {"X-CatOS-Demo": "confirm"}, redirect: "error",
      });
      if (!r.ok) {
        const data = await r.json();
        setError(typeof data.detail === "string" ? data.detail : "行情尚未就緒，未啟動。");
        return;
      }
      if (!confirm("啟動核心日線策略？將立即在專用 OKX 模擬盤調倉，使用 10% 資金、策略 1 倍、全倉合約設定 3 倍。日損 10% 停新增、15% 觸發全平。停止策略會留倉。")) return;
      setProgress("核對帳戶並執行首次調倉…");
      await refresh("instances/" + id + "/start", JSON.stringify({alloc_pct:"10", multiplier:"1"}));
    } catch {
      setError("準備行情失敗，未啟動。請確認 CatOS 黑色視窗仍開著，再按「啟動機器人」重試。");
    } finally {
      setProgress("");
      setBusy(false);
    }
  }

  async function refresh(path?: string, body?: string) {
    setBusy(true);
    setError("");
    try {
      if (path) {
        const response = await fetch("/api/portfolio/" + path, {
          method: "POST", headers: {"Content-Type": "application/json", "X-CatOS-Demo":"confirm"}, body,
          cache: "no-store", redirect: "error", credentials: "omit",
        });
        const result = await response.json();
        if (!response.ok || result.ok === false) {
          setError(typeof result.detail === "string" ? result.detail : "操作未確認");
        }
      }
      const response = await fetch("/viewer", {cache: "no-store"});
      if (!response.ok) throw new Error();
      setView(await response.json());
    } catch {
      setView(undefined);
      setError("無法確認操作結果或持倉，請重新核對。");
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => { void refresh(); }, []);
  useEffect(() => {
    if (busy || !view?.connected || (!view.active && !view.positions?.length && !view.locked)) return;
    const timer = window.setTimeout(() => void refresh(), 30000);
    return () => window.clearTimeout(timer);
  }, [busy, view]);
  function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = JSON.stringify(Object.fromEntries(new FormData(form)));
    form.reset();
    void refresh("demo/session", body);
  }
  return <main className="mx-auto grid max-w-4xl gap-3 p-4 sm:p-6">
    <strong>CatOS · OKX 模擬盤 {view?.offline && "（離線測試，全部為假資料）"}</strong>
    {error && <p className="text-t2 text-warn" role="alert">{error}</p>}
    {view && !view.connected && (
<form method="post" action="/api/portfolio/demo/session" className="grid gap-3 rounded-lg border border-border p-3 text-t2" autoComplete="off" onSubmit={connect}>
          <p>請使用專用 OKX 模擬子帳戶。查持倉只需讀取，啟動策略另需交易權限，請勿開提幣。金鑰只留在本機服務記憶體，重啟後須重填。請勿儲存到瀏覽器或貼給代理。</p>
          <div className="grid gap-2 sm:grid-cols-3">
            {[["api_key", "API Key"], ["secret", "Secret Key"], ["passphrase", "Passphrase"]].map(([name, label]) =>
              <label key={name} className="grid min-w-0 gap-1 text-muted-foreground">{label}
                <input required type="password" autoComplete="new-password" spellCheck={false} name={name} maxLength={512}
                  className="min-w-0 rounded-md border border-border bg-background px-2 py-1.5 text-foreground focus:border-primary" />
              </label>)}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <p className="mr-auto text-muted-foreground">僅限單幣種保證金、單向持倉。重連後恢復留倉監控，可能減倉。新增部位須重新啟動。</p>
            <button type="submit" disabled={busy} className={actionStyle + " bg-primary text-primary-foreground hover:bg-primary/90"}>連線模擬帳戶</button>
          </div>
        </form>
    )}
    {busy && <p role="status">{progress || "核對中…"}</p>}
    {view?.connected && <>
      <div className="flex flex-wrap items-center gap-2 text-t2">
        <strong className="mr-auto">已連線 · UID 末碼 {view.suffix} · 永續合約持倉</strong>
        <button className={actionStyle} disabled={busy} onClick={() => void refresh()}>重新核對帳戶</button>
      </div>
      {!busy && <PortfolioTable columns={["商品", "持倉張數（負數為空）", "平均開倉價"]}
        rows={view.positions ?? []} empty={view.positions ? "目前沒有永續合約持倉" : "持倉未知，請重新核對帳戶。"} />}
      <strong>本機機器人</strong>
      <p className="text-t2 text-muted-foreground">日損 10% 停新增、15% 觸發全平，收租關閉。停止留倉，風控仍可能減倉。關閉服務後停止監控。模擬委託附維護者分潤碼。</p>
      <PortfolioTable columns={["策略", "狀態", "操作"]} rows={(view.bots ?? []).map(b =>
        ["核心日線 · 10% · 1×", b.state === "stopped" ? (b.keep ? "已停止 · 留倉" : "尚未啟動") + (view.locked ? " · " + view.locked : "")
            : view.locked || (!view.active ? "未恢復 · 請先停止" : view.fault || !b.ok ? "執行異常 · 請核對" : "運行中"),
          b.state === "stopped" ? <button className={actionStyle} disabled={busy || !!view.locked || !view.positions}
            onClick={() => void start(b.id)}>啟動機器人</button> : <button className={actionStyle} disabled={busy} onClick={() => {
            if (confirm("停止 " + b.id + "？持倉和掛單都會保留。"))
              void refresh("instances/" + b.id + "/stop", JSON.stringify({mode:"keep"}));
          }}>停機器人</button>])} empty="此安裝沒有運行中的機器人。" />
    </>}
    {!view && !busy && <button className={actionStyle} onClick={() => void refresh()}>重新核對</button>}
  </main>;
}

applyV2ThemeToDom(useV2ThemeStore.getState().config);
createRoot(document.getElementById("root")!).render(<Viewer />);
