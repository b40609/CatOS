import { Link, createFileRoute } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { Clock, Play, Square } from "lucide-react";
import { AppShell, PageHead, Panel } from "@/components/catos/shell";
import { CorePortfolioDemoPanel } from "@/components/catos/core-portfolio-panels";
import { DemoBotCalendar, DemoBotLadder } from "@/components/catos/demo-bot-insights";
import { StatStrip } from "@/components/catos/stat-strip";
import { CardHeaderTabs } from "@/components/catos/card-header-tabs";
import { DemoDeployDrawer } from "@/components/catos/demo-deploy-drawer";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { fetchDemoBotOverview, fetchDemoBotRun, stopDemoBotRun } from "@/adapters/demo-bot-api-adapter";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { buildShowcaseDemoBotOverview, getShowcaseDemoBotRun } from "@/adapters/showcase-fixtures";
import type { DemoBotEventDTO, DemoBotOverviewDTO, DemoBotRunDetailDTO, DemoBotRunSummaryDTO } from "@/contracts/demo-bot";
import { describeDemoControlError, formatNextDecision, formatTimeframeZh } from "@/lib/demo-bot-schedule";
import { formatDateTime, formatDecimal, formatRatioPct, formatTimeframe, shortId } from "@/lib/format";
import { guardianSilent, isOperatorStop, stopReasonLabel, unprotectedText } from "@/lib/status-truth";
import { cn } from "@/lib/utils";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

export const Route = createFileRoute("/demo-bot")({
  head: () => ({ meta: [{ title: "模擬盤 Bot — catOS" }] }),
  component: DemoBotPage,
});

const POLL_MS = 15_000;

type ActivityTab = "fills" | "events" | "days";

type Health = { label: string; tone: string };

function health(run: DemoBotRunSummaryDTO): Health {
  if (run.state === "running" && run.stale) return { label: "無回應", tone: "text-bad" };
  if (run.state === "running" && run.unprotected) return { label: "帶倉無停損", tone: "text-bad" };
  if (run.state === "running") return { label: "運行中", tone: "text-ok" };
  if (run.state === "failed") return { label: "錯誤停止", tone: "text-bad" };
  if (run.state === "stopped" && !isOperatorStop(run.stop_reason)) return { label: "異常停止", tone: "text-warn" };
  if (run.state === "stopped") return { label: "已停止", tone: "text-muted-foreground" };
  return { label: run.state, tone: "text-muted-foreground" };
}

function position(value: string | null | undefined): string {
  if (value === null || value === undefined) return "不適用";
  if (/^-?0+(\.0*)?$/.test(value)) return "空倉";
  return value.startsWith("-") ? "Short" : "Long";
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
    case "fill": {
      const row = (e.row ?? {}) as { quantity?: unknown; filled?: unknown };
      const qty = String(row.filled ?? row.quantity ?? "");
      const side = qty.startsWith("-") ? "賣" : qty ? "買" : "";
      return [String(e.leg ?? ""), side && `${side} ${qty.replace(/^[-+]/, "")} 張`].filter(Boolean).join(" · ");
    }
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

function Row({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="flex items-center justify-between gap-3 py-1 border-b border-white/[0.04] last:border-b-0">
      <span className="font-sans text-muted-foreground shrink-0">{label}</span>
      <span className={cn("font-mono tabular-nums truncate", tone ?? "text-foreground")}>{value}</span>
    </div>
  );
}

export function DemoBotContent() {
  const { enabled: showcaseEnabled } = useShowcaseMode();
  const [activityTabPick, setActivityTab] = useState<ActivityTab | null>(null);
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

  // 沒成交但有事件時，預設先看事件（避免一進頁就是空表）
  const activityTab: ActivityTab = activityTabPick ?? ((run?.fill_rows.length ?? 0) === 0 && (run?.events.length ?? 0) > 0 ? "events" : "fills");
  const stopLabel = run?.stop_reason ? stopReasonLabel(run.stop_reason) : null;
  const abnormalStop = Boolean(run && run.state === "stopped" && run.stop_reason && !isOperatorStop(run.stop_reason));
  const isFlatPos = !run?.position || /^-?0+(\.0*)?$/.test(run.position);

  return (
    <div className="mx-auto w-full max-w-[1640px]">
      {!showcaseEnabled && (
        <section className="mb-6">
          <PageHead
            code="OKX DEMO · PORTFOLIO"
            title="OKX 模擬盤 · 四大策略組合預檢與調倉"
            desc="連線與帳戶模式預檢、Dry-Run 目標倉位試算、手動調倉執行與執行帳本"
          />
          <CorePortfolioDemoPanel />
        </section>
      )}

      <PageHead code="OKX DEMO" title="OKX 模擬盤 · 單幣 BTC Bot"
                desc="舊版單幣 Bot：核准啟停、運行觀測、保底停損與成交（四大策略改在「策略中心」各自啟停）"
                right={
                  <div className="flex flex-wrap items-center gap-2">
                    {h && (
                      <span className={cn(
                        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-t2 font-medium",
                        h.tone === "text-ok" ? "bg-ok/12 text-ok" : h.tone === "text-bad" ? "bg-bad/14 text-bad" : h.tone === "text-warn" ? "bg-warn/14 text-warn" : "bg-white/[0.06] text-muted-foreground"
                      )}>
                        <span className={cn("size-1.5 rounded-full", h.tone === "text-ok" ? "bg-ok" : h.tone === "text-bad" ? "bg-bad" : h.tone === "text-warn" ? "bg-warn" : "bg-muted-foreground")} />
                        <span>{h.label}</span>
                      </span>
                    )}
                    <Link to="/strategies" className="hidden sm:inline-flex min-h-[36px] items-center rounded-xl px-3 text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-white/[0.05] transition-colors">
                      四大策略 →
                    </Link>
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
                } />

      {/* 只有需要處理的狀況才出橫幅；正常停止的原因收進「狀態」格 */}
      {error && <div className="mb-3 rounded-md border border-down/35 bg-down/10 px-4 py-2.5 text-t2 font-sans text-down">讀取失敗：{error}</div>}
      {overview && guardianSilent(overview.runs, overview.watch) && (
        <div className="mb-3 rounded-md border border-warn/35 bg-warn/10 px-4 py-2.5 text-t2 font-sans text-warn">
          監看沒在跑：{overview.watch?.guardian.checked_at_ms
            ? `監看程式最後一次檢查是 ${formatDateTime(overview.watch.guardian.checked_at_ms)}`
            : "監看程式在這台電腦沒有跑過"}。Bot 停下或部位沒有停損時不會有人通知你
        </div>
      )}
      {run?.stale && (
        <div className="mb-3 rounded-md border border-down/35 bg-down/10 px-4 py-2.5 text-t2 font-sans text-down">
          {formatDateTime(run.updated_at_ms)} 之後沒有更新，程序可能已結束
        </div>
      )}
      {run?.unprotected && (
        <div className="mb-3 rounded-md border border-down/35 bg-down/10 px-4 py-2.5 text-t2 font-sans text-down">
          有部位，但 OKX 上沒有已確認的保底停損條件單（{unprotectedText(run.unprotected_why)}）；電腦當機或斷線時這個部位沒有停損
        </div>
      )}
      {abnormalStop && run && (
        <div className="mb-3 rounded-md border border-warn/35 bg-warn/10 px-4 py-2.5 text-t2 font-sans">
          <span className="font-medium text-warn">異常停止：{stopLabel}</span>
          <span className="ml-2 font-mono text-t1 text-muted-foreground">{run.stop_reason}</span>
          {run.stop_hint && <div className="mt-0.5 text-foreground/85">{run.stop_hint}</div>}
        </div>
      )}

      {!run && !error && (
        <div className="mb-3 rounded-md border border-white/[0.08] bg-surface px-6 py-10 text-center space-y-3">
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
                    <span>選擇策略</span>
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {run && h && (
        <>
          <StatStrip
            className="mb-3"
            items={[
              {
                label: "狀態",
                value: h.label,
                tone: h.tone,
                sub: run.state === "stopped" && stopLabel
                  ? `${stopLabel} · ${formatDateTime(run.updated_at_ms)}`
                  : `更新 ${formatDateTime(run.updated_at_ms)}`,
                title: run.stop_reason ? `停止代碼：${run.stop_reason}` : undefined,
              },
              { label: "目前部位", value: position(run.position), sub: run.inst_id ?? undefined },
              {
                label: "權益 USDT",
                value: run.last_bar?.equity ? formatDecimal(run.last_bar.equity, { prefix: "$", digits: 2 }) : run.bars > 0 ? "未回報" : "還沒有 K 線",
                tone: run.last_bar?.equity ? undefined : "text-muted-foreground",
                sub: `起始 ${formatDecimal(run.starting_equity, { prefix: "$", digits: 2 })}`,
              },
              {
                label: "OKX 保底停損",
                value: run.protection ? `${run.protection.side === "sell" ? "賣" : "買"} @ ${formatDecimal(run.protection.price)}` : isFlatPos ? "空倉不需掛" : "未掛",
                tone: run.protection || isFlatPos ? undefined : "text-warn",
                sub: `比例 ${formatRatioPct(run.disaster_stop, { sign: false })}`,
              },
              {
                label: "K 線 / 成交",
                value: `${run.bars} / ${run.fills}`,
                sub: run.last_bar ? `收 ${formatDecimal(run.last_bar.close)} · ${run.last_bar.disposition ?? ""}` : undefined,
              },
            ]}
            footer={nextDecision ? (
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 text-foreground">
                  <Clock className="size-3.5 shrink-0 text-primary" />
                  下一次策略判斷：<strong className="font-semibold text-primary">{nextDecision.label}</strong>
                  <span className="text-muted-foreground">（{nextDecision.countdown}）</span>
                </span>
                <span className="font-mono text-t1">{run.strategy_id} · {formatTimeframeZh(run.timeframe_ms)} · 平時空倉等待屬正常狀態</span>
              </div>
            ) : undefined}
          />

          {/* 主欄 8（價位梯＋運行紀錄）／側欄 4（部署設定＋歷史 run）：整頁同一條欄線，兩欄等高不留黑洞 */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 items-stretch">
            <div className="lg:col-span-8 min-w-0 flex flex-col gap-3">
            <DemoBotLadder run={run} />
            <section className="panel flex-1 min-w-0 flex flex-col overflow-hidden lg:min-h-[360px]">
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5 shrink-0">
                <h2 className="text-t4 font-semibold text-foreground tracking-tight">運行紀錄</h2>
                <CardHeaderTabs<ActivityTab>
                  items={[
                    { id: "fills", label: "成交", count: run.fill_rows.length },
                    { id: "events", label: "事件", count: run.events.length },
                    { id: "days", label: "每日" },
                  ]}
                  value={activityTab}
                  onChange={setActivityTab}
                />
              </header>
              <div className="flex-1 min-h-0 overflow-auto custom-scrollbar lg:max-h-[640px]">
                {activityTab === "fills" && (
                  <table className="w-full text-left text-xs">
                    <thead className="sticky top-0 z-10 bg-surface"><tr className="border-b border-white/[0.06] text-t1 font-sans text-muted-foreground/85">
                      {["時間", "腿", "方向", "合約數量", "價格", "手續費", "狀態"].map((c) => <th key={c} className="px-3 py-2 font-medium whitespace-nowrap">{c}</th>)}
                    </tr></thead>
                    <tbody className="divide-y divide-white/[0.05] font-mono tabular-nums">
                      {run.fill_rows.length === 0 && <tr><td colSpan={7} className="px-3 py-16 text-center font-sans text-muted-foreground">這次 run 還沒有成交</td></tr>}
                      {run.fill_rows.map((f, i) => (
                        <tr key={`${f.cl_ord_id}-${i}`} className="hover:bg-white/[0.025] transition-colors">
                          <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{formatDateTime(f.time_ms)}</td>
                          <td className="px-3 py-2 whitespace-nowrap text-foreground/90">{f.leg}</td>
                          <td className="px-3 py-2 whitespace-nowrap">
                            <span className={cn("inline-flex rounded-full px-2 py-0.5 text-t1 font-sans font-medium", f.side === "buy" ? "bg-up/14 text-up" : "bg-down/14 text-down")}>
                              {f.side === "buy" ? "買入" : "賣出"}
                            </span>
                          </td>
                          <td className="px-3 py-2 whitespace-nowrap">{f.quantity}</td>
                          <td className="px-3 py-2 whitespace-nowrap text-foreground">{f.prices.join(" / ")}</td>
                          <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">{f.fees.map((x) => formatDecimal(x, { digits: 4 })).join(" / ")}</td>
                          <td className={cn("px-3 py-2 whitespace-nowrap font-sans", f.state === "FILLED" ? "text-muted-foreground" : "text-warn")}>{f.state === "FILLED" ? "已成交" : f.state}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {activityTab === "events" && (
                  <div className="divide-y divide-white/[0.05] text-xs px-2">
                    {run.events.length === 0 && <div className="py-16 text-center font-sans text-muted-foreground">這次 run 還沒有事件</div>}
                    {run.events.map((e, i) => (
                      <div key={i} className="flex items-center gap-3 py-2 px-1.5 hover:bg-white/[0.02] rounded-md transition-colors">
                        <span className="w-24 shrink-0 font-mono text-t2 text-muted-foreground tabular-nums">{formatDateTime(e.time_ms)}</span>
                        <span className={cn("w-24 shrink-0 font-sans font-medium", EVENT_ALERT.has(e.kind) ? "text-warn" : "text-foreground")}>
                          {EVENT_LABEL[e.kind] ?? e.kind}</span>
                        <V2Tooltip label={eventDetail(e)} side="top">
                          <span className="min-w-0 truncate font-mono text-t2 text-muted-foreground">
                            {e.kind === "stopped" && e.reason ? `${stopReasonLabel(String(e.reason))}（${String(e.reason)}）` : eventDetail(e)}
                          </span>
                        </V2Tooltip>
                      </div>
                    ))}
                  </div>
                )}
                {activityTab === "days" && <DemoBotCalendar run={run} />}
              </div>
            </section>
            </div>

            <div className="lg:col-span-4 min-w-0 flex flex-col gap-3">

              <Panel title="部署設定">
                <div className="text-t2">
                  <Row label="run" value={shortId(run.run_id)} />
                  <Row label="策略" value={`${run.strategy_id ?? ""} ${run.version ?? ""}`} />
                  <Row label="參數" value={run.parameters ? Object.values(run.parameters).join(" / ") : "不適用"} />
                  <Row label="週期 · 合約數量" value={`${formatTimeframe(run.timeframe_ms)} · ${run.quantity ?? ""}`} />
                  <Row label="核准" value={shortId(run.approval_id)} />
                  <Row label="開始" value={formatDateTime(run.created_at_ms)} />
                  <Row label="接續" value={`${run.resumes} 次`} />
                  {run.protection?.algo_id && <Row label="停損條件單" value={run.protection.algo_id} />}
                </div>
              </Panel>

              <Panel title="歷史 run" meta={<span className="text-t1 font-mono text-muted-foreground">{overview?.runs.length ?? 0}</span>} className="flex-1">
                <div className="space-y-1 text-xs max-h-[520px] overflow-y-auto custom-scrollbar -mr-1.5 pr-1.5">
                  {(overview?.runs ?? []).map((r) => {
                    const rh = health(r);
                    const active = r.run_id === run.run_id;
                    return (
                      <button key={r.run_id} onClick={() => setSelected(r.run_id === currentId ? null : r.run_id)}
                              className={cn("w-full flex items-center gap-2 py-2 px-2.5 rounded-md text-left transition-colors cursor-pointer",
                                active ? "bg-white/[0.08] text-foreground" : "hover:bg-white/[0.04] text-foreground/85")}>
                        <span className="font-mono text-t2 text-muted-foreground w-24 shrink-0 tabular-nums">{formatDateTime(r.created_at_ms)}</span>
                        <span className="font-mono text-t2 w-16 shrink-0">{shortId(r.run_id)}</span>
                        <span className={cn("font-sans text-t2 font-medium w-16 shrink-0", rh.tone)}>{rh.label}</span>
                        <span className="ml-auto font-mono text-t1 text-muted-foreground whitespace-nowrap">{r.fills} 筆<span className="hidden sm:inline"> · {formatTimeframe(r.timeframe_ms)}</span></span>
                      </button>
                    );
                  })}
                </div>
              </Panel>
            </div>
          </div>
        </>
      )}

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
    </div>
  );
}

function DemoBotPage() {
  return (
    <AppShell>
      <DemoBotContent />
    </AppShell>
  );
}
