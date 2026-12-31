import { positionValueUsdt, positionSide } from "@/lib/format";
import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect } from "react";
import { Pause, Play, Cpu, Layers, ShieldCheck, Clock, Server } from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import { CorePortfolioPaperReconcilePanel } from "@/components/catos/core-portfolio-panels";
import { PulseBeacon } from "@/components/catos/pulse-beacon";
import { cn } from "@/lib/utils";
import { useInspectorStore } from "@/state/inspectorStore";
import { useCatStore } from "@/state/catStore";
import { ACTIVE_STATES, type BotViewDTO } from "@/contracts";
import { ACCOUNT_SOURCE_LABEL, BOT_STATE_LABEL, RECOVER_HINT, RISK_STATUS_META, useBotControls } from "@/components/catos/v0-bot-table";
import { formatClock, formatDateTime, formatDecimal, formatRatioPct, formatTimeframe, shortId, toneOf } from "@/lib/format";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

export const Route = createFileRoute("/bots")({
  head: () => ({
    meta: [
      { title: "實例監控 (Fleet) — catOS Quant Terminal" },
      { name: "description", content: "catOS 實例監控：本機模擬 Bot 的 run 狀態、合約持倉、風控期間損益與控制面事件。" },
      { property: "og:title", content: "實例監控 (Fleet) — catOS Quant Terminal" },
      { property: "og:description", content: "監控本機模擬策略實例的 run 狀態、合約持倉與風控期間損益。" },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary_large_image" },
    ],
  }),
  component: BotManagement,
});

type StatusKind = "running" | "stopped" | "error";

function statusKind(bot: BotViewDTO): StatusKind {
  if (ACTIVE_STATES.has(bot.state)) return "running";
  if (bot.state === "failed" || bot.state === "recovery_required") return "error";
  return "stopped";
}

const STATUS_META: Record<StatusKind, { text: string; dot: string }> = {
  running: { text: "text-up", dot: "bg-up" },
  stopped: { text: "text-muted-foreground", dot: "bg-muted-foreground" },
  error: { text: "text-down", dot: "bg-down" },
};

function positionText(bot: BotViewDTO, notional?: string | null) {
  if (bot.position === null) return "無帳戶觀測";
  if (/^-?0+(\.0*)?$/.test(bot.position)) return "Flat · 0.00 USDT";
  return `${positionSide(bot.position)} · ${positionValueUsdt(notional)}`;
}

function Row({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <span className="shrink-0 font-sans">{label}</span>
      <span className={cn("min-w-0 text-right font-semibold break-all", tone ?? "text-foreground")}>{value}</span>
    </div>
  );
}

export function BotsContent() {
  const positions = useCatStore((s) => s.positions);
  const bots = useCatStore((s) => s.bots);
  const risk = useCatStore((s) => s.risk);
  const killSwitch = useCatStore((s) => s.killSwitch);
  const summary = useCatStore((s) => s.summary);
  const strategies = useCatStore((s) => s.strategies);
  const connection = useCatStore((s) => s.connection);
  const mode = useCatStore((s) => s.mode);
  const selectedBotId = useInspectorStore((s) => s.selectedBotId);
  const selectBot = useInspectorStore((s) => s.selectBot);
  const controls = useBotControls();

  useEffect(() => {
    if (bots.length > 0 && !bots.some((b) => b.bot_id === selectedBotId)) selectBot(bots[0].bot_id);
  }, [bots, selectedBotId, selectBot]);

  const totalBots = bots.length;
  const runningBots = bots.filter((b) => statusKind(b) === "running").length;
  const stoppedBots = bots.filter((b) => statusKind(b) === "stopped").length;
  const errorBots = bots.filter((b) => statusKind(b) === "error").length;

  const selectedBot = bots.find((b) => b.bot_id === selectedBotId) ?? bots[0] ?? null;
  const botRisk = selectedBot && risk && risk.bot_id === selectedBot.bot_id ? risk : null;
  const strategy = selectedBot ? strategies.find((s) => s.strategy_id === selectedBot.strategy_id) ?? null : null;
  const statusMeta = botRisk ? RISK_STATUS_META[botRisk.derived.status] : null;

  const emptyText =
    connection.status === "mode_not_open" ? "此模式未開放（demo/live 不在 v1 範圍）"
    : connection.status === "unavailable" ? `模擬服務不可用：${connection.detail ?? "unknown"}`
    : connection.status === "error" ? `無法連線：${connection.detail ?? "network_error"}`
    : "等待模擬服務…";

  return (
    <div>
      {/* 頂部摘要條 */}
      <div className="panel mb-3 flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-xs font-mono">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
          <span className="font-mono text-t1 font-bold text-primary bg-primary/10 border border-primary/25 rounded px-1.5 py-0.5 uppercase tracking-wider whitespace-nowrap">FLEET</span>
          <span className="text-muted-foreground whitespace-nowrap">總數: <strong className="text-foreground">{totalBots}</strong></span>
          <span className="hidden sm:inline text-border">|</span>
          <span className="text-up font-bold inline-flex items-center gap-1 whitespace-nowrap"><PulseBeacon size={3.5} variant="up" /> 運行: {runningBots}</span>
          <span className="hidden sm:inline text-border">|</span>
          <span className="text-muted-foreground whitespace-nowrap">停止: <strong className="text-foreground">{stoppedBots}</strong></span>
          <span className="hidden sm:inline text-border">|</span>
          <span className={cn("font-bold whitespace-nowrap", errorBots > 0 ? "text-down" : "text-muted-foreground")}>異常: {errorBots}</span>
          <span className="hidden sm:inline text-border">|</span>
          <span className="text-muted-foreground whitespace-nowrap">風控期間損益: <strong className={cn("font-bold", toneOf(summary?.period_pnl))}>
            {formatDecimal(summary?.period_pnl, { sign: true, prefix: "$" })}</strong></span>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-t2 text-muted-foreground font-mono hidden md:inline">
            v1 固定 1 個登錄策略 · 1 Bot : 1 SWAP · {mode === "local" ? "本機模擬" : mode.toUpperCase()}
          </span>
        </div>
      </div>

      {/* 上：實例清單滿版（欄位不再被擠出卡外）；下：選中實例三欄等高明細（不再左表右長卡留黑洞） */}
      <section className="panel overflow-hidden mb-3">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5">
          <div className="flex items-center gap-2">
            <Server className="size-4 text-primary" />
            <h2 className="text-t4 font-semibold text-foreground">我的 Bot</h2>
            <span className="text-t1 font-mono text-muted-foreground">{totalBots} 個實例</span>
          </div>
          <span className="text-t2 text-muted-foreground">
            <span className="sm:hidden">表格往左滑可看部位。</span>下方可啟停，合成行情跑完會自動停止。
          </span>
        </header>
        <div className="overflow-x-auto custom-scrollbar">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-white/[0.06] text-t1 font-sans text-muted-foreground/85">
                {["狀態", "實例代號", "綁定策略", "獨佔合約", "當前部位", "期間損益", "權益", "操作"].map((h) => (
                  <th key={h} className={cn("px-3 py-2 font-medium whitespace-nowrap", (h === "期間損益" || h === "權益") && "text-right", h === "操作" && "text-right")}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.05]">
              {bots.length === 0 && (
                <tr><td colSpan={8} className="px-3 py-10 text-center text-muted-foreground font-sans">{emptyText}</td></tr>
              )}
              {bots.map((b) => {
                const kind = statusKind(b);
                const m = STATUS_META[kind];
                const isSelected = b.bot_id === selectedBot?.bot_id;
                const r = risk && risk.bot_id === b.bot_id ? risk : null;
                return (
                  <tr key={b.bot_id} onClick={() => selectBot(b.bot_id)}
                      className={cn("cursor-pointer transition-colors", isSelected ? "bg-white/[0.06]" : "hover:bg-white/[0.03]")}>
                    <td className="px-3 py-2.5">
                      <span className="flex items-center gap-1.5">
                        {kind === "running" ? <PulseBeacon size={4} variant="up" /> : <span className={cn("size-1.5 rounded-full", m.dot)} />}
                        <V2Tooltip label={b.state} side="top">
                          <span className={cn("text-t2 font-medium whitespace-nowrap", m.text)}>{BOT_STATE_LABEL[b.state] ?? b.state}</span>
                        </V2Tooltip>
                      </span>
                    </td>
                    <td className="font-mono px-3 py-2.5 text-foreground font-semibold whitespace-nowrap">{b.bot_id}</td>
                    <td className="px-3 py-2.5 text-muted-foreground text-t3 whitespace-nowrap">
                      <V2Tooltip label={`${b.strategy_id}@${b.strategy_version}`} side="top">
                        <div>
                          <span className="block leading-tight text-foreground/90">{b.strategy_name}</span>
                          <span className="block text-t1 font-mono leading-tight">{b.strategy_version}</span>
                        </div>
                      </V2Tooltip>
                    </td>
                    <td className="font-mono px-3 py-2.5 text-primary text-t3 font-semibold whitespace-nowrap">{b.inst_id ?? "不適用"} · {formatTimeframe(b.timeframe_ms)}</td>
                    <td className="font-mono px-3 py-2.5 text-foreground/90 text-t3 whitespace-nowrap">{positionText(b, positions.find((p) => p.bot_id === b.bot_id)?.notional)}</td>
                    <td className={cn("font-mono px-3 py-2.5 font-semibold text-t3 whitespace-nowrap text-right tabular-nums", toneOf(r?.derived.period_pnl))}>
                      {formatDecimal(r?.derived.period_pnl, { sign: true, prefix: "$" })}
                    </td>
                    <td className="font-mono px-3 py-2.5 text-foreground text-t3 whitespace-nowrap text-right tabular-nums">{formatDecimal(b.equity, { prefix: "$" }, "未啟動")}</td>
                    <td className="px-3 py-2.5" onClick={(e) => e.stopPropagation()}>
                      <span className="flex items-center justify-end gap-1.5">
                        <V2Tooltip label={controls.canStart ? "啟動新 run" : "目前不可啟動"} side="top">
                          <span className="inline-flex">
                            <button aria-label="啟動新 run"
                                    disabled={!controls.canStart || kind === "running" || controls.busy !== null}
                                    onClick={() => void controls.start(b)}
                                    className="touch-hit inline-flex size-7 items-center justify-center rounded border border-border text-up hover:border-up/60 hover:bg-up/10 transition-colors cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed">
                              <Play className="size-3" />
                            </button>
                          </span>
                        </V2Tooltip>
                        <V2Tooltip label={controls.canStop ? "完成當前事件後停止 run" : "目前不可停止"} side="top">
                          <span className="inline-flex">
                            <button aria-label="停止 run"
                                    disabled={!controls.canStop || kind !== "running" || controls.busy !== null}
                                    onClick={() => void controls.stop(b)}
                                    className="touch-hit inline-flex size-7 items-center justify-center rounded border border-border text-muted-foreground hover:border-primary/60 hover:bg-primary/10 transition-colors cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed">
                              <Pause className="size-3" />
                            </button>
                          </span>
                        </V2Tooltip>
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {controls.error && (
          <div className="px-4 py-2 text-t2 font-sans text-down border-t border-white/[0.06]">命令失敗：{controls.error}</div>
        )}
      </section>

      {selectedBot && (
        <div className="mb-3 grid grid-cols-1 lg:grid-cols-3 gap-3 items-stretch">
          {/* 1. 選中實例與本次 run */}
          <section className="panel flex flex-col overflow-hidden">
            <header className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5">
              <div className="flex items-center gap-2 min-w-0">
                <Cpu className="size-4 text-primary shrink-0" />
                <div className="min-w-0">
                  <h2 className="text-t4 font-semibold font-mono text-foreground truncate">{selectedBot.bot_id}</h2>
                  <p className="text-t1 text-muted-foreground font-mono break-words">{selectedBot.inst_id ?? "不適用"} · {selectedBot.strategy_name}</p>
                </div>
              </div>
              <span className={cn("px-2 py-0.5 rounded text-t2 font-medium bg-white/[0.06] whitespace-nowrap", STATUS_META[statusKind(selectedBot)].text)}>
                {BOT_STATE_LABEL[selectedBot.state] ?? selectedBot.state}
              </span>
            </header>
            <div className="flex-1 p-4 space-y-1.5 text-t2 text-muted-foreground font-mono">
              <div className="flex items-center justify-between font-sans text-t2 text-muted-foreground pb-1">
                <span className="inline-flex items-center gap-1.5"><Layers className="size-3.5 text-primary" />本次 run</span>
                <V2Tooltip label={selectedBot.current_run_id ?? ""} disabled={!selectedBot.current_run_id} side="top">
                  <span className="font-mono text-t1 text-primary">
                    {selectedBot.current_run_id ? `run ${shortId(selectedBot.current_run_id)}` : "無 run"} · 共 {selectedBot.run_count} 次
                  </span>
                </V2Tooltip>
              </div>
              <Row label="建立" value={formatDateTime(selectedBot.run_created_at_ms)} />
              <Row label="結束" value={formatDateTime(selectedBot.finished_at_ms)} />
              <Row label="Worker PID" value={selectedBot.worker_pid === null ? "不適用" : String(selectedBot.worker_pid)} />
              <Row label="帳戶來源" value={selectedBot.account_source ? ACCOUNT_SOURCE_LABEL[selectedBot.account_source] : "無帳戶觀測"} />
              <Row label="權益" value={formatDecimal(selectedBot.equity, { prefix: "$" }, "未啟動")} />
              <Row label="已實現 / 未實現" value={`${formatDecimal(selectedBot.realized_pnl, { sign: true }, "不適用")} / ${formatDecimal(selectedBot.unrealized_pnl, { sign: true }, "不適用")}`} />
              <Row label="手續費" value={formatDecimal(selectedBot.fees, { digits: 4 }, "不適用")} />
              <Row label="終態帶倉（僅顯示）" value={selectedBot.ownership_retained ? "是" : "否"} tone={selectedBot.ownership_retained ? "text-warn" : undefined} />
              <Row label="錯誤" value={selectedBot.error ?? "無"} tone={selectedBot.error ? "text-down" : undefined} />
              <Row label="製品雜湊" value={shortId(selectedBot.artifact_hash, 12)} />
              {strategy && <Row label="參數" value={Object.entries(selectedBot.parameters ?? {}).map(([k, v]) => `${k}=${String(v)}`).join(" · ") || "無"} />}
            </div>
          </section>

          {/* 2. 帳戶風控投影 */}
          <section className="panel flex flex-col overflow-hidden">
            <header className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5">
              <h2 className="inline-flex items-center gap-1.5 text-t4 font-semibold text-foreground"><ShieldCheck className="size-4 text-primary" />帳戶風控（R1 合成基準）</h2>
              {statusMeta ? (
                <span className={cn("px-1.5 py-0.5 rounded text-t1 font-semibold border whitespace-nowrap", killSwitch?.engaged ? "text-down" : statusMeta.className)}>
                  {killSwitch?.engaged ? "總開關已觸發 · 禁止啟動" : <>{statusMeta.label} · {killSwitch?.engaged === false && botRisk?.derived.can_increase ? "可增倉" : "禁增倉"}</>}
                </span>
              ) : (
                <span className="px-1.5 py-0.5 rounded text-t1 bg-white/[0.06] text-muted-foreground whitespace-nowrap">尚無觀測</span>
              )}
            </header>
            <div className="flex-1 p-4 space-y-3">
              {botRisk ? (
                <>
                  <div className="grid grid-cols-2 gap-px rounded-md overflow-hidden bg-white/[0.06]">
                    <div className="bg-surface p-2.5">
                      <span className="text-t1 text-muted-foreground block">風控期間損益</span>
                      <span className={cn("text-t4 font-mono font-semibold block tabular-nums", toneOf(botRisk.derived.period_pnl))}>{formatDecimal(botRisk.derived.period_pnl, { sign: true, prefix: "$" })}</span>
                      <span className="text-t1 font-mono text-muted-foreground block">{formatRatioPct(botRisk.derived.period_pnl_ratio)} · 基準 {formatDecimal(botRisk.basis?.equity, { prefix: "$" })}</span>
                    </div>
                    <div className="bg-surface p-2.5">
                      <span className="text-t1 text-muted-foreground block">有效槓桿</span>
                      <span className="text-t4 font-mono font-semibold text-foreground block tabular-nums">{formatDecimal(botRisk.derived.effective_leverage, { digits: 2 })}x</span>
                      <span className="text-t1 font-mono text-muted-foreground block">上限 {formatDecimal(botRisk.limits.leverage, { digits: 1 })}x · 單幣 {formatRatioPct(botRisk.limits.symbol_share, { sign: false })}</span>
                    </div>
                  </div>
                  <div className="space-y-1.5 text-t2 text-muted-foreground font-mono">
                    <Row label="含掛單最大部位價值 / 總額度" value={`${formatDecimal(botRisk.derived.notional, { prefix: "$" })} / ${formatDecimal(botRisk.derived.exposure_budget, { prefix: "$" })}`} />
                    <Row label="單幣預算上限" value={formatDecimal(botRisk.derived.symbol_budget, { prefix: "$" })} />
                    <Row label="模式 / 健康 / 階段" value={`${botRisk.mode} / ${botRisk.health} / ${botRisk.phase}`} />
                    <Row label="鎖存原因" value={botRisk.reasons.length ? botRisk.reasons.join(", ") : "無"} tone={botRisk.reasons.length ? "text-warn" : undefined} />
                    <Row label="Soft / Hard 日損門檻" value={`${formatRatioPct(botRisk.limits.soft_loss, { sign: false })} / ${formatRatioPct(botRisk.limits.hard_loss, { sign: false })}`} />
                    <Row label="基準起算（合成）" value={botRisk.basis ? formatDateTime(botRisk.basis.period_start_ms) : "尚無基準"} />
                    <Row label="觀測時點" value={`seq ${botRisk.seq} · ${formatClock(botRisk.time_ms)}`} />
                  </div>
                </>
              ) : (
                <p className="text-t2 text-muted-foreground">啟動模擬 run 後，這裡顯示每根已收盤 K 線的風控觀測。</p>
              )}
            </div>
          </section>

          {/* 3. 最近決策、保護與控制 */}
          <section className="panel flex flex-col overflow-hidden">
            <header className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5">
              <h2 className="text-t4 font-semibold text-foreground">最近決策與控制</h2>
              <span className="inline-flex items-center gap-1 text-t1 font-mono text-muted-foreground whitespace-nowrap">
                <Clock className="size-3 text-primary/80" />合成時間 {formatClock(selectedBot.last_synthetic_time_ms)}
              </span>
            </header>
            <div className="flex-1 p-4 flex flex-col gap-3">
              <div className="rounded-md bg-white/[0.03] px-3 py-2.5 space-y-1.5">
                <div className="font-mono text-t3 font-semibold text-foreground break-words">
                  {selectedBot.last_disposition ?? "尚無訊號"}{selectedBot.last_reason ? ` · ${selectedBot.last_reason}` : ""}
                </div>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-t1 font-mono text-muted-foreground">
                  <span className="whitespace-nowrap">K 線 <strong className="text-foreground">{selectedBot.bars}</strong> / 預熱 <strong className="text-foreground">{selectedBot.warmup_bars}</strong></span>
                  <span className="whitespace-nowrap">成交 <strong className="text-foreground">{selectedBot.fills}</strong></span>
                  <span className="whitespace-nowrap">標記價 <strong className="text-foreground">{formatDecimal(selectedBot.mark, { prefix: "$" })}</strong></span>
                </div>
                <div className="text-t1 font-mono text-muted-foreground">部位 <strong className="text-foreground">{positionText(selectedBot, positions.find((p) => p.bot_id === selectedBot.bot_id)?.notional)}</strong></div>
              </div>
              <div className="space-y-1.5 text-t2 text-muted-foreground">
                <div className="flex items-center justify-between">
                  <span>交易所端停損（P6）</span>
                  <V2Tooltip label="v1 本機模擬未配置 P6 保護" side="top">
                    <span className="text-foreground/80 font-medium">未啟用</span>
                  </V2Tooltip>
                </div>
                <div className="flex items-center justify-between">
                  <span>Kill-Switch 總開關</span>
                  <V2Tooltip label="在風控中心觸發或解除" side="top">
                    <Link to="/risk" className={cn("font-medium hover:underline", killSwitch?.engaged ? "text-down" : "text-ok")}>
                      {killSwitch === null ? "未連線" : killSwitch.engaged ? (selectedBot.active ? "已觸發 · 等待停止" : "已停止 · 原持倉保留") : "未觸發 · 前往風控中心"}
                    </Link>
                  </V2Tooltip>
                </div>
              </div>
              <div className="mt-auto flex flex-col gap-2">
                {statusKind(selectedBot) === "running" ? (
                  <button disabled={!controls.canStop || controls.busy !== null} onClick={() => void controls.stop(selectedBot)}
                          className="min-h-[36px] rounded-md border border-white/[0.12] bg-white/[0.04] hover:border-warn/50 hover:text-warn text-xs font-semibold text-foreground transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
                    {controls.busy ? "送出中…" : "停止 run（完成當前事件後停止）"}
                  </button>
                ) : controls.canRecover(selectedBot) ? (
                  <>
                    <p className="text-t2 text-warn">{RECOVER_HINT}。</p>
                    <button disabled={controls.busy !== null} onClick={() => void controls.recover(selectedBot)}
                            className="min-h-[36px] rounded-md border border-white/[0.12] bg-white/[0.04] hover:border-warn/50 hover:text-warn text-xs font-semibold text-foreground transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
                      {controls.busy ? "送出中…" : "確認釋放，之後可以重新啟動"}
                    </button>
                  </>
                ) : (
                  <button disabled={!controls.canStart || controls.busy !== null} onClick={() => void controls.start(selectedBot)}
                          className="min-h-[36px] rounded-md border border-primary/50 bg-primary/10 hover:bg-primary/20 text-xs font-semibold text-primary transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed">
                    {controls.busy ? "送出中…" : "啟動新 run"}
                  </button>
                )}
                <p className="text-t1 text-muted-foreground">重啟 Worker · 未接線（停止後再啟動就是新的 run）。</p>
              </div>
            </div>
          </section>
        </div>
      )}

      <CorePortfolioPaperReconcilePanel />
    </div>
  );
}

function BotManagement() {
  return (
    <AppShell>
      <BotsContent />
    </AppShell>
  );
}
