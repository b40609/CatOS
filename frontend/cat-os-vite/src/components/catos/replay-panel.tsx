import { useCallback, useEffect, useState } from "react";
import { Panel } from "@/components/catos/shell";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { revokeDemoBotApproval } from "@/adapters/demo-bot-api-adapter";
import { fetchReplayOverview } from "@/adapters/replay-api-adapter";
import type { ReplayApprovalDTO, ReplayOverviewDTO, ReplayRunDTO } from "@/contracts/replay";
import { describeDemoControlError } from "@/lib/demo-bot-schedule";
import { formatDateTimeWithYear, formatDecimal, formatTimeframe, shortId } from "@/lib/format";
import { cn } from "@/lib/utils";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

const POLL_MS = 2000;

const RUN_STATE: Record<ReplayRunDTO["state"], string> = {
  running: "重播中",
  completed: "完成",
  stopped: "已停止",
  failed: "失敗",
  unknown: "未知",
};

function params(value: Record<string, number>) {
  return Object.entries(value).map(([k, v]) => `${k} ${v}`).join(" · ");
}

function progress(run: ReplayRunDTO) {
  if (!run.bars) return "不適用";
  const pct = Math.floor((run.bars_done * 1000) / run.bars) / 10;
  return `${run.bars_done} / ${run.bars}（${pct}%）`;
}

/** Approval records (localhost UI or CLI approve/revoke) and read-only Bot replays. */
export function ReplayPanel({ onRevoked }: { onRevoked?: () => void } = {}) {
  const [data, setData] = useState<ReplayOverviewDTO | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<ReplayApprovalDTO | null>(null);
  const [revokeWord, setRevokeWord] = useState("");
  const [revokeBusy, setRevokeBusy] = useState(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);

  const loadOnce = useCallback(async (signal?: AbortSignal) => {
    const result = await fetchReplayOverview(signal);
    if (signal?.aborted) return;
    if (result.ok) {
      setData(result.data);
      setError(null);
    } else {
      setError(result.error);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const loop = async () => {
      await loadOnce(controller.signal);
      if (!controller.signal.aborted) {
        timer = setTimeout(loop, POLL_MS);
      }
    };
    void loop();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [loadOnce]);

  async function submitRevoke() {
    if (!revoking || revokeWord.trim() !== "撤銷") return;
    setRevokeBusy(true);
    setRevokeError(null);
    const res = await revokeDemoBotApproval(revoking.approval_id, revokeWord.trim());
    setRevokeBusy(false);
    if (!res.ok) {
      setRevokeError(describeDemoControlError(res.error, res.meta).headline);
      return;
    }
    setRevoking(null);
    setRevokeWord("");
    await loadOnce();
    onRevoked?.();
  }

  return (
    <Panel
      title="研究策略上 Bot · 核准與歷史重播"
      meta={<span className="label-xs">本機介面或 CLI 核准 · 重播由 CLI 執行</span>}
    >
      {!data ? (
        <p className="py-4 text-center font-mono text-xs text-muted-foreground">
          {error ? `無法讀取：${error}` : "讀取中…"}
        </p>
      ) : (
        <div className="space-y-3" data-testid="replay-panel">
          <div>
            <p className="label-xs mb-1">核准紀錄 · {data.approvals_state === "available" ? `${data.approvals.length} 筆` : "不可用"}</p>
            {data.approvals.length === 0 ? (
              <p className="text-t2 text-muted-foreground">
                尚無核准。可上 Bot 的研究策略：
                {data.eligible.map((e) => ` ${e.strategy_id}/${e.version}`).join("、")}
              </p>
            ) : (
              <dl className="space-y-px">
                {data.approvals.map((a) => (
                  <div key={a.approval_id} className="border-b border-border/60 py-1.5 text-xs last:border-0">
                    <div className="flex items-center justify-between gap-2">
                      <V2Tooltip label={a.approval_id} side="top">
                        <span className="num truncate font-semibold text-foreground">
                          {a.strategy_id} · {params(a.parameters)} · 合約數量 {a.quantity}
                        </span>
                      </V2Tooltip>
                      <div className="flex shrink-0 items-center gap-2">
                        <span
                          className={cn(
                            "num",
                            a.state === "active" && a.source === "current" ? "text-up" : "text-down",
                          )}
                        >
                          {a.state === "revoked" ? "已撤銷" : a.source === "current" ? "有效" : "來源已變更"}
                        </span>
                        {a.state === "active" && (
                          <button
                            type="button"
                            onClick={() => {
                              setRevoking(a);
                              setRevokeWord("");
                              setRevokeError(null);
                            }}
                            className="rounded border border-white/[0.1] px-2 py-0.5 text-t1 text-muted-foreground hover:border-down/50 hover:text-down cursor-pointer"
                          >
                            撤銷
                          </button>
                        )}
                      </div>
                    </div>
                    <div className="num mt-0.5 flex flex-wrap gap-x-3 text-t2 text-muted-foreground">
                      <span>{a.inst_id} · {formatTimeframe(a.timeframe_ms)} · 預熱 {a.warmup_bars}</span>
                      <span>本金 {formatDecimal(a.initial_balance, { prefix: "$", digits: 0 })}</span>
                      <V2Tooltip label={a.source_sha256} side="top">
                        <span>sha256 {shortId(a.source_sha256, 12)}</span>
                      </V2Tooltip>
                      <span>id {shortId(a.approval_id, 12)}</span>
                    </div>
                  </div>
                ))}
              </dl>
            )}
          </div>

          <div>
            <p className="label-xs mb-1">重播紀錄 · {data.runs.length} 筆</p>
            {data.runs.length === 0 ? (
              <p className="text-t2 text-muted-foreground">尚無重播</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs [&_th]:whitespace-nowrap [&_td]:whitespace-nowrap">
                  <thead>
                    <tr className="label-xs text-left">
                      <th className="py-1 pr-3 font-normal">run</th>
                      <th className="py-1 pr-3 font-normal">狀態</th>
                      <th className="py-1 pr-3 font-normal">進度</th>
                      <th className="py-1 pr-3 font-normal">成交</th>
                      <th className="py-1 pr-3 font-normal">期末權益</th>
                      <th className="py-1 pr-3 font-normal">一致性</th>
                      <th className="py-1 font-normal">資料到</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.runs.map((r) => (
                      <tr key={r.run_id} className="num border-t border-border/60">
                        <td className="py-1 pr-3">
                          <V2Tooltip label={`${r.strategy_id} ${params(r.parameters)} · ${r.dataset_id ?? ""}`} side="top">
                            <span>{shortId(r.run_id)}</span>
                          </V2Tooltip>
                          {!r.formal_approval && (
                            <V2Tooltip label={`核准檔：${r.approvals_path}`} side="top">
                              <span className="ml-1 text-down">測試核准</span>
                            </V2Tooltip>
                          )}
                        </td>
                        <td className="py-1 pr-3">
                          <V2Tooltip label={r.stop_reason ?? ""} disabled={!r.stop_reason} side="top">
                            <span>
                              {RUN_STATE[r.state] ?? r.state}
                              {r.stop_reason ? ` · ${r.stop_reason}` : ""}
                            </span>
                          </V2Tooltip>
                        </td>
                        <td className="py-1 pr-3">{progress(r)}</td>
                        <td className="py-1 pr-3">{r.fills ?? "不適用"}</td>
                        <td className="py-1 pr-3">{formatDecimal(r.final_equity, { prefix: "$" })}</td>
                        <td
                          className={cn(
                            "py-1 pr-3",
                            r.consistency?.passed === true ? "text-up" : r.consistency ? "text-down" : "text-muted-foreground",
                          )}
                        >
                          {r.consistency ? (r.consistency.passed ? "PASS（誤差 0）" : "FAIL") : "未比對"}
                        </td>
                        <td className="py-1">{formatDateTimeWithYear(r.last_time_ms)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          <V2Tooltip label={`核准檔：${data.approvals_path}`} side="top">
            <p className="text-t2 text-muted-foreground">{data.notice}</p>
          </V2Tooltip>
          {data.issues.length > 0 && <p className="text-t2 text-down">{data.issues.join("、")}</p>}
        </div>
      )}

      <Dialog open={revoking !== null} onOpenChange={(v) => { if (!v && !revokeBusy) setRevoking(null); }}>
        <DialogContent className="max-w-md" onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>撤銷策略核准</DialogTitle>
            <DialogDescription>
              撤銷後，執行中使用這筆核准（{shortId(revoking?.approval_id)} · {revoking?.strategy_id}）的 Bot 會在下一根 K 線前停止，不會自動平倉。
            </DialogDescription>
          </DialogHeader>
          <label className="space-y-1 text-xs">
            <span className="block text-muted-foreground">請親自輸入「撤銷」確認（AI 代理不得代填）</span>
            <input
              type="text"
              value={revokeWord}
              onChange={(e) => setRevokeWord(e.target.value)}
              placeholder="輸入「撤銷」"
              aria-label="撤銷確認字"
              disabled={revokeBusy}
              className="min-h-[44px] w-full rounded-xl border border-border bg-background px-3 text-base text-foreground sm:min-h-[38px] sm:text-sm"
            />
          </label>
          {revokeError && <p className="text-xs text-down" role="alert">{revokeError}</p>}
          <DialogFooter>
            <button
              type="button"
              onClick={() => setRevoking(null)}
              disabled={revokeBusy}
              className="min-h-[40px] rounded-xl border border-border px-3.5 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => void submitRevoke()}
              disabled={revokeBusy || revokeWord.trim() !== "撤銷"}
              className="min-h-[40px] rounded-xl border border-down/60 bg-down/15 px-3.5 text-xs font-semibold text-down hover:bg-down/25 disabled:opacity-40 cursor-pointer"
            >
              {revokeBusy ? "撤銷中…" : "確認撤銷核准"}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Panel>
  );
}
