import { useInstances, InstanceActions, StatusPill } from "./instance-widgets";

export function DemoInstancePanel({ strategyId }: { strategyId: string }) {
  const { data, reload, error, showcase } = useInstances();
  const instance = data?.instances.find((i) => i.strategy_id === strategyId);
  if (error) return <p role="status">OKX 模擬盤狀態讀取失敗</p>;
  if (!data || !instance) return null;
  const scheduler = data.scheduler;
  const next = instance.state === "running" && scheduler.enabled && scheduler.thread_alive ? scheduler.next_run_at : null;
  const run = instance.last_run;
  const stamp = (iso: string) => new Intl.DateTimeFormat("zh-TW", { timeZone:"Asia/Taipei", month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hourCycle:"h23" }).format(new Date(iso));
  const metrics = [
    ["資金設定", instance.alloc_pct + "% · " + instance.multiplier + "x"],
    ["策略份額", Object.entries(instance.last_qty).map(([id,qty])=>qty+" "+id.split("-")[0]).join("、") || "空倉"],
    ["下次調倉（台北）", next ? stamp(next) : "—"],
    ["上次執行", run ? stamp(run.ts) + (run.ok ? " · 成功" : " · 失敗") : "尚無紀錄"],
  ];
  return <section aria-label="獨立策略操作" className="mb-3 rounded-[6px] border border-border bg-surface px-4 py-3.5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div><div className="mb-1 text-t2 text-muted-foreground">{showcase ? "預覽資料 · 按鈕不會送出操作" : "OKX 模擬盤 · 真實帳本"}</div>
      <div className="flex flex-wrap items-center gap-2"><h2 className="text-base font-semibold">{instance.meta.name}</h2><StatusPill instance={instance}/></div></div>
      <InstanceActions instance={instance} usedPct={data.alloc_used_pct} onChanged={()=>void reload()} size="md" iconOnly />
    </div>
    <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 border-t border-border pt-3 sm:grid-cols-4">{metrics.map(([name,value])=><div key={name}><dt className="text-t2 text-muted-foreground">{name}</dt><dd className="font-mono text-t3 tabular-nums">{value}</dd></div>)}</dl>
    <p className="mt-3 text-t2 text-muted-foreground">共用排程 · 每天 {scheduler.daily_run_time_taipei}（台北） · 各策略可獨立啟停，目前共用同一個調倉時間。</p>
  </section>;
}
