/**
 * Kill-Switch control (work package B, docs/wp-b-kill-switch-proposal.md).
 *
 * - Kill: anyone, after a confirm dialog with a reason. Every local-sim run
 *   (including CLI replays) stops before its next bar and no new run starts.
 *   Nothing is flattened in local-sim; the Bot ledger latches manual_kill.
 * - 解除: the user only, with a reason and the typed confirmation word. It only
 *   lets new runs start; killed runs stay stopped. Agents must not clear it.
 */
import { useState } from "react";
import { OctagonX, ShieldCheck, Unlock } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { ResearchApiError } from "@/adapters/research-api-adapter";
import { stateAdapter } from "@/state/stateAdapter";
import { useCatStore } from "@/state/catStore";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const ERROR_TEXT: Record<string, string> = {
  simulation_run_active: "還有 run 在跑，等它停下後再解除",
  kill_switch_confirmation_required: "確認字不符",
  kill_switch_reason_invalid: "原因要填 1 到 200 個字",
  kill_switch_not_engaged: "目前沒有觸發",
  request_id_conflict: "這個請求編號已用於另一個動作，請重新開啟對話框",
  page_version_mismatch_reload_required: "服務已更新，請重新整理頁面",
  service_instance_mismatch: "服務已重啟，請重新整理頁面",
  network_error: "沒有收到回應，請先確認狀態再重試",
  kill_switch_file_truncated: "紀錄檔被截斷，不能寫入；已視同觸發，所有 run 會停",
  kill_switch_chain_broken: "紀錄檔內容被改過，不能寫入；已視同觸發，所有 run 會停",
  kill_switch_file_unavailable: "讀不到紀錄檔；已視同觸發，所有 run 會停",
  kill_switch_file_busy: "紀錄檔正被其他程式寫入，請再按一次",
  kill_switch_last_engage_mismatch: "最近一次觸發與備查紀錄不符，總開關可能遺失了停機指令",
  kill_switch_write_failed: "停機紀錄寫入失敗，已留下停止標記。請核對各程序與持倉，修好磁碟或檔案權限後再操作",
  kill_switch_stop_not_persisted: "磁碟無法記錄停止，只有本程序已鎖定。其他程序和重啟後可能繼續交易！請立即逐一確認停機，修復儲存後再按 Kill",
  kill_switch_recovery_failed: "無法完成備份或解除，請檢查磁碟空間、檔案鎖與權限，重新確認狀態後再試",
  kill_switch_anchor_invalid: "總開關的備查紀錄不完整",
  kill_switch_anchor_unavailable: "讀不到總開關的備查紀錄",
};

function actorLabel(actor: string): string {
  return actor === "cli" ? "終端機" : actor === "demo-bot" ? "模擬盤 Bot（Hard 日損）" : "介面";
}

function errorText(err: unknown): string {
  const detail = err instanceof ResearchApiError ? err.detail : "network_error";
  return ERROR_TEXT[detail] ?? detail;
}

function stamp(iso: string | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? formatDateTime(ms) : iso;
}

export function KillSwitchPanel({ compact = false }: { compact?: boolean }) {
  const kill = useCatStore((s) => s.killSwitch);
  const mode = useCatStore((s) => s.mode);
  const [dialog, setDialog] = useState<"engage" | "clear" | null>(null);
  const [reason, setReason] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const word = kill?.confirm_word ?? "解除";
  const engaged = kill?.engaged ?? false;
  const available = mode === "local" && kill !== null;

  function open(kind: "engage" | "clear") {
    setDialog(kind);
    setReason("");
    setConfirm("");
    setError(null);
  }

  async function submit() {
    if (!dialog) return;
    setBusy(true);
    setError(null);
    try {
      if (dialog === "engage") await stateAdapter.engageKill(reason.trim());
      else await stateAdapter.clearKill(reason.trim(), confirm);
      setDialog(null);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const reasonOk = reason.trim().length >= 1 && reason.trim().length <= 200;
  const canSubmit = !busy && reasonOk && (dialog === "engage" || confirm === word);
  const last = kill?.engaged_record ?? null;

  return (
    <div className={cn("font-mono text-t2", compact ? "space-y-1.5" : "space-y-3")} data-testid="kill-switch-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {engaged ? <OctagonX className="size-4 text-red-400" /> : <ShieldCheck className="size-4 text-emerald-400" />}
          <span className={cn("font-bold", engaged ? "text-red-400" : "text-emerald-400")} data-testid="kill-switch-state">
            {!available ? "未連線" : engaged ? "Kill-Switch 已觸發" : "Kill-Switch 未觸發"}
          </span>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={!available || (engaged && !kill?.error)}
            onClick={() => open("engage")}
            className="flex h-7 items-center rounded border border-red-500/60 bg-red-500/10 px-3 text-xs font-semibold text-red-300 hover:bg-red-500/20 cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
          >
            <OctagonX className="mr-1 size-3.5" /> Kill
          </button>
          <button
            type="button"
            disabled={!available || !engaged}
            onClick={() => open("clear")}
            className="flex h-7 items-center rounded border border-border/80 bg-secondary/60 px-3 text-xs font-semibold text-foreground hover:bg-secondary cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Unlock className="mr-1 size-3.5" /> {word}
          </button>
        </div>
      </div>

      {!available ? (
        <p className="text-amber-400">
          介面讀不到總開關狀態。要緊急停止，在專案資料夾的終端機執行：
          <code className="ml-1 text-foreground">.venv\Scripts\python.exe -m catos.cli kill engage --reason "原因"</code>
        </p>
      ) : kill?.error ? (
        <p className="text-amber-400">
          {ERROR_TEXT[kill.error] ?? kill.error}。系統視同已觸發，禁止啟動新 run。請核對模擬盤的部位和掛單，確認是否已平倉。
          勿刪檔解鎖。確認安全後按「復原並解除」，系統會先備份異常紀錄。
          {(kill.error === "kill_switch_file_missing" || kill.error === "kill_switch_file_empty") &&
            "紀錄檔遺失或變空時，可以再按 Kill 寫入新的觸發紀錄。"}
        </p>
      ) : engaged && last ? (
        <p className="text-muted-foreground">
          {stamp(last.created_at as string)} 由 {actorLabel(last.actor as string)} 觸發：{last.reason as string}。
          已禁止啟動新 run。運行中的本機模擬會在下一根 K 線前停止，原持倉保留。
        </p>
      ) : (
        <p className="text-muted-foreground">
          按下後，所有本機模擬 run（含終端機的歷史重播）在下一根 K 線前停止，並禁止啟動新 run。只能由你人工解除。
        </p>
      )}

      {!compact && kill && kill.recent.length > 0 && (
        <div className="space-y-0.5 border-t border-border/40 pt-2 text-t1 text-muted-foreground">
          {kill.recent.slice(0, 5).map((record) => (
            <div key={record.record_id} className="flex gap-2">
              <span className="w-32 shrink-0">{stamp(record.created_at)}</span>
              <span className={cn("w-10 shrink-0", record.action === "engage" ? "text-red-400" : "text-emerald-400")}>
                {record.action === "engage" ? "觸發" : "解除"}
              </span>
              <span className="w-12 shrink-0">{actorLabel(record.actor)}</span>
              <V2Tooltip label={record.reason} disabled={!record.reason} side="top">
                <span className="truncate">{record.reason}</span>
              </V2Tooltip>
            </div>
          ))}
        </div>
      )}

      <Dialog open={dialog !== null} onOpenChange={(value) => { if (!value && !busy) setDialog(null); }}>
        <DialogContent className="max-w-md font-mono" onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>{dialog === "engage" ? "觸發 Kill-Switch" : word + " Kill-Switch"}</DialogTitle>
            <DialogDescription>
              {dialog === "engage"
                ? "所有本機模擬 run 會在下一根 K 線前停止，帳本鎖存 manual_kill，新 run 無法啟動。本機模擬不會平倉。"
                : kill?.error
                  ? "先確認所有程序已停止，並核對部位和掛單。系統會備份原檔、重建停機紀錄再解除。其他風控鎖仍保留。"
                  : "解除後可以再啟動新的 run。已被停止的 run 不會恢復，它們的帳本仍鎖存。"}
            </DialogDescription>
          </DialogHeader>
          <label className="space-y-1 text-t2">
            <span className="block text-muted-foreground">原因（必填）</span>
            <input
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              maxLength={200}
              autoFocus
              aria-label="原因"
              className="h-8 w-full rounded border border-border bg-background px-2 text-xs text-foreground"
            />
          </label>
          {dialog === "clear" && (
            <label className="space-y-1 text-t2">
              <span className="block text-muted-foreground">輸入「{word}」確認</span>
              <input
                value={confirm}
                onChange={(event) => setConfirm(event.target.value)}
                aria-label="確認字"
                className="h-8 w-full rounded border border-border bg-background px-2 text-xs text-foreground"
              />
            </label>
          )}
          {error && <p className="text-t2 text-amber-400" role="alert">{error}</p>}
          <DialogFooter>
            <button
              type="button"
              onClick={() => setDialog(null)}
              disabled={busy}
              className="h-8 rounded border border-border/80 px-3 text-xs text-muted-foreground hover:bg-secondary cursor-pointer disabled:opacity-40"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => void submit()}
              disabled={!canSubmit}
              className={cn(
                "h-8 rounded border px-3 text-xs font-semibold cursor-pointer disabled:cursor-not-allowed disabled:opacity-40",
                dialog === "engage"
                  ? "border-red-500/60 bg-red-500/15 text-red-300 hover:bg-red-500/25"
                  : "border-primary/50 bg-primary/10 text-primary hover:bg-primary/20",
              )}
            >
              {busy ? "送出中…" : dialog === "engage" ? "確認觸發" : "確認解除"}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
