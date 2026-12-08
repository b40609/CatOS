/**
 * 輕量全站記憶體 SWR（Stale-While-Revalidate）快取、併發請求去重與可選 sessionStorage 唯讀瞬顯鏡像層。
 *
 * 設計原則：
 * 1. 只快取成功結果；任何錯誤原樣拋出、絕不快取錯誤或偽造預設值。
 * 2. 相同 key 的併發請求自動共乘單一 in-flight Promise（避免切頁瞬間重複打同一端點）。
 * 3. 支援同步 getCached() 與可選 sessionStorage 鏡像（persistKey），讓 F5 重整或手機喚醒第 1 幀 0ms 瞬顯上次真實數據，
 *    並於背景強制靜默換新（絕不卡在過期快照）。
 * 4. 嚴格安全邊界：含 schema 版本號、單筆體積上限保護、QuotaExceededError 容錯、寫入失效或切換預覽模式立即清除；
 *    僅用於純唯讀展示端點，絕不存憑證、一次性 token 或敏感操作狀態。
 */
import { isShowcaseMode, subscribeShowcaseMode } from "@/adapters/showcase-mode";

interface CacheEntry<T> {
  value: T;
  fetchedAt: number;
}

interface PersistedEnvelope<T> {
  v: number;
  ts: number;
  data: T;
}

export const SWR_PERSIST_SCHEMA_VERSION = 1;
export const SWR_PERSIST_PREFIX = "catos:swr:v1:";
export const DEFAULT_MAX_PERSIST_CHARS = 250_000;
const DEFAULT_MAX_PERSIST_STALE_MS = 12 * 3600_000;
const DEFAULT_MAX_ENTRIES = 120;

const cache = new Map<string, CacheEntry<unknown>>();
const inflight = new Map<string, Promise<unknown>>();
const keyToPersistKey = new Map<string, string>();
/** 剛從 sessionStorage 水合、尚未在本次頁面生命週期向後端校準過的 key */
const hydratedNeedsRevalidate = new Set<string>();

function getSessionStorageSafe(): Storage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage ?? null;
  } catch {
    return null;
  }
}

export function clearPersistedCache(prefix = ""): void {
  const storage = getSessionStorageSafe();
  if (!storage) return;
  try {
    const targetPrefix = SWR_PERSIST_PREFIX + prefix;
    const toRemove: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const k = storage.key(i);
      if (k && k.startsWith(targetPrefix)) {
        toRemove.push(k);
      }
    }
    for (const k of toRemove) {
      storage.removeItem(k);
    }
  } catch {
    // 忽略受限環境的 storage 例外
  }
}

export function removePersistedSnapshot(persistKey: string): void {
  const storage = getSessionStorageSafe();
  if (!storage) return;
  try {
    storage.removeItem(SWR_PERSIST_PREFIX + persistKey);
  } catch {
    // 忽略受限環境的 storage 例外
  }
}

export function readPersistedSnapshot<T>(
  persistKey: string,
  maxStaleMs = DEFAULT_MAX_PERSIST_STALE_MS,
): { value: T; fetchedAt: number } | undefined {
  if (isShowcaseMode()) return undefined;
  const storage = getSessionStorageSafe();
  if (!storage) return undefined;
  const storageKey = SWR_PERSIST_PREFIX + persistKey;
  try {
    const raw = storage.getItem(storageKey);
    if (!raw) return undefined;
    if (raw.length > DEFAULT_MAX_PERSIST_CHARS * 2) {
      storage.removeItem(storageKey);
      return undefined;
    }
    const parsed = JSON.parse(raw) as Partial<PersistedEnvelope<T>> | null;
    if (
      !parsed ||
      typeof parsed !== "object" ||
      parsed.v !== SWR_PERSIST_SCHEMA_VERSION ||
      typeof parsed.ts !== "number" ||
      !Number.isFinite(parsed.ts) ||
      parsed.data === undefined
    ) {
      storage.removeItem(storageKey);
      return undefined;
    }
    if (maxStaleMs > 0 && Date.now() - parsed.ts > maxStaleMs) {
      storage.removeItem(storageKey);
      return undefined;
    }
    return { value: parsed.data, fetchedAt: parsed.ts };
  } catch {
    try {
      storage.removeItem(storageKey);
    } catch {
      // ignore
    }
    return undefined;
  }
}

export function writePersistedSnapshot<T>(
  persistKey: string,
  value: T,
  maxChars = DEFAULT_MAX_PERSIST_CHARS,
  ts = Date.now(),
): boolean {
  if (isShowcaseMode()) return false;
  const storage = getSessionStorageSafe();
  if (!storage) return false;
  const storageKey = SWR_PERSIST_PREFIX + persistKey;
  try {
    const envelope: PersistedEnvelope<T> = {
      v: SWR_PERSIST_SCHEMA_VERSION,
      ts,
      data: value,
    };
    const serialized = JSON.stringify(envelope);
    if (serialized.length > maxChars) {
      return false;
    }
    try {
      storage.setItem(storageKey, serialized);
      return true;
    } catch {
      // QuotaExceededError：清除本命名空間舊鏡像後重試一次，絕不拋錯干擾執行緒
      clearPersistedCache();
      storage.setItem(storageKey, serialized);
      return true;
    }
  } catch {
    return false;
  }
}

// 切換預覽模式（開啟或關閉）時立即清除 sessionStorage 鏡像，杜絕假資料與真實帳本交叉污染
subscribeShowcaseMode(() => {
  clearPersistedCache();
  hydratedNeedsRevalidate.clear();
});

function touchLru(key: string, entry: CacheEntry<unknown>, maxEntries = DEFAULT_MAX_ENTRIES) {
  if (cache.has(key)) cache.delete(key);
  cache.set(key, entry);
  while (cache.size > maxEntries) {
    const oldestKey = cache.keys().next().value;
    if (oldestKey === undefined) break;
    cache.delete(oldestKey);
  }
}

/**
 * 同步取得快取資料：
 * - 優先命中記憶體快取（若指定 maxAgeMs 且過期則回傳 undefined）。
 * - 若記憶體尚未載入且提供 persistKey，自動從 sessionStorage 水合上次唯讀快照（第 1 幀 0ms 瞬顯），
 *   並標記需在背景 swrFetch 靜默換新。
 */
export function getCached<T>(key: string, maxAgeMs?: number, persistKey?: string): T | undefined {
  const entry = cache.get(key);
  if (entry) {
    if (maxAgeMs !== undefined && Date.now() - entry.fetchedAt > maxAgeMs) {
      return undefined;
    }
    return entry.value as T;
  }
  const targetPersist = persistKey ?? keyToPersistKey.get(key);
  if (targetPersist) {
    keyToPersistKey.set(key, targetPersist);
    const hydrated = readPersistedSnapshot<T>(targetPersist, maxAgeMs ?? DEFAULT_MAX_PERSIST_STALE_MS);
    if (hydrated) {
      touchLru(key, hydrated);
      hydratedNeedsRevalidate.add(key);
      return hydrated.value;
    }
  }
  return undefined;
}

/** 同步取得快取資料與時間戳（即使超過 TTL 仍可用作 stale-while-revalidate 初始顯示）。 */
export function getCachedEntry<T>(key: string, persistKey?: string): CacheEntry<T> | undefined {
  const existing = cache.get(key) as CacheEntry<T> | undefined;
  if (existing) return existing;
  if (persistKey) {
    getCached<T>(key, undefined, persistKey);
    return cache.get(key) as CacheEntry<T> | undefined;
  }
  return undefined;
}

export function setCached<T>(
  key: string,
  value: T,
  maxEntries = DEFAULT_MAX_ENTRIES,
  persistKey?: string,
  maxPersistChars = DEFAULT_MAX_PERSIST_CHARS,
): void {
  touchLru(key, { value, fetchedAt: Date.now() }, maxEntries);
  hydratedNeedsRevalidate.delete(key);
  const targetPersist = persistKey ?? keyToPersistKey.get(key);
  if (targetPersist) {
    keyToPersistKey.set(key, targetPersist);
    writePersistedSnapshot(targetPersist, value, maxPersistChars);
  }
}

/** 清除完全符合或符合前綴的快取（同步清除記憶體與對應 sessionStorage 鏡像）。 */
export function invalidateCache(prefixOrKey: string): void {
  for (const k of [...cache.keys()]) {
    if (k === prefixOrKey || k.startsWith(prefixOrKey)) {
      cache.delete(k);
      hydratedNeedsRevalidate.delete(k);
      const pk = keyToPersistKey.get(k);
      if (pk) removePersistedSnapshot(pk);
    }
  }
  for (const [k, pk] of keyToPersistKey.entries()) {
    if (k === prefixOrKey || k.startsWith(prefixOrKey) || pk === prefixOrKey || pk.startsWith(prefixOrKey)) {
      removePersistedSnapshot(pk);
    }
  }
  clearPersistedCache(prefixOrKey);
}

export function clearAllCache(): void {
  cache.clear();
  inflight.clear();
  hydratedNeedsRevalidate.clear();
  clearPersistedCache();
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
  /** 可選 sessionStorage 唯讀鏡像鍵名（僅限純唯讀展示端點，嚴禁存憑證或敏感狀態）。 */
  persistKey?: string;
  /** 單筆鏡像序列化字元數上限（預設 250,000）。 */
  maxPersistChars?: number;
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
 * 帶 TTL、併發去重與可選 sessionStorage 鏡像的快取抓取。
 * - 若有有效本頁記憶體快取（非僅從 sessionStorage 水合）且 !force，直接回傳快取（0ms）。
 * - 若剛從 sessionStorage 水合，第 1 幀已由 getCached() 0ms 瞬顯，此處會自動發起背景請求向後端換新。
 * - 若已有相同 key 正在請求且 !force，共乘同一個 Promise。
 * - 請求成功自動寫入記憶體與 sessionStorage；失敗則原樣拋出，不覆寫既有快取。
 */
export function swrFetch<T>(
  key: string,
  fetcher: () => Promise<T>,
  options: SwrFetchOptions = {},
): Promise<T> {
  const {
    ttlMs = 15_000,
    force = false,
    signal,
    maxEntries = DEFAULT_MAX_ENTRIES,
    persistKey,
    maxPersistChars = DEFAULT_MAX_PERSIST_CHARS,
  } = options;

  if (persistKey) {
    keyToPersistKey.set(key, persistKey);
  }

  if (signal?.aborted) {
    const err = new Error("Aborted");
    err.name = "AbortError";
    return Promise.reject(err);
  }

  if (!force) {
    if (!hydratedNeedsRevalidate.has(key)) {
      const entry = cache.get(key);
      if (entry && Date.now() - entry.fetchedAt <= ttlMs) {
        return Promise.resolve(entry.value as T);
      }
    }
    const existing = inflight.get(key) as Promise<T> | undefined;
    if (existing) {
      return withAbort(existing, signal);
    }
  }

  const req = fetcher()
    .then((data) => {
      setCached(key, data, maxEntries, persistKey, maxPersistChars);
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
