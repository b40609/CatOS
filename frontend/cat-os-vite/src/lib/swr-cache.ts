/**
 * 輕量全站記憶體 SWR（Stale-While-Revalidate）快取與併發請求去重層。
 *
 * 設計原則：
 * 1. 只快取成功結果；任何錯誤原樣拋出、絕不快取錯誤或偽造預設值。
 * 2. 相同 key 的併發請求自動共乘單一 in-flight Promise（避免切頁瞬間重複打同一端點）。
 * 3. 支援同步 getCached()，讓 React 元件初始 state 0ms 直接命中快取、零「載入中」閃爍。
 * 4. 內建 LRU 筆數上限，避免長時間開盤記憶體無上限增長。
 */

interface CacheEntry<T> {
  value: T;
  fetchedAt: number;
}

const DEFAULT_MAX_ENTRIES = 120;

const cache = new Map<string, CacheEntry<unknown>>();
const inflight = new Map<string, Promise<unknown>>();

function touchLru(key: string, entry: CacheEntry<unknown>, maxEntries = DEFAULT_MAX_ENTRIES) {
  if (cache.has(key)) cache.delete(key);
  cache.set(key, entry);
  while (cache.size > maxEntries) {
    const oldestKey = cache.keys().next().value;
    if (oldestKey === undefined) break;
    cache.delete(oldestKey);
  }
}

/** 同步取得快取資料；若指定 maxAgeMs 且已過期則回傳 undefined。 */
export function getCached<T>(key: string, maxAgeMs?: number): T | undefined {
  const entry = cache.get(key);
  if (!entry) return undefined;
  if (maxAgeMs !== undefined && Date.now() - entry.fetchedAt > maxAgeMs) {
    return undefined;
  }
  return entry.value as T;
}

/** 同步取得快取資料與時間戳（即使超過 TTL 仍可用作 stale-while-revalidate 初始顯示）。 */
export function getCachedEntry<T>(key: string): CacheEntry<T> | undefined {
  return cache.get(key) as CacheEntry<T> | undefined;
}

export function setCached<T>(key: string, value: T, maxEntries = DEFAULT_MAX_ENTRIES): void {
  touchLru(key, { value, fetchedAt: Date.now() }, maxEntries);
}

/** 清除完全符合或符合前綴的快取（例如寫入操作後呼叫 invalidateCache("research:runs")）。 */
export function invalidateCache(prefixOrKey: string): void {
  for (const k of [...cache.keys()]) {
    if (k === prefixOrKey || k.startsWith(prefixOrKey)) {
      cache.delete(k);
    }
  }
}

export function clearAllCache(): void {
  cache.clear();
  inflight.clear();
}

export interface SwrFetchOptions {
  /** 快取有效時間（毫秒）。於期限內重複請求直接 0ms 回傳快取。 */
  ttlMs?: number;
  /** 強制繞過快取重新向後端請求，並以新結果刷新快取。 */
  force?: boolean;
  /** 若呼叫端提供 AbortSignal，取消只拒絕該次等待，不連累其他共乘同 key 的請求。 */
  signal?: AbortSignal;
  /** LRU 上限 */
  maxEntries?: number;
}

function withAbort<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise;
  if (signal.aborted) {
    const err = new Error("Aborted");
    err.name = "AbortError";
    return Promise.reject(err);
  }
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => {
      const err = new Error("Aborted");
      err.name = "AbortError";
      reject(err);
    };
    signal.addEventListener("abort", onAbort, { once: true });
    promise.then(
      (val) => {
        signal.removeEventListener("abort", onAbort);
        resolve(val);
      },
      (err) => {
        signal.removeEventListener("abort", onAbort);
        reject(err);
      },
    );
  });
}

/**
 * 帶 TTL 與併發去重的快取抓取。
 * - 若有有效快取且 !force，直接回傳快取（0ms）。
 * - 若已有相同 key 正在請求且 !force，共乘同一個 Promise。
 * - 請求成功自動寫入快取；失敗則原樣拋出，不覆寫既有快取。
 */
export function swrFetch<T>(
  key: string,
  fetcher: () => Promise<T>,
  options: SwrFetchOptions = {},
): Promise<T> {
  const { ttlMs = 15_000, force = false, signal, maxEntries = DEFAULT_MAX_ENTRIES } = options;

  if (signal?.aborted) {
    const err = new Error("Aborted");
    err.name = "AbortError";
    return Promise.reject(err);
  }

  if (!force) {
    const hit = getCached<T>(key, ttlMs);
    if (hit !== undefined) {
      return Promise.resolve(hit);
    }
    const existing = inflight.get(key) as Promise<T> | undefined;
    if (existing) {
      return withAbort(existing, signal);
    }
  }

  const req = fetcher()
    .then((data) => {
      setCached(key, data, maxEntries);
      return data;
    })
    .finally(() => {
      if (inflight.get(key) === req) {
        inflight.delete(key);
      }
    });

  inflight.set(key, req);
  return withAbort(req, signal);
}
