import { useEffect, useRef, useState } from "react";
import { CircleStop, RefreshCw, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useRouter } from "@/lib/router";

const api = "/api/workspace/demo-trial";
type Gate = { permit: string; version: string; stopped: boolean };
type Row = { inst: string; id: string; side: string; size: string };
type Snapshot = {
  equity: string;
  updated: string;
  positions: (Row & { mode: string; avg: string | null })[];
  pending: (Row & { state: string })[] | null;
  fills: (Row & { trade: string; price: string; time: number; fee: string | null })[] | null;
};
const words = {
  check: "", snapshot: "", stop: "停止", enable: "允許模擬盤下單", trial: "最小單試單", flatten: "全平模擬盤",
};
type Action = keyof typeof words;
const warnings = {
  enable: "只開放新指令，不會自動重啟策略。確認這是專用模擬帳戶，沒有其他程式或手動交易。",
  trial: "將市價買進 BTC-USDT-SWAP 最小張數，再市價只減倉。若回報不明，可能留有部位。請勿重複試單。",
  flatten: "只減倉平掉已核對的單策略部位。確認空倉後才撤掉本次保底停損。其他掛單或來源不明時請到 OKX 核對。",
};

function Report({ title, rows }: { title: string; rows?: string[][] | null }) {
  return (
    <section className="min-w-0 rounded-xl border border-border bg-card">
      <h2 className="border-b border-border px-4 py-3 font-medium">{title}</h2>
      <div className="overflow-x-auto">
        {rows?.length ? (
          <table className="w-full whitespace-nowrap text-left font-mono text-xs">
            <tbody>{rows.map((row, i) => (
              <tr key={i} className="border-b border-border last:border-0">
                {row.map((s, j) => <td key={j} className="px-4 py-3">{s || "未知"}</td>)}
              </tr>
            ))}</tbody>
          </table>
        ) : <p className="p-4 text-muted-foreground">{rows ? "無紀錄" : "未知"}</p>}
      </div>
    </section>
  );
}

export function DemoTrial() {
  const { navigate } = useRouter();
  const [gate, setGate] = useState<Gate>();
  const headers = useRef<Record<string, string>>({});
  const [data, setData] = useState<Snapshot>();
  const [last, setLast] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [poll, setPoll] = useState(false);
  const seq = useRef(0);

  useEffect(() => {
    let mounted = true;
    fetch(api, { cache: "no-store" }).then(async r => {
      if (!r.ok) throw Error();
      const state = await r.json();
      if (!mounted || seq.current) return;
      headers.current = { "X-CatOS-Instance": r.headers.get("X-CatOS-Instance") ?? "",
        "X-CatOS-Build": r.headers.get("X-CatOS-Build") ?? "" };
      setGate(state);
    }).catch(() => { if (mounted) setMessage("停止狀態未知，請重新整理"); });
    return () => { mounted = false; };
  }, []);

  async function run(action: Action, automatic = false) {
    if (action === "enable" || action === "trial" || action === "flatten") {
      if (window.prompt(warnings[action] + "\n請輸入「" + words[action] + "」") !== words[action]) return;
    }
    const id = ++seq.current;
    setBusy(true);
    if (!automatic) setMessage("");
    if (action === "check") setPoll(false);
    try {
      const r = await fetch(api + "/" + action, {
        method: "POST", headers: { ...headers.current, "Content-Type": "application/json" },
        body: JSON.stringify({ version: gate?.version ?? "", confirm: words[action],
          permit: action === "trial" || action === "flatten" ? gate?.permit : undefined }),
        signal: AbortSignal.timeout(action === "snapshot" ? 20000 : 60000),
      });
      const result = await r.json();
      if (id !== seq.current) return;
      if (!r.ok) throw Error(result.detail || "無法確認");
      if (action === "stop" || action === "enable") {
        setGate({ ...gate, ...result });
        setMessage(action === "stop" ? "已停止新倉，部位保留。已送出的委託仍可能成交。" : "已允許新指令，策略需另行啟動。");
      } else if (action === "trial" || action === "flatten") {
        setGate(prev => prev && { ...prev, permit: result.permit });
        setMessage("已確認空倉 · OKX 單號 " + result.orders.join(" / "));
        await run("snapshot", true);
      } else {
        setData(result);
        setLast(new Date(result.updated).toLocaleString("zh-TW"));
        setPoll(action === "snapshot");
        if (action === "check") setMessage("模擬盤驗證成功。只讀取 USDT 權益與永續部位。");
      }
    } catch (err) {
      if (id !== seq.current) return;
      setData(undefined);
      setPoll(false);
      if (action === "stop" || action === "enable") setGate(undefined);
      setMessage((err instanceof Error ? err.message : "連線失敗") + " · 結果未知，請重新整理並到 OKX 核對");
    } finally {
      if (id === seq.current) setBusy(false);
    }
  }

  useEffect(() => {
    if (!poll || busy) return;
    const timer = window.setTimeout(() => void run("snapshot", true), 15000);
    return () => window.clearTimeout(timer);
  }, [poll, busy, gate]);

  return (
    <div className="min-h-0 min-w-0 flex-1 overflow-y-auto p-4 text-sm text-foreground">
      <div className="mx-auto grid max-w-6xl gap-4 pb-24">
        <section className="grid gap-4 rounded-xl border border-border bg-card p-5">
          <div className="flex flex-wrap items-center gap-3">
            <ShieldCheck className="size-5 text-primary" />
            <h1 className="text-lg font-semibold">OKX 模擬盤</h1>
            <span>{!gate ? "停止狀態未知" : gate.stopped ? "已停止新倉" : "允許下單"}</span>
            <Button variant="destructive" className="ml-auto" onClick={() => run("stop")}><CircleStop />停止新倉</Button>
          </div>
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-muted-foreground">USDT 權益</p>
              <p className="my-1 font-mono text-2xl">{data?.equity ?? "未知"}</p>
              <p className="text-xs text-muted-foreground">最後更新 {last || "未知"}{poll ? " · 每 15 秒刷新" : " · 手動更新"}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button disabled={busy || !gate} onClick={() => run("check")}>連線檢查</Button>
              <Button variant="outline" disabled={busy || !gate} onClick={() => run("snapshot")}><RefreshCw />更新部位與成交</Button>
            </div>
          </div>
          <p className="text-muted-foreground">只用專用模擬子帳戶，單向全倉，一次一個策略。請勿與手動單或舊版排程共用。首次連線請先設定 okx-demo.json。</p>
          <div className="flex flex-wrap gap-2">
            {gate?.stopped && <Button variant="outline" disabled={busy || !data} onClick={() => run("enable")}>允許模擬盤下單</Button>}
            <Button variant="outline" disabled={busy || !data || !gate || gate.stopped} onClick={() => run("trial")}>最小單試單</Button>
            <Button variant="outline" onClick={() => navigate("/strategies")}>選擇策略</Button>
            <Button variant="outline" disabled={busy || !gate?.stopped || !data?.positions.length} onClick={() => run("flatten")}>全平模擬盤</Button>
          </div>
          <p role="status" className="break-words text-primary">{busy ? "正在核對…" : message}</p>
        </section>
        <Report title="永續部位" rows={data?.positions.map(p => [p.inst, p.mode, p.side, p.size + " 張", "均價 " + (p.avg ?? "未知")])} />
        <Report title="未完成委託與條件單" rows={data?.pending?.map(p => [p.inst, p.id, p.side, p.state])} />
        <Report title="帳戶成交 · 近三天最新 100 筆" rows={data?.fills?.map(f => [
          new Date(f.time).toLocaleString("zh-TW"), f.inst, f.side, f.size + " 張", "價格 " + f.price,
          "費用／返佣 " + (f.fee ?? "未知"), "單號 " + f.id, "成交 " + f.trade,
        ])} />
      </div>
    </div>
  );
}
