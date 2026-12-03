import { createFileRoute } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { Clock, Play, Square } from "lucide-react";
import { AppShell, PageHead, Panel } from "@/components/catos/shell";
import { CorePortfolioDemoPanel } from "@/components/catos/core-portfolio-panels";
import { DemoBotInsights } from "@/components/catos/demo-bot-insights";
import { DemoDeployDrawer } from "@/components/catos/demo-deploy-drawer";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { fetchDemoBotOverview, fetchDemoBotRun, stopDemoBotRun } from "@/adapters/demo-bot-api-adapter";
import { buildShowcaseDemoBotOverview, getShowcaseDemoBotRun, useShowcaseMode } from "@/adapters/showcase-mode";
import type { DemoBotEventDTO, DemoBotOverviewDTO, DemoBotRunDetailDTO, DemoBotRunSummaryDTO } from "@/contracts/demo-bot";
import { describeDemoControlError, formatNextDecision, formatTimeframeZh } from "@/lib/demo-bot-schedule";
import { formatDateTime, formatDecimal, formatRatioPct, formatTimeframe, shortId } from "@/lib/format";
import { guardianSilent, isOperatorStop, unprotectedText } from "@/lib/status-truth";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/demo-bot")({
  head: () => ({ meta: [{ title: "模擬盤 Bot — catOS" }] }),
  component: DemoBotPage,
});

const POLL_MS = 15_000;

type Health = { label: string; tone: string };

function health(run: DemoBotRunSummaryDTO): Health {
  if (run.state === "running" && run.stale) return { label: "無回應", tone: "text-down" };
  if (run.state === "running" && run.unprotected) return { label: "帶倉無停損", tone: "text-down" };
  if (run.state === "running") return { label: "運行中", tone: "text-up" };
  if (run.state === "failed") return { label: "錯誤停止", tone: "text-down" };
  if (run.state === "stopped" && !isOperatorStop(run.stop_reason)) return { label: "異常停止", tone: "text-warn" };
  if (run.state === "stopped") return { label: "已停止", tone: "text-muted-foreground" };
  return { label: run.state, tone: "text-muted-foreground" };
}

function position(value: string | null | undefined): string {
  if (value === null || value === undefined) return "不適用";
  if (/^-?0+(\.0*)?$/.test(value)) return "空倉";
  return `${value.startsWith("-") ? "空" : "多"} ${formatDecimal(value.replace(/^-/, ""), { digits: 0 })} 張`;
}

const EVENT_LABEL: Record<string, string> = {
  started: "啟動", stopped: "停止", fill: "成交", order: "委託", protection: "保底停損",
  protection_alert: "停損告警", protection_altered: "停損被改", protection_config: "停損比例",
  protection_left: "停損殘留", protection_wait: "停損等待", kill_switch: "Kill-Switch",
  hard_kill_switch: "Hard 寫入 Kill", flatten: "清倉", flatten_done: "清倉完成", flatten_failed: "清倉失敗",
  soft_latched: "Soft 鎖住", soft_rearmed: "Soft 解除", soft_rearm_refused: "Soft 仍鎖",
  risk: "風控", day_basis: "當日基準", read_retry: "讀取重試", resume_input: "接續補 K 線",
  resume_intent: "接續作廢意圖", previous_run_unsettled: "舊 run 未結清",
};
const EVENT_ALERT = new Set(["protection_alert", "protection_altered", "flatten_failed", "kill_switch",
  "hard_kill_switch", "soft_latched", "protection_left", "previous_run_unsettled"]);

function eventDetail(e: DemoBotEventDTO): string {
  switch (e.kind) {
    case "protection":
      return e.price ? `${e.side === "sell" ? "賣" : "買"} @ ${String(e.price)}` : "撤銷";
    case "protection_config":
      return formatRatioPct(String(e.ratio ?? ""), { sign: false });
    case "fill":
      return String(e.leg ?? "");
    case "read_retry":
      return `${String(e.code ?? "")} #${String(e.attempt ?? "")}`;
    case "started":
      return e.resumed ? `接續，補 ${String(e.missed ?? 0)} 根` : "新 run";
    default: {
      const rest = Object.entries(e).filter(([k]) => k !== "kind" && k !== "time_ms");
      return rest.map(([, v]) => (Array.isArray(v) ? v.join(",") : String(v))).join(" ");
    }
  }
}

function Cell({ label, value, tone, sub }: { label: string; value: string; tone?: string; sub?: string }) {
  return (
    <div className="rounded-2xl border border-white/[0.07] bg-surface px-4 py-3 min-w-0">
      <div className="text-t2 font-sans text-muted-foreground">{label}</div>
      <div className={cn("mt-1 font-mono text-lg font-semibold tracking-tight tabular-nums truncate", tone ?? "text-foreground")}>{value}</div>
      {sub && <div className="mt-0.5 text-t1 font-mono text-muted-foreground/80 truncate">{sub}</div>}
    </div>
  );
}

function Row({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="flex items-center justify-between gap-3 py-1 border-b border-white/[0.04] last:border-b-0">
      <span className="font-sans text-muted-foreground shrink-0">{label}</span>
      <span className={cn("font-mono tabular-nums truncate", tone ?? "text-foreground")}>{value}</span>
    </div>
  );
}

function DemoBotPage() {
  const { enabled: showcaseEnabled } = useShowcaseMode();
  const [tab, setTab] = useState<"portfolio" | "single">("portfolio");
  const [overview, setOverview] = useState<DemoBotOverviewDTO | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<DemoBotRunDetailDTO | null>(null);
  const [deployOpen, setDeployOpen] = useState(false);
  const [stopDialogOpen, setStopDialogOpen] = useState(false);
  const [stopBusy, setStopBusy] = useState(false);
  const [stopError, setStopError] = useState<string | null>(null);
  const [nowTick, setNowTick] = useState(() => Date.now());

  const loadOverview = useCallback(async (signal?: AbortSignal) => {
    if (showcaseEnabled) {
      setOverview(buildShowcaseDemoBotOverview());
      setError(null);
      return;
    }
    const result = await fetchDemoBotOverview(signal);
    if (signal?.aborted) return;
    if (result.ok) {
      setOverview(result.data);
      setError(null);
      setNowTick(Date.now());
    } else if (result.error !== "aborted") {
      setError(result.error);
    }
  }, [showcaseEnabled]);

  useEffect(() => {
    setSelected(null);
    setDetail(null);
    if (showcaseEnabled) {
      setOverview(buildShowcaseDemoBotOverview());
      setError(null);
      return;
    }
    const controller = new AbortController();
    void loadOverview(controller.signal);
    const timer = window.setInterval(() => void loadOverview(controller.signal), POLL_MS);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [showcaseEnabled, loadOverview]);

  const currentId = overview?.current?.run_id ?? null;
  const singleActive = overview?.current?.state === "running" || overview?.current?.state === "starting";
  const [tabTouched, setTabTouched] = useState(false);

  // 單幣 Bot 還在跑（含無回應）時預設切到它，不讓警示藏在第二個分頁
  useEffect(() => {
    if (!tabTouched && singleActive) setTab("single");
  }, [singleActive, tabTouched]);
  const viewing = selected ?? currentId;

  useEffect(() => {
    if (!viewing || viewing === currentId) { setDetail(null); return; }
    if (showcaseEnabled) {
      setDetail(getShowcaseDemoBotRun(viewing));
      return;
    }
    const controller = new AbortController();
    void fetchDemoBotRun(viewing, controller.signal).then((r) => { if (r.ok) setDetail(r.data); });
    return () => controller.abort();
  }, [viewing, currentId, overview?.observed_at_ms, showcaseEnabled]);

  const run = viewing && viewing !== currentId ? detail : overview?.current ?? null;
  const h = run ? health(run) : null;
  const canStopCurrent =
    !showcaseEnabled &&
    Boolean(run && run.run_id === currentId && (run.state === "running" || run.state === "starting") && !run.stale);
  const nextDecision = formatNextDecision(run?.next_decision_at_ms, nowTick);

  async function handleStopCurrent() {
    if (!run) return;
    setStopBusy(true);
    setStopError(null);
    const res = await stopDemoBotRun(run.run_id);
    setStopBusy(false);
    if (!res.ok) {
      setStopError(describeDemoControlError(res.error, res.meta).headline);
      return;
    }
    setStopDialogOpen(false);
    await loadOverview();
  }

  return (
    <AppShell>
      <div className="mx-auto w-full max-w-[1640px]">
      <PageHead code="OKX DEMO" title={tab === "portfolio" ? "OKX 模擬盤 · 四大策略組合" : "OKX 模擬盤 · 單幣 BTC Bot"}
                desc={tab === "portfolio" ? "照 1 → 2 → 3 的順序按：檢查帳戶、選倍率、預覽後送單" : "舊的單幣 Bot：核准啟停、運行觀測、保底停損與成交"}
                right={tab === "single" ? (
                  <div className="flex flex-wrap items-center gap-2">
                    {h && (
                      <span className={cn(
                        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-t2 font-medium",
                        h.tone === "text-up" ? "bg-up/12 text-up" : h.tone === "text-down" ? "bg-down/14 text-down" : h.tone === "text-warn" ? "bg-warn/14 text-warn" : "bg-white/[0.06] text-muted-foreground"
                      )}>
                        <span className={cn("size-1.5 rounded-full", h.tone === "text-up" ? "bg-up" : h.tone === "text-down" ? "bg-down" : h.tone === "text-warn" ? "bg-warn" : "bg-muted-foreground")} />
                        <span>{h.label}</span>
                      </span>
                    )}
                    {canStopCurrent && (
                      <button
                        type="button"
                        onClick={() => {
                          setStopError(null);
                          setStopDialogOpen(true);
                        }}
                        className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3 text-xs font-medium text-foreground transition-colors hover:border-warn/50 hover:text-warn cursor-pointer"
                      >
                        <Square className="size-3" />
                        <span>停止 Bot</span>
                      </button>
                    )}
                    {!showcaseEnabled && (
                      <button
                        type="button"
                        onClick={() => setDeployOpen(true)}
                        className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl bg-primary px-3.5 text-xs font-semibold text-black transition-opacity hover:opacity-90 cursor-pointer"
                      >
                        <Play className="size-3" />
                        <span>{canStopCurrent ? "切換策略" : "啟用模擬盤策略"}</span>
                      </button>
                    )}
                  </div>
                ) : undefined} />

      <div role="tablist" className="mb-3 inline-flex rounded-xl border border-white/[0.08] bg-white/[0.03] p-1">
        {([
          ["portfolio", "四大策略組合"],
          ["single", "單幣 BTC Bot（舊）"],
        ] as const).map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => {
              setTabTouched(true);
              setTab(id);
            }}
            className={cn(
              "min-h-[36px] rounded-lg px-3.5 text-xs font-medium transition-colors cursor-pointer",
              tab === id ? "bg-white/[0.1] text-foreground" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {label}
            {id === "single" && singleActive && <span className="ml-1.5 inline-block size-1.5 rounded-full bg-up align-middle" />}
          </button>
        ))}
      </div>

      {tab === "portfolio" &&
        (showcaseEnabled ? (
          <div className="rounded-2xl border border-white/[0.08] bg-surface px-6 py-10 text-center text-xs text-muted-foreground">
            展示模式不連 OKX 模擬盤。
          </div>
        ) : (
          <CorePortfolioDemoPanel />
        ))}

      {tab === "single" && (<>

      {error && <div className="mb-3 rounded-2xl border border-down/35 bg-down/10 px-4 py-2.5 text-t2 font-sans text-down">讀取失敗：{error}</div>}
      {overview && guardianSilent(overview.runs, overview.watch) && (
        <div className="mb-3 rounded-2xl border border-warn/35 bg-warn/10 px-4 py-2.5 text-t2 font-sans text-warn">
          監看沒在跑：{overview.watch?.guardian.checked_at_ms
            ? `監看程式最後一次檢查是 ${formatDateTime(overview.watch.guardian.checked_at_ms)}`
            : "監看程式在這台電腦沒有跑過"}。Bot 停下或部位沒有停損時不會有人通知你
        </div>
      )}
      {!run && !error && (
        <div className="mb-3 rounded-2xl border border-white/[0.08] bg-surface px-6 py-10 text-center space-y-3">
          <div className="text-base font-semibold text-foreground">
            {overview ? "尚未啟動 OKX 模擬盤策略" : "讀取模擬盤狀態中…"}
          </div>
          {overview && (
            <>
              <p className="mx-auto max-w-lg text-xs leading-relaxed text-muted-foreground">
                可直接在此選擇策略、查看模擬資金與風控底線，系統會自動核對版本、部位與掛單；親自確認後即啟動模擬盤 Bot，不需切換終端機。
              </p>
              {!showcaseEnabled && (
                <div className="pt-1">
                  <button
                    type="button"
                    onClick={() => setDeployOpen(true)}
                    className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-primary px-5 text-sm font-semibold text-black transition-opacity hover:opacity-90 cursor-pointer"
                  >
                    <Play className="size-4" />
                    <span>選擇策略並啟用模擬盤</span>
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {run && h && (
        <>
          {run.stale && (
            <div className="mb-3 rounded-2xl border border-down/35 bg-down/10 px-4 py-2.5 text-t2 font-sans text-down">
              {formatDateTime(run.updated_at_ms)} 之後沒有更新，程序可能已結束
            </div>
          )}
          {run.unprotected && (
            <div className="mb-3 rounded-2xl border border-down/35 bg-down/10 px-4 py-2.5 text-t2 font-sans text-down">
              有部位，但 OKX 上沒有已確認的保底停損條件單（{unprotectedText(run.unprotected_why)}）；電腦當機或斷線時這個部位沒有停損
            </div>
          )}
          {run.stop_reason && (
            <div className="mb-3 rounded-2xl border border-white/[0.08] bg-surface px-4 py-2.5 text-t2 font-sans">
              <span className="text-muted-foreground">停止原因 </span><span className="font-mono text-foreground">{run.stop_reason}</span>
              {run.stop_hint && <div className="mt-0.5 text-muted-foreground">{run.stop_hint}</div>}
            </div>
          )}
          {nextDecision && (
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-primary/25 bg-primary/[0.06] px-4 py-2.5 text-xs">
              <div className="flex items-center gap-2 text-foreground">
                <Clock className="size-3.5 shrink-0 text-primary" />
                <span>
                  下一次策略判斷：<strong className="font-semibold text-primary">{nextDecision.label}</strong>
                  <span className="ml-2 text-muted-foreground">（{nextDecision.countdown}）</span>
                </span>
              </div>
              <span className="font-mono text-t1 text-muted-foreground">
                {run.strategy_id} · {formatTimeframeZh(run.timeframe_ms)} · 平時空倉等待屬正常狀態
              </span>
            </div>
          )}

          <div className="mb-3 grid grid-cols-2 lg:grid-cols-5 gap-3">
            <Cell label="狀態" value={h.label} tone={h.tone} sub={`更新 ${formatDateTime(run.updated_at_ms)}`} />
            <Cell label="目前部位" value={position(run.position)} sub={run.inst_id ?? undefined} />
            <Cell label="權益 USDT" value={formatDecimal(run.last_bar?.equity, { prefix: "$", digits: 2 })}
                  sub={`起始 ${formatDecimal(run.starting_equity, { prefix: "$", digits: 2 })}`} />
            <Cell label="OKX 保底停損" value={run.protection ? `${run.protection.side === "sell" ? "賣" : "買"} @ ${formatDecimal(run.protection.price)}` : "未掛"}
                  sub={`比例 ${formatRatioPct(run.disaster_stop, { sign: false })}`} />
            <Cell label="K 線 / 成交" value={`${run.bars} / ${run.fills}`}
                  sub={run.last_bar ? `收 ${formatDecimal(run.last_bar.close)} · ${run.last_bar.disposition ?? ""}` : undefined} />
          </div>

          <DemoBotInsights run={run} />

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 items-start">
            <div className="lg:col-span-8 space-y-3 min-w-0">
              <Panel title="成交流水" meta={<span className="text-t1 font-mono text-muted-foreground">{run.fill_rows.length} 筆</span>}>
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead><tr className="border-b border-white/[0.06] text-t1 font-sans text-muted-foreground/85">
                      {["時間", "腿", "方向", "張數", "價格", "手續費", "狀態"].map((c) => <th key={c} className="px-2.5 py-2 font-medium whitespace-nowrap">{c}</th>)}
                    </tr></thead>
                    <tbody className="divide-y divide-white/[0.05] font-mono tabular-nums">
                      {run.fill_rows.length === 0 && <tr><td colSpan={7} className="px-2.5 py-5 text-center font-sans text-muted-foreground">尚無成交紀錄</td></tr>}
                      {run.fill_rows.map((f, i) => (
                        <tr key={`${f.cl_ord_id}-${i}`} className="hover:bg-white/[0.025] transition-colors">
                          <td className="px-2.5 py-2 whitespace-nowrap text-muted-foreground">{formatDateTime(f.time_ms)}</td>
                          <td className="px-2.5 py-2 whitespace-nowrap text-foreground/90">{f.leg}</td>
                          <td className="px-2.5 py-2">
                            <span className={cn("inline-flex rounded-full px-2 py-0.5 text-t1 font-sans font-medium", f.side === "buy" ? "bg-up/14 text-up" : "bg-down/14 text-down")}>
                              {f.side === "buy" ? "買入" : "賣出"}
                            </span>
                          </td>
                          <td className="px-2.5 py-2">{f.quantity}</td>
                          <td className="px-2.5 py-2 whitespace-nowrap text-foreground">{f.prices.join(" / ")}</td>
                          <td className="px-2.5 py-2 whitespace-nowrap text-muted-foreground">{f.fees.map((x) => formatDecimal(x, { digits: 4 })).join(" / ")}</td>
                          <td className={cn("px-2.5 py-2", f.state === "FILLED" ? "text-muted-foreground" : "text-warn")}>{f.state}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>

              <Panel title="事件軌跡" meta={<span className="text-t1 font-mono text-muted-foreground">最近 {run.events.length} 筆</span>}>
                <div className="max-h-80 overflow-y-auto divide-y divide-white/[0.05] text-xs custom-scrollbar">
                  {run.events.length === 0 && <div className="py-4 text-center font-sans text-muted-foreground">尚無事件</div>}
                  {run.events.map((e, i) => (
                    <div key={i} className="flex items-center gap-3 py-2 hover:bg-white/[0.02] px-1 rounded-lg transition-colors">
                      <span className="w-24 shrink-0 font-mono text-t2 text-muted-foreground tabular-nums">{formatDateTime(e.time_ms)}</span>
                      <span className={cn("w-24 shrink-0 font-sans font-medium", EVENT_ALERT.has(e.kind) ? "text-warn" : "text-foreground")}>
                        {EVENT_LABEL[e.kind] ?? e.kind}</span>
                      <span className="truncate font-mono text-t2 text-muted-foreground">{eventDetail(e)}</span>
                    </div>
                  ))}
                </div>
              </Panel>
            </div>

            <div className="lg:col-span-4 space-y-3 min-w-0">
              <Panel title="部署設定">
                <div className="text-t2">
                  <Row label="run" value={shortId(run.run_id)} />
                  <Row label="策略" value={`${run.strategy_id ?? ""} ${run.version ?? ""}`} />
                  <Row label="參數" value={run.parameters ? Object.values(run.parameters).join(" / ") : "不適用"} />
                  <Row label="週期 · 張數" value={`${formatTimeframe(run.timeframe_ms)} · ${run.quantity ?? ""}`} />
                  <Row label="核准" value={shortId(run.approval_id)} />
                  <Row label="開始" value={formatDateTime(run.created_at_ms)} />
                  <Row label="接續" value={`${run.resumes} 次`} />
                  {run.protection?.algo_id && <Row label="停損 algoId" value={run.protection.algo_id} />}
                </div>
              </Panel>

              <Panel title="歷史 run" meta={<span className="text-t1 font-mono text-muted-foreground">{overview?.runs.length ?? 0}</span>}>
                <div className="space-y-1 text-xs">
                  {(overview?.runs ?? []).map((r) => {
                    const rh = health(r);
                    const active = r.run_id === run.run_id;
                    return (
                      <button key={r.run_id} onClick={() => setSelected(r.run_id === currentId ? null : r.run_id)}
                              className={cn("w-full flex items-center gap-2 py-2 px-2.5 rounded-xl text-left transition-colors cursor-pointer",
                                active ? "bg-white/[0.08] text-foreground" : "hover:bg-white/[0.04] text-foreground/85")}>
                        <span className="font-mono text-t2 text-muted-foreground w-24 shrink-0 tabular-nums">{formatDateTime(r.created_at_ms)}</span>
                        <span className="font-mono text-t2 w-16 shrink-0">{shortId(r.run_id)}</span>
                        <span className={cn("font-sans text-t2 font-medium w-14 shrink-0", rh.tone)}>{rh.label}</span>
                        <span className="font-mono text-t1 text-muted-foreground truncate">{r.fills} 筆 · {formatTimeframe(r.timeframe_ms)}</span>
                      </button>
                    );
                  })}
                </div>
              </Panel>
            </div>
          </div>
        </>
      )}
      </>)}
      </div>

      <DemoDeployDrawer
        open={deployOpen}
        initialStrategyId={run?.strategy_id ?? undefined}
        showcaseBlocked={showcaseEnabled}
        onClose={() => setDeployOpen(false)}
        onChanged={() => void loadOverview()}
      />

      <Dialog open={stopDialogOpen} onOpenChange={(v) => { if (!v && !stopBusy) setStopDialogOpen(false); }}>
        <DialogContent className="max-w-md" onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>正常停止模擬盤 Bot</DialogTitle>
            <DialogDescription>
              這會向 run {shortId(run?.run_id)}（{run?.strategy_id}）送出正常停止訊號（operator_stop_file），Bot 會在幾秒內收尾停下，並保留目前模擬盤部位（不強制平倉）。若需要立即清倉平掉部位，請改用 Kill-Switch。
            </DialogDescription>
          </DialogHeader>
          {run && (
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-3.5 py-2.5 text-xs space-y-1">
              <div className="flex justify-between">
                <span className="text-muted-foreground">目前部位</span>
                <span className="font-mono text-foreground">{position(run.position)}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted-foreground">停止後自動接續排程</span>
                <span className="text-foreground">尊重人工停止，不會自動重開</span>
              </div>
            </div>
          )}
          {stopError && <p className="text-xs text-down" role="alert">{stopError}</p>}
          <DialogFooter>
            <button
              type="button"
              onClick={() => setStopDialogOpen(false)}
              disabled={stopBusy}
              className="min-h-[40px] rounded-xl border border-border px-3.5 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => void handleStopCurrent()}
              disabled={stopBusy}
              className="min-h-[40px] rounded-xl border border-warn/60 bg-warn/15 px-4 text-xs font-semibold text-warn hover:bg-warn/25 disabled:opacity-40 cursor-pointer"
            >
              {stopBusy ? "送出停止中…" : "確認停止模擬盤 Bot"}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </AppShell>
  );
}
