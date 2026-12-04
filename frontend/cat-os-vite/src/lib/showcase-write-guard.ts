/**
 * 預覽資料模式的寫入防護（2026-12-04）。
 *
 * 12-04 00:21 三個方向策略在 1 秒內被連續暫停，研判是預覽畫面上的按鈕把請求送到真後端。
 * 預覽模式下畫面是假資料，任何會改狀態的 /api 請求都不該送出：這裡在瀏覽器端統一攔下
 * 非 GET／HEAD 的 /api 請求，直接回 423，讓呼叫端照一般錯誤流程顯示提示。
 */
import { isShowcaseMode } from '@/adapters/showcase-mode';

export const SHOWCASE_WRITE_BLOCKED = '預覽資料模式不會送出任何操作；請先在右上角切回即時資料';

function requestUrl(input: RequestInfo | URL): string {
  if (typeof input === 'string') return input;
  if (input instanceof URL) return input.href;
  return input.url;
}

function requestMethod(input: RequestInfo | URL, init?: RequestInit): string {
  if (init?.method) return init.method.toUpperCase();
  if (typeof Request !== 'undefined' && input instanceof Request) return input.method.toUpperCase();
  return 'GET';
}

export function isApiPath(url: string): boolean {
  try {
    const u = new URL(url, typeof window !== 'undefined' ? window.location.href : 'http://127.0.0.1/');
    return u.pathname.startsWith('/api/');
  } catch {
    return url.startsWith('/api/');
  }
}

let installed = false;

export function installShowcaseWriteGuard(): void {
  if (installed || typeof window === 'undefined' || typeof window.fetch !== 'function') return;
  installed = true;
  const original = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const method = requestMethod(input, init);
    if (method !== 'GET' && method !== 'HEAD' && isShowcaseMode() && isApiPath(requestUrl(input))) {
      return Promise.resolve(
        new Response(JSON.stringify({ detail: SHOWCASE_WRITE_BLOCKED }), {
          status: 423,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    }
    return original(input, init);
  };
}
