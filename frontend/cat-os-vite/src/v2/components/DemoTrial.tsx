import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw, Square, Play } from "lucide-react";

type Demo = {
  status: "new" | "legacy" | "stopped" | "running";
  connected: boolean; version: string; uid: string; error?: string; updated?: string;
  equity?: string; period?: string; basis?: {time:number}; day?:number;
  preview?: {sym:string; qty:string; usdt:string} | null;
  testing: boolean; probe: string[];
  exits: {sym:string; qty:string; reason:string}[];
  checks: {sym:string; cid:string; oid:string|null; reason:string}[];
  complete: boolean; pending: boolean; closing: boolean; soft: boolean; hard: boolean;
  strategies: {id:string; name:string; enabled:boolean; pnl:string|null}[];
  rows: {sym:string; legs:string[]; raw:string; rounding:string; target:string; actual:string|null; gap:string|null}[];
  fills: Record<string,string>[];
};

const time = (value:string|number) => new Date(value).toLocaleString("zh-TW", {hour12:false});

export function DemoTrial() {
  const [data, set] = useState<Demo>();
  const [error, fail] = useState("");
  const [busy, wait] = useState("");
  const seq = useRef(0);
  const load = useCallback(async (action = "", params = {}) => {
    const id = ++seq.current;
    if (action) wait(action);
    try {
      const r = await fetch("/api/demo" + (action ? "/" + action : ""), action ? {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(params)
      } : {cache:"no-store"});
      const v = await r.json();
      if (id !== seq.current) return;
      if (!r.ok) throw new Error(v.detail || "無法讀取帳戶");
      set(v);
      fail("");
    } catch (e) {
      if (id === seq.current) {
        set(undefined);
        fail((e instanceof Error ? e.message : "連線中斷") + "。停止狀態未知，請重新讀取，並至 OKX 核對。");
      }
    } finally {
      if (id === seq.current) wait("");
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (busy || !data) return;
    const timer = window.setTimeout(() => void load(), 3000);
    return () => clearTimeout(timer);
  }, [data, busy, load]);
  const running = data?.status === "running";
  const enabled = data?.strategies?.filter(s => s.enabled).length ?? 0;
  const confirm = (action:string, word:string, note:string, strategy?:string) => {
    if (window.prompt(note + "\n請輸入「" + word + "」確認") === word) {
      void load(action, {version:data?.version, uid:data?.uid, confirm:word, strategy});
    }
  };
  return <div className="trial-paper">
    <section className="trial-panel">
      <div className="trial-line">
        <h1>OKX 模擬盤 <span>專用模擬帳戶 · 單向永續合約</span></h1>
        <strong>{error ? "狀態未知" : !data ? "讀取中…" : !data.connected ? "未連線" :
          data.complete ? <span style={{color:"#37d795"}}>全平完成</span> :
          running && data.testing ? "最小一筆核對中" : data.closing ? (running ? "正在全平" : "全平未完成") :
          !enabled ? "策略已全部停用" :
          !running ? "已停止下單 · 可能留倉" : enabled === 3 ? "三策略組合運行中" : enabled + " 個策略運行中"}</strong>
      </div>
      <p><strong>下單門檻 · 帳戶權益至少 100 USDT</strong>（只減倉不受限）</p>
      <small>達到門檻後，仍須符合合約最低張數、保證金和風控限制。連線前請同步電腦日期和時間。</small>
      <details open={!!data?.soft || !!data?.error}>
        <summary>日損與鎖定後如何重新開始（試用版無解鎖功能）</summary>
        <p>虧損達 5% 只允許減倉，達 10% 禁止重啟，運行中會嘗試全平。停止期間仍檢查日損，但不自動平倉。回升、換日或重啟都不解鎖。</p>
        <p>結果未知先按「重新核對」。遇到長期待查或日損鎖，請停止並到 OKX 核對委託及部位。確認沒有掛單和持倉後，保留原帳本，改用全新安裝資料夾和另一個空白模擬帳戶重新試用。</p>
      </details>
      {error && <p role="alert">{error}</p>}
      {error && <button onClick={() => load()}>重新讀取</button>}
      {data?.status === "legacy" ? <p role="alert">這是舊帳本，未啟用專用帳戶。請保留原安裝，在 OKX 模擬盤核對並處理舊部位與掛單，再用新資料夾和另一個空白模擬帳戶開始。本機虛擬帳戶不受影響。</p> : data && !data.connected && <>
        <p>整個 OKX 模擬帳戶須專供 CatOS 使用。首次啟用前請先清空合約部位與未成交委託。只開讀取與交易權限。</p>
        <small>請在 OKX 模擬交易建立 API，選單幣保證金與單向持倉。金鑰只留在本機服務記憶體，重啟後須重填。連線檢查不下單。</small>
        <form autoComplete="off" className="trial-actions" onSubmit={e => {
          e.preventDefault();
          const form = e.currentTarget;
          const body = Object.fromEntries(new FormData(form));
          form.reset();
          void load("connect", body);
        }}>
          {[["key","API Key"],["secret","Secret Key"],["passphrase","Passphrase"]].map(([key,label]) =>
            <input type="password" autoComplete="new-password" required name={key} key={key} aria-label={label} placeholder={label}/>)}
          {data.status === "new" && <label style={{width:"100%"}}>
            <input type="checkbox" name="confirm" value="專用模擬帳戶" required/> 我確認整個模擬帳戶專供 CatOS 使用。全平也會平掉我手動開的部位，包含逐倉。
          </label>}
          <button className="primary" disabled={!!busy}>{data.status === "new" ? "確認並啟用專用帳戶" : "連線檢查"}</button>
        </form>
      </>}
      {data?.connected && <>
        <div className="trial-line demo-balance">
          <div><small>OKX 權益 · USDT</small><div className="trial-value">{data.equity ?? "待核對"}</div></div>
          <div><small>風控期間損益 · USDT</small><h2>{data.period ?? "未取得"}</h2>
            <small>起算　{data.basis ? time(data.basis.time) : "首次啟動時"}</small></div>
          <div><small>帳戶指紋　{data.uid.slice(0,10)}</small><br/>
            <small>最近核對　{data.updated ? time(data.updated) : "尚未確認"}</small></div>
        </div>
        {data.pending && <section role="alert" style={{overflowWrap:"anywhere"}}>
          <strong style={{color:"#ffce56"}}>待確認</strong> · 即使目前回報空倉，也還不能確認全平。
          {data.checks.map(order => <p key={order.cid}>
            <b>{order.sym}</b> · {order.reason}，暫停加倉。<br/>
            客戶委託編號（clOrdId） {order.cid}{order.oid && <><br/>OKX 訂單編號 {order.oid}</>}
          </p>)}
          <p>請到 OKX 模擬盤查看上述合約的未成交委託、訂單紀錄及持倉，再按「重新核對」。
            全平依目前部位只減倉。平倉單結果不明時會先查原單，不重送。</p>
        </section>}
        {data.error && <p role="alert">{data.error}</p>}
        {data.soft && <p role="alert">{data.hard ? "已觸發硬日損，禁止重新啟動" : "已觸發軟日損，只允許減倉"}</p>}
        <div className="trial-actions">
          {!running && <>
            <button disabled={!!busy} onClick={() => load("refresh")}><RefreshCw size={15}/>重新核對</button>
            {!data.soft && !data.hard && !data.closing && <button disabled={!!busy || data.pending}
              onClick={() => load("preview", {uid:data.uid, version:data.version})}>只試最小一筆</button>}
            {!data.hard && !data.closing && <button className="primary" disabled={!!busy || !data.updated || data.pending}
              onClick={() => confirm("start","啟動模擬盤","啟用全部三個方向策略，按此帳戶權益計算並送模擬市價單。收租不送單。")}>
              <Play size={15}/>啟動三個方向策略</button>}
          </>}
          <button disabled={busy === "stop"} onClick={() => load("stop")}><Square size={15}/>全部停止，保留部位</button>
          <button disabled={!!busy || (running && data.closing)} onClick={() => confirm("flatten","全平模擬盤",
            "將依 OKX 回報只減倉，包含這個專用模擬帳戶的手動及逐倉部位。未核實的平倉單不會重送。")}>全平模擬盤</button>
        </div>
        {!!data.exits?.length && <section className="demo-exits" aria-live="polite">
          <div className="trial-line"><h2>逐合約平倉結果</h2><small>最近一次 OKX 回報 · 正數做多，負數做空</small></div>
          <ul aria-label="逐合約平倉結果">{data.exits.map(row => <li key={row.sym}>
            <strong>{row.sym}</strong><span>{row.qty} 張</span><span>{row.reason}</span>
          </li>)}</ul>
          {!running && data.closing && <p>請先到 OKX 核對留倉與未結單。按「重新核對」只會查詢，不會送單。</p>}
        </section>}
        {data.preview && !running && !data.closing && <div>
          <p><strong>{data.preview.sym} · 買入 {data.preview.qty} 張 · 約 {data.preview.usdt} USDT</strong></p>
          <p>預覽尚未送單。確認後送出一筆模擬市價單，核實成交後只減倉平掉，不啟動策略。斷線或全部停止可能留倉。</p>
          <button className="primary" disabled={!!busy || data.soft || data.hard} onClick={() =>
            confirm("probe","只試最小一筆",data.preview!.sym+" 買入 "+data.preview!.qty+" 張，約 "+data.preview!.usdt+" USDT。成交後嘗試平倉。")}>確認試單</button>
          <small>　預覽有效 60 秒。逾時請再按「只試最小一筆」。</small>
        </div>}
        {!!data.probe?.length && (data.testing || (!data.pending && !data.closing && !data.day)) && <div aria-live="polite">
          <p><strong>最近一次試單</strong></p>
          <ol>{data.probe.map((step,i) => <li key={i}>{step}</li>)}</ol>
          {data.testing && !running && <p role="alert">試單已中斷。請核對原單，確認後按「全平模擬盤」繼續核對與平倉。</p>}
        </div>}
        <p><small>首次計算需下載日線。關閉網頁仍會運行，關閉啟動視窗會停止監控，已送單仍可能成交。每張單帶維護者 Builder Code。</small></p>
      </>}
      {busy && <p role="status">處理中，請等待回報…</p>}
    </section>
    {data?.connected && <>
      <section className="trial-panel">
        <div className="trial-line"><h2>策略虛擬帳</h2><small>共用資金 · 按標記價格估算，不含滑價、手續費與資金費</small></div>
        <div className="demo-strategies">{data.strategies.map(s => <div key={s.id}>
          <small>{s.name}</small><h2>{s.pnl ?? "待核對"} USDT</h2>
          {running && s.enabled && !data.closing ? <button disabled={!!busy} onClick={() => confirm("disable","停用策略",
            enabled === 1 ? "這是最後一個策略。停用會將目標歸零，嘗試全平已核對的自家部位後停止。" :
              "移除「"+s.name+"」的目標。抵銷消失可能增加淨倉或改變方向。",s.id)}>停用此策略</button> :
            <small>{s.enabled ? "已停止" : "已停用"}</small>}
        </div>)}</div>
        <small>三幣資金費收租只在本機帳戶提供。{data.day && " 日線收盤時間　"+time(data.day * 86400000)}</small>
      </section>
      <section className="trial-panel">
        <div className="trial-line"><h2>虛擬部位與 OKX 對帳</h2><small>單位為張，正數做多、負數做空。互相抵銷的部分不產生成交。</small></div>
        <div className="overflow-x-auto"><table><thead><tr>
          {["合約","BTC 動能","唐奇安","跨截面","相抵後","取捨尾差","目標","OKX 實際","目標 − 實際"].map(h => <th key={h}>{h}</th>)}
        </tr></thead><tbody>{data.rows.map(r => <tr key={r.sym}><td>{r.sym.split("-")[0]}</td>
          {r.legs.map((v,i) => <td key={i}>{v}</td>)}<td>{r.raw}</td><td>{r.rounding}</td>
          <td>{r.target}</td><td><b>{r.actual ?? "未知"}</b></td><td>{r.gap ?? "未知"}</td>
        </tr>)}</tbody></table></div>
        {!data.rows.length && <p>啟動後顯示三個策略的共同目標。收盤沒有訊號時可能沒有委託。</p>}
      </section>
      <section className="trial-panel">
        <div className="trial-line"><h2>OKX 已核實成交</h2><small>最近 60 筆 · 滑價為相對送單參考價的每幣成本，正值較差。費用負數為扣款。</small></div>
        <div className="overflow-x-auto"><table><thead><tr>
          {["成交時間","單號","合約","方向","張數","成交價","滑價","費用 USDT"].map(h => <th key={h}>{h}</th>)}
        </tr></thead><tbody>{data.fills.map((f,i) => <tr key={i}><td>{time(Number(f.fillTime))}</td>
          <td>{f.ordId}</td><td>{f.instId}</td><td>{f.side === "buy" ? "買" : "賣"}</td>
          <td>{f.fillSz}</td><td>{f.fillPx}</td><td>{f.slip}</td><td>{f.fee}</td></tr>)}</tbody></table></div>
        {!data.fills.length && <p>尚無已核實成交</p>}
      </section>
    </>}
  </div>;
}
