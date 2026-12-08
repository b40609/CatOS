import { useState } from "react";
import { cn } from "@/lib/utils";
import { useCatStore } from "@/state/catStore";
import { stateAdapter } from "@/state/stateAdapter";
import { shortId } from "@/lib/format";
import { V2Tooltip } from "@/v2/components/V2Tooltip";

/**
 * 頂部關鍵異常提示條：正常運行時零雜訊（環境與槽位已整合進右上環境膠囊），
 * 僅在對照模式、來源變更需重啟、服務異常或命令結果未知時主動浮出警示與操作。
 */
export function SimulationStatusStrip({ className }: { className?: string }) {
  const service = useCatStore((s) => s.service);
  const connStatus = useCatStore((s) => s.connection.status);
  const connDetail = useCatStore((s) => s.connection.detail);
  const pending = useCatStore((s) => s.pendingCommand);
  const [busy, setBusy] = useState(false);

  const retry = async () => {
    setBusy(true);
    try {
      await stateAdapter.retryPendingCommand();
    } catch {
      /* recorded in command history */
    } finally {
      setBusy(false);
    }
  };

  const hasConnectionIssue =
    connStatus === "error" || connStatus === "unavailable";
  const hasAlert =
    hasConnectionIssue ||
    Boolean(service?.restart_required) ||
    Boolean(service?.unavailable_reason) ||
    Boolean(pending);

  if (!hasAlert) return null;

  return (
    <div className={cn("flex items-center gap-2 text-t2 whitespace-nowrap min-w-0", className)}>
      {hasConnectionIssue && (
        <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/35 bg-rose-500/12 px-2.5 py-1 text-rose-300 font-medium">
          <span className="size-1.5 rounded-full bg-rose-400" />
          {connStatus === "unavailable" ? "服務不可用" : "連線錯誤"}
          {connDetail ? ` · ${connDetail}` : ""}
        </span>
      )}

      {service?.restart_required && (
        <V2Tooltip label={`loaded ${shortId(service.build_id)} ≠ current ${shortId(service.current_build_id)}`} side="bottom">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-amber-500/12 px-2.5 py-1 text-amber-300 font-medium">
            來源已變更 · 需重啟服務
          </span>
        </V2Tooltip>
      )}

      {service?.unavailable_reason && (
        <span className="inline-flex items-center rounded-full border border-rose-500/35 bg-rose-500/12 px-2.5 py-1 text-rose-300 font-medium">
          {service.unavailable_reason}
        </span>
      )}

      {pending && (
        <V2Tooltip label={`request_id ${pending.body.request_id} 已送出但未收到回應；重送使用同一 request_id`} side="bottom">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-amber-500/12 px-2.5 py-1 text-amber-200">
            <span>命令結果未知 ({pending.command_type})</span>
            <button
              type="button"
              disabled={busy}
              onClick={() => void retry()}
              className="underline underline-offset-2 hover:text-white disabled:opacity-50 cursor-pointer"
            >
              重送
            </button>
            <button
              type="button"
              onClick={() => stateAdapter.discardPendingCommand()}
              className="underline underline-offset-2 hover:text-white cursor-pointer"
            >
              捨棄
            </button>
          </span>
        </V2Tooltip>
      )}
    </div>
  );
}
