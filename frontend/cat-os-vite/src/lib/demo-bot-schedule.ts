/**
 * Human-readable timeframe, next-decision countdown and error guidance helpers
 * for the OKX Demo Bot localhost approval & launch workflow.
 */
import { formatDateTime } from '@/lib/format';

const TIMEFRAME_ZH: Record<number, string> = {
  300_000: '5 分鐘線',
  900_000: '15 分鐘線',
  3_600_000: '1 小時線',
  14_400_000: '4 小時線',
  86_400_000: '日線（1D UTC）',
};

const TAIPEI_OFFSET_MS = 8 * 3_600_000;
const DAY_MS = 86_400_000;

export function formatTimeframeZh(ms: number | null | undefined): string {
  if (!ms) return '不適用';
  if (TIMEFRAME_ZH[ms]) return TIMEFRAME_ZH[ms];
  if (ms % DAY_MS === 0) return `${ms / DAY_MS} 日線`;
  if (ms % 3_600_000 === 0) return `${ms / 3_600_000} 小時線`;
  if (ms % 60_000 === 0) return `${ms / 60_000} 分鐘線`;
  return `${ms}ms`;
}

function taipeiDayIndex(ms: number): number {
  return Math.floor((ms + TAIPEI_OFFSET_MS) / DAY_MS);
}

function formatClockHM(ms: number): string {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Taipei',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(new Date(ms));
  const h = parts.find((p) => p.type === 'hour')?.value ?? '00';
  const m = parts.find((p) => p.type === 'minute')?.value ?? '00';
  return `${h}:${m}`;
}

export interface NextDecisionDisplay {
  label: string;
  countdown: string;
  exact: string;
}

/**
 * Formats the next strategy decision timestamp in Asia/Taipei alongside a concise countdown.
 */
export function formatNextDecision(
  nextMs: number | null | undefined,
  nowMs: number = Date.now(),
): NextDecisionDisplay | null {
  if (nextMs === null || nextMs === undefined || !Number.isFinite(nextMs)) return null;
  const exact = `${formatDateTime(nextMs)}（台北）`;
  const dayDiff = taipeiDayIndex(nextMs) - taipeiDayIndex(nowMs);
  const hm = formatClockHM(nextMs);
  const label =
    dayDiff === 0
      ? `今日 ${hm}（台北）`
      : dayDiff === 1
        ? `明天 ${hm}（台北）`
        : exact;
  const deltaMs = nextMs - nowMs;
  if (deltaMs <= 0) {
    return { label, countdown: '即將收盤判斷', exact };
  }
  const totalMin = Math.max(1, Math.ceil(deltaMs / 60_000));
  const hours = Math.floor(totalMin / 60);
  const mins = totalMin % 60;
  const countdown =
    hours >= 1
      ? mins > 0
        ? `約 ${hours} 小時 ${mins} 分後`
        : `約 ${hours} 小時後`
      : `約 ${totalMin} 分鐘後`;
  return { label, countdown, exact };
}

const ERROR_GUIDANCE: Record<string, string> = {
  confirmation_required: '確認字不符，請完整輸入「啟動模擬盤」後再送出。',
  revoke_confirmation_required: '確認字不符，請輸入「撤銷」後再送出。',
  preflight_expired_or_invalid: '本次預檢憑證已過期或已使用，請按「重新檢查」後再確認啟動。',
  approval_changed_recheck_required: '預檢時沿用的核准已遭撤銷或變更，請先「重新檢查」再決定是否重新核准並啟動。',
  strategy_source_changed_recheck_required: '磁碟上的策略檔案在預檢後被修改了，請先「重新檢查」最新雜湊。',
  source_changed_restart_required: 'CatOS 後端程式碼已更新，請重啟本機服務並重新整理頁面。',
  service_instance_mismatch: '本機服務已重啟，請重新整理頁面以同步最新狀態。',
  page_version_mismatch_reload_required: '介面版本與本機服務不一致，請重新整理頁面。',
  demo_bot_already_running: '目前已有模擬盤 Bot 正在運行，同一 OKX 帳戶一次只能跑一個。',
  demo_bot_launch_in_progress: '另一筆啟動請求正在處理中，請稍候片刻。',
  kill_switch_engaged: 'Kill-Switch 目前處於觸發狀態，請先至風險頁解除後再啟動。',
  demo_bot_start_failed: '模擬盤 Bot 啟動時中止，請檢視下方原因與紀錄排除後重試。',
  demo_bot_origin_mismatch: '僅允許從本機 127.0.0.1 CatOS 介面送出此請求。',
  network_error: '無法連線到本機 CatOS 服務（127.0.0.1:8770），請確認服務是否仍在運行。',
};

export function describeDemoControlError(
  detail: string,
  extra?: { stop_reason?: string | null; stop_hint?: string | null; log_tail?: string | null },
): { headline: string; detailText: string | null } {
  const base = ERROR_GUIDANCE[detail] ?? (detail.startsWith('invalid_profile:')
    ? `部署參數不符規則（${detail.slice('invalid_profile:'.length)}）`
    : detail.startsWith('disaster_stop_invalid')
      ? '保底停損比例格式不正確，請輸入 0 到 49 之間的百分比。'
      : `操作失敗：${detail}`);
  const parts: string[] = [];
  if (extra?.stop_hint) parts.push(extra.stop_hint);
  else if (extra?.stop_reason) parts.push(`停止原因：${extra.stop_reason}`);
  if (extra?.log_tail) parts.push(extra.log_tail);
  return {
    headline: base,
    detailText: parts.length > 0 ? parts.join('\n') : null,
  };
}
