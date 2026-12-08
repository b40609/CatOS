/**
 * 全域前端介面預覽資料模式（Showcase / Preview Mode）— 極輕量旗標與訂閱核心
 *
 * 設計原則：
 * 1. 預設完全關閉（false），絕不污染真實帳務與自動化整合測試（simulation_integration_test.mjs）。
 * 2. 可由網址參數（?showcase=1 或 ?preview=pick，支援 hash 路由與一般 query）或右上偏好面板一鍵切換，
 *    並持久化於 localStorage。
 * 3. 切回即時模式時立即清空網址參數並觸發全站重新向本機後端拉取真實狀態。
 * 4. 50 KB 預覽假資料產生器已拆分至 showcase-fixtures.ts / preview-pick-fixture.ts，僅在開啟預覽時動態載入。
 */
import { useEffect, useState } from 'react';

export const SHOWCASE_STORAGE_KEY = 'catos_ui_showcase_mode_v1';

type Listener = (enabled: boolean) => void;
const listeners = new Set<Listener>();

function parseQueryFlag(searchStr: string): boolean | null {
  if (!searchStr) return null;
  const qIdx = searchStr.indexOf('?');
  const raw = qIdx >= 0 ? searchStr.slice(qIdx + 1) : searchStr;
  if (!raw) return null;
  const params = new URLSearchParams(raw);
  const showcase = params.get('showcase');
  if (showcase === '1' || showcase === 'true' || showcase === 'on') return true;
  if (showcase === '0' || showcase === 'false' || showcase === 'off') return false;
  const preview = params.get('preview');
  if (preview === 'pick' || preview === '1' || preview === 'showcase') return true;
  if (preview === 'off' || preview === '0') return false;
  return null;
}

export function isShowcaseMode(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    const fromSearch = parseQueryFlag(window.location.search);
    if (fromSearch !== null) return fromSearch;
    const fromHash = parseQueryFlag(window.location.hash);
    if (fromHash !== null) return fromHash;
    return window.localStorage.getItem(SHOWCASE_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

export function isPreviewPickMode(): boolean {
  return isShowcaseMode();
}

function stripShowcaseParamsFromUrl() {
  if (typeof window === 'undefined') return;
  try {
    const url = new URL(window.location.href);
    let changed = false;
    for (const key of ['showcase', 'preview']) {
      if (url.searchParams.has(key)) {
        url.searchParams.delete(key);
        changed = true;
      }
    }
    if (url.hash.includes('?')) {
      const [hashPath, hashQuery] = url.hash.split('?');
      const hp = new URLSearchParams(hashQuery);
      let hashChanged = false;
      for (const key of ['showcase', 'preview']) {
        if (hp.has(key)) {
          hp.delete(key);
          hashChanged = true;
        }
      }
      if (hashChanged) {
        const nextQ = hp.toString();
        url.hash = nextQ ? `${hashPath}?${nextQ}` : hashPath;
        changed = true;
      }
    }
    if (changed) {
      window.history.replaceState(null, '', url.toString());
    }
  } catch {
    // 忽略受限環境的 history 例外
  }
}

export function setShowcaseMode(enabled: boolean): void {
  if (typeof window === 'undefined') return;
  try {
    if (enabled) {
      window.localStorage.setItem(SHOWCASE_STORAGE_KEY, '1');
    } else {
      window.localStorage.removeItem(SHOWCASE_STORAGE_KEY);
    }
  } catch {
    // 忽略私密模式儲存例外
  }
  stripShowcaseParamsFromUrl();
  const actual = isShowcaseMode();
  for (const fn of listeners) {
    try {
      fn(actual);
    } catch {
      // 隔離單一訂閱者錯誤
    }
  }
}

export function subscribeShowcaseMode(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function useShowcaseMode(): {
  enabled: boolean;
  setEnabled: (v: boolean) => void;
  toggle: () => void;
} {
  const [enabled, setState] = useState<boolean>(() => isShowcaseMode());

  useEffect(() => {
    setState(isShowcaseMode());
    const unsub = subscribeShowcaseMode(setState);
    const onPopOrHash = () => setState(isShowcaseMode());
    window.addEventListener('hashchange', onPopOrHash);
    window.addEventListener('popstate', onPopOrHash);
    return () => {
      unsub();
      window.removeEventListener('hashchange', onPopOrHash);
      window.removeEventListener('popstate', onPopOrHash);
    };
  }, []);

  return {
    enabled,
    setEnabled: setShowcaseMode,
    toggle: () => setShowcaseMode(!enabled),
  };
}
