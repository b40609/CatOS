/**
 * 全域前端介面預覽資料模式（Showcase / Preview Mode）
 *
 * 設計原則：
 * 1. 預設完全關閉（false），絕不污染真實帳務與自動化整合測試（simulation_integration_test.mjs）。
 * 2. 可由網址參數（?showcase=1 或 ?preview=pick，支援 hash 路由與一般 query）或右上偏好面板一鍵切換，
 *    並持久化於 localStorage。
 * 3. 切回即時模式時立即清空網址參數並觸發全站重新向本機後端拉取真實狀態。
 * 4. 所有展示數值遵循 Decimal 字串規範，僅供前端設計與 UX 檢視，不碰真實憑證、不寫磁碟、不下單。
 */
import { useEffect, useState } from 'react';
import type { DemoBotEventDTO, DemoBotFillDTO, DemoBotOverviewDTO, DemoBotRunDetailDTO } from '@/contracts/demo-bot';
import type {
  BacktestResultPayload,
  DrawdownCurvePoint,
  EquityCurvePoint,
  ResearchCatalog,
  ResearchRunStatus,
  ResearchVersion,
  TradeItem,
} from '@/adapters/research-api-adapter';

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

/* ============================================================================
 * 1. OKX 模擬盤 Bot 預覽假資料（/demo-bot 價位梯、活動日曆、成交與歷史 run）
 * ============================================================================ */

const DAY_MS = 86_400_000;
const HOUR_MS = 3_600_000;

export function buildShowcaseDemoBotOverview(): DemoBotOverviewDTO {
  const now = 1731715200000; // 2024-11-16 08:00 Asia/Taipei（與總覽曲線對齊）
  const startMs = now - 16 * DAY_MS;

  const fillRows: DemoBotFillDTO[] = [
    {
      time_ms: now - 5 * HOUR_MS,
      leg: '開倉／加倉',
      cl_ord_id: '41cb53c54d6dABDE010',
      state: 'FILLED',
      quantity: '1',
      side: 'buy',
      prices: ['89742.0'],
      fees: ['0.4487'],
    },
    {
      time_ms: now - 2 * DAY_MS - 4 * HOUR_MS,
      leg: '開倉／加倉',
      cl_ord_id: '41cb53c54d6dABDE009',
      state: 'FILLED',
      quantity: '1',
      side: 'buy',
      prices: ['87232.0'],
      fees: ['0.4362'],
    },
    {
      time_ms: now - 4 * DAY_MS - 8 * HOUR_MS,
      leg: '平倉',
      cl_ord_id: '41cb53c54d6dABDE008',
      state: 'FILLED',
      quantity: '2',
      side: 'sell',
      prices: ['88700.1'],
      fees: ['0.8870'],
    },
    {
      time_ms: now - 6 * DAY_MS - 10 * HOUR_MS,
      leg: '開倉／加倉',
      cl_ord_id: '41cb53c54d6dABDE007',
      state: 'FILLED',
      quantity: '2',
      side: 'buy',
      prices: ['79914.0'],
      fees: ['0.7991'],
    },
    {
      time_ms: now - 9 * DAY_MS - 6 * HOUR_MS,
      leg: '反手平倉',
      cl_ord_id: '41cb53c54d6dABDE006',
      state: 'FILLED',
      quantity: '1',
      side: 'buy',
      prices: ['75856.0'],
      fees: ['0.3793'],
    },
    {
      time_ms: now - 10 * DAY_MS - 2 * HOUR_MS,
      leg: '開倉／加倉',
      cl_ord_id: '41cb53c54d6dABDE005',
      state: 'FILLED',
      quantity: '1',
      side: 'sell',
      prices: ['76520.0'],
      fees: ['0.3826'],
    },
    {
      time_ms: now - 12 * DAY_MS - 12 * HOUR_MS,
      leg: '平倉',
      cl_ord_id: '41cb53c54d6dABDE004',
      state: 'FILLED',
      quantity: '2',
      side: 'sell',
      prices: ['74378.0'],
      fees: ['0.7438'],
    },
    {
      time_ms: now - 14 * DAY_MS - 4 * HOUR_MS,
      leg: '開倉／加倉',
      cl_ord_id: '41cb53c54d6dABDE003',
      state: 'FILLED',
      quantity: '2',
      side: 'buy',
      prices: ['69638.0'],
      fees: ['0.6964'],
    },
  ];

  const events: DemoBotEventDTO[] = [
    { time_ms: now - 15 * 60_000, kind: 'protection', side: 'sell', price: '82139.2', algo_id: '2049182736451029' },
    { time_ms: now - 5 * HOUR_MS, kind: 'fill', leg: '開倉／加倉', row: { quantity: '1', filled: '1' } },
    { time_ms: now - 1 * DAY_MS - 3 * HOUR_MS, kind: 'day_basis', equity: '10718.40' },
    { time_ms: now - 2 * DAY_MS - 4 * HOUR_MS, kind: 'fill', leg: '開倉／加倉', row: { quantity: '1', filled: '1' } },
    { time_ms: now - 2 * DAY_MS - 4 * HOUR_MS + 4000, kind: 'protection', side: 'sell', price: '78508.8' },
    { time_ms: now - 3 * DAY_MS - 7 * HOUR_MS, kind: 'read_retry', code: '50001', attempt: 1 },
    { time_ms: now - 4 * DAY_MS - 8 * HOUR_MS, kind: 'fill', leg: '平倉', row: { quantity: '-2', filled: '-2' } },
    { time_ms: now - 4 * DAY_MS - 8 * HOUR_MS + 3000, kind: 'protection', price: null },
    { time_ms: now - 5 * DAY_MS - 11 * HOUR_MS, kind: 'started', resumed: true, missed: 2 },
    { time_ms: now - 5 * DAY_MS - 11 * HOUR_MS - 2000, kind: 'resume_input', bars: 2 },
    { time_ms: now - 6 * DAY_MS - 10 * HOUR_MS, kind: 'fill', leg: '開倉／加倉', row: { quantity: '2', filled: '2' } },
    { time_ms: now - 8 * DAY_MS - 1 * HOUR_MS, kind: 'day_basis', equity: '10412.15' },
    { time_ms: now - 9 * DAY_MS - 6 * HOUR_MS, kind: 'fill', leg: '反手平倉', row: { quantity: '1', filled: '1' } },
    { time_ms: now - 10 * DAY_MS - 2 * HOUR_MS, kind: 'fill', leg: '開倉／加倉', row: { quantity: '-1', filled: '-1' } },
    { time_ms: now - 11 * DAY_MS - 9 * HOUR_MS, kind: 'protection_wait', reason: 'exchange_ack_pending' },
    { time_ms: now - 12 * DAY_MS - 12 * HOUR_MS, kind: 'fill', leg: '平倉', row: { quantity: '-2', filled: '-2' } },
    { time_ms: now - 14 * DAY_MS - 4 * HOUR_MS, kind: 'fill', leg: '開倉／加倉', row: { quantity: '2', filled: '2' } },
    { time_ms: startMs + 60_000, kind: 'protection_config', ratio: '0.10' },
    { time_ms: startMs, kind: 'started', resumed: false, missed: 0 },
  ];

  const current: DemoBotRunDetailDTO = {
    run_id: 'demo2024111600000000000000000001',
    created_at_ms: startMs,
    state: 'running',
    stale: false,
    unprotected: false,
    unprotected_why: null,
    stop_reason: null,
    stop_hint: null,
    bars: 1536,
    fills: fillRows.length,
    position: '2',
    updated_at_ms: now - 45_000,
    finished_at_ms: null,
    strategy_id: 'donchian-breakout',
    version: 'donchian-parameters-v1',
    parameters: { entry_bars: 192, exit_bars: 48 },
    timeframe_ms: 900_000,
    quantity: '2',
    inst_id: 'BTC-USDT-SWAP',
    disaster_stop: '0.10',
    approval_id: '10d7846fe1adfef05a5e25825c7d884d',
    starting_equity: '10000.00',
    resumes: 1,
    last_bar: {
      open_time_ms: now - 900_000,
      close: '91265.8',
      mark: '91265.8',
      equity: '10842.60',
      disposition: 'HOLD',
      reason: '收盤 91,265.8 高於 48 根出場通道 86,666.0，續抱 Long',
      target: '2',
      risk_reasons: [],
      time_ms: now - 45_000,
    },
    protection: {
      price: '82139.2',
      side: 'sell',
      algo_id: '2049182736451029',
      since_ms: now - 5 * HOUR_MS,
    },
    fill_rows: fillRows,
    events,
  };

  const prevRun1: DemoBotRunDetailDTO = {
    ...current,
    run_id: 'demo2024102800000000000000000002',
    created_at_ms: startMs - 14 * DAY_MS,
    updated_at_ms: startMs - 2 * DAY_MS,
    finished_at_ms: startMs - 2 * DAY_MS,
    state: 'stopped',
    stop_reason: 'operator_stop',
    stop_hint: '操作者手動停止以更新參數核准版本',
    bars: 1120,
    fills: 6,
    position: '0',
    protection: null,
    resumes: 0,
    last_bar: {
      open_time_ms: startMs - 2 * DAY_MS - 900_000,
      close: '70110.2',
      mark: '70110.2',
      equity: '10218.45',
      disposition: 'NO_INTENT',
      reason: '已空倉停止',
      target: '0',
      risk_reasons: [],
      time_ms: startMs - 2 * DAY_MS,
    },
    fill_rows: fillRows.slice(4),
    events: events.slice(10),
  };

  return {
    contract: 'catos.demo-bot.v1',
    runs: [current, prevRun1],
    current,
    watch: {
      guardian: {
        checked_at_ms: now - 30_000,
        stale: false,
        verdict: 'healthy',
        findings: [],
      },
      autostart: {
        checked_at_ms: now - 120_000,
        stale: false,
        action: 'noop_running',
        reason: null,
        disabled: false,
      },
    },
    observed_at_ms: now,
  };
}

export function getShowcaseDemoBotRun(runId: string): DemoBotRunDetailDTO | null {
  const ov = buildShowcaseDemoBotOverview();
  if (ov.current && ov.current.run_id === runId) return ov.current;
  const found = ov.runs.find((r) => r.run_id === runId);
  if (!found) return null;
  return {
    ...found,
    last_bar: {
      open_time_ms: (found.finished_at_ms ?? ov.observed_at_ms) - 900_000,
      close: '70110.2',
      mark: '70110.2',
      equity: '10218.45',
      disposition: 'NO_INTENT',
      reason: '已空倉停止',
      target: '0',
      risk_reasons: [],
      time_ms: found.finished_at_ms ?? ov.observed_at_ms,
    },
    protection: null,
    fill_rows: ov.current?.fill_rows.slice(4) ?? [],
    events: ov.current?.events.slice(10) ?? [],
    stop_hint: '操作者手動停止以更新參數核准版本',
  };
}

/* ============================================================================
 * 2. 歷史回測預覽假資料（/backtest 曲線、月度收益熱力矩陣、KLine 覆盤、成本與交易統計）
 * ============================================================================ */

interface ClosedTripRecord {
  side: 1 | -1;
  pnl: number;
  holdHours: number;
}

function generateShowcaseSeries(
  startMs: number,
  count: number,
  stepMs: number,
  startEq: number,
  seedOffset: number
): {
  equityCurve: EquityCurvePoint[];
  drawdownCurve: DrawdownCurvePoint[];
  trades: TradeItem[];
  closedTrips: ClosedTripRecord[];
  finalEquity: number;
  maxDrawdownPct: number;
} {
  const equityCurve: EquityCurvePoint[] = [];
  const drawdownCurve: DrawdownCurvePoint[] = [];
  const trades: TradeItem[] = [];
  const closedTrips: ClosedTripRecord[] = [];

  const isBtc = seedOffset === 0;
  const contractMult = isBtc ? 0.04 : 0.45;
  let price = isBtc ? 63800 : 2860;
  let eq = startEq;
  let peak = startEq;
  let maxDd = 0;
  let pos = 0;
  let avgEntry = price;
  let openBarIdx = 0;
  let realized = 0;
  let fees = 0;

  // 先建立具備真實趨勢與回撤波段（6~11月：6月穩漲、7月震盪小賺、8月急回撤、9月築底反彈、10~11月突破拉升）的收盤價序列
  const prices: number[] = [];
  for (let i = 0; i < count; i++) {
    const phase = i / count;
    const trend =
      phase < 0.25
        ? 0.0026
        : phase < 0.44
        ? -0.0024
        : phase < 0.58
        ? 0.0009
        : 0.0044;
    const cycle =
      Math.sin((i + seedOffset * 7) * 0.19) * 0.011 +
      Math.cos((i + seedOffset * 5) * 0.085) * 0.008;
    price = Math.max(price * (1 + trend + cycle * 0.65), isBtc ? 53500 : 2100);
    prices.push(price);
  }

  for (let i = 0; i < count; i++) {
    const t = startMs + i * stepMs;
    const px = prices[i];
    // 簡易順勢通道邏輯（真實 Donchian 概念：比較前 10 根均值與短均線）
    const winStart = Math.max(0, i - 10);
    let sum = 0;
    for (let k = winStart; k <= i; k++) sum += prices[k];
    const ma = sum / (i - winStart + 1);
    const wantPos = i < 5 ? 0 : px > ma * 1.004 ? 2 : px < ma * 0.992 ? -1 : pos;

    let barUnrealized = 0;
    if (wantPos !== pos && i < count - 2) {
      const delta = wantPos - pos;
      const tradeNotional = Math.abs(delta) * px * contractMult;
      const fee = tradeNotional * 0.0005;
      let legRealized = 0;
      if (pos !== 0) {
        legRealized = (px - avgEntry) * pos * contractMult - fee;
        realized += (px - avgEntry) * pos * contractMult;
        closedTrips.push({
          side: pos > 0 ? 1 : -1,
          pnl: legRealized,
          holdHours: Math.max(12, (i - openBarIdx) * (stepMs / HOUR_MS)),
        });
      }
      fees += fee;
      eq = startEq + realized - fees;
      pos = wantPos;
      avgEntry = px;
      openBarIdx = i;
      trades.push({
        time_ms: t,
        decision_time_ms: t - stepMs,
        quantity: String(delta),
        price: px.toFixed(1),
        fee: fee.toFixed(4),
        realized_pnl: legRealized.toFixed(2),
        position_after: String(pos),
      });
    } else if (pos !== 0) {
      barUnrealized = (px - avgEntry) * pos * contractMult;
      eq = startEq + realized + barUnrealized - fees;
    }

    if (eq > peak) peak = eq;
    const ddPct = peak > 0 ? ((peak - eq) / peak) * 100 : 0;
    if (ddPct > maxDd) maxDd = ddPct;

    equityCurve.push({
      time_ms: t,
      position: String(pos),
      average_entry: avgEntry.toFixed(1),
      balance: (startEq + realized - fees).toFixed(2),
      realized_pnl: realized.toFixed(2),
      unrealized_pnl: barUnrealized.toFixed(2),
      equity: eq.toFixed(2),
      fees: fees.toFixed(4),
      funding_paid: (i * 0.12).toFixed(2),
    });

    drawdownCurve.push({
      time_ms: t,
      drawdown_pct: ddPct.toFixed(4),
    });
  }

  return { equityCurve, drawdownCurve, trades, closedTrips, finalEquity: eq, maxDrawdownPct: maxDd };
}

export interface ShowcaseBacktestBundle {
  version: ResearchVersion;
  catalog: ResearchCatalog;
  runs: ResearchRunStatus[];
  resultsByRunId: Record<string, BacktestResultPayload>;
}

let cachedBacktestBundle: ShowcaseBacktestBundle | null = null;

export function getShowcaseBacktestBundle(): ShowcaseBacktestBundle {
  if (cachedBacktestBundle) return cachedBacktestBundle;

  const startMs = Date.UTC(2024, 5, 1, 0, 0, 0); // 2024-06-01 UTC（跨 6 個月到 11 月）
  const dayStep = 24 * HOUR_MS;

  const btcSim = generateShowcaseSeries(startMs, 175, dayStep, 10000, 0);
  const ethSim = generateShowcaseSeries(startMs, 175, dayStep, 10000, 5);

  const version: ResearchVersion = {
    instance_id: 'showcase-research-local',
    pid: 0,
    started_at: '2024-11-16T00:00:00Z',
    workspace: 'showcase://preview',
    build_id: 'showcase-ui-v1',
    current_build_id: 'showcase-ui-v1',
    restart_required: false,
    active_run_id: null,
    mode: 'research_preview',
    cache_policy: 'memory',
  };

  const catalog: ResearchCatalog = {
    strategies: [
      {
        id: 'donchian-breakout',
        version: 'donchian-parameters-v1',
        sha256: '4a9f0c2e81b671e3091f2a4c78d1e2b0a9c8f7d6e5b4a3c2d1e0f9a8b7c6d5e4',
        source: 'builtin',
        source_files: ['catos/strategies/donchian.py'],
        entry: 'DonchianBreakout',
        approval_state: 'approved',
        name: 'Donchian 通道突破',
        parameters: {
          entry_bars: { min: 20, max: 300 },
          exit_bars: { min: 10, max: 150 },
          quantity: { unit: 'contracts' },
        },
        warmup: { covers: 'entry_bars', below: 500 },
        sizing: 'fixed',
        origin: 'builtin',
        description: '突破 N 根最高價進多、跌破 M 根最低價出場的經典趨勢跟隨模型。',
      },
      {
        id: 'tsmom-trend',
        version: 'tsmom-v2',
        sha256: '9c8b7a6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b9c8d7e6f5a4b3c2d1e0f9a8b',
        source: 'folder',
        source_files: ['strategies/tsmom/strategy.py'],
        entry: 'TimeSeriesMomentum',
        approval_state: 'research',
        name: '時間序列動能',
        parameters: {
          lookback_bars: { min: 14, max: 180 },
          quantity: { unit: 'contracts' },
        },
        warmup: { covers: 'lookback_bars', below: 400 },
        sizing: 'fixed',
        origin: 'folder',
        description: '以中長期動能強度過濾假突破的跨週期順勢策略。',
      },
    ],
    datasets: [
      {
        id: 'okx-btc-usdt-swap-4h',
        source: 'okx_public',
        sha256: 'e1d2c3b4a5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90',
        name: 'BTC-USDT-SWAP · 4H（預覽樣本）',
        symbol: 'BTC-USDT-SWAP',
        timeframe: '4H',
        bars: 1050,
        start_ms: startMs,
        end_ms: startMs + 174 * dayStep,
        funding: true,
        contract: {
          inst_id: 'BTC-USDT-SWAP',
          base_per_contract: '0.01',
          tick_size: '0.1',
          lot_size: '1',
          min_size: '1',
        },
      },
      {
        id: 'okx-eth-usdt-swap-4h',
        source: 'okx_public',
        sha256: 'f2e3d4c5b6a718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90a1',
        name: 'ETH-USDT-SWAP · 4H（預覽樣本）',
        symbol: 'ETH-USDT-SWAP',
        timeframe: '4H',
        bars: 1050,
        start_ms: startMs,
        end_ms: startMs + 174 * dayStep,
        funding: true,
        contract: {
          inst_id: 'ETH-USDT-SWAP',
          base_per_contract: '0.1',
          tick_size: '0.01',
          lot_size: '1',
          min_size: '1',
        },
      },
    ],
    defaults: {
      strategy_id: 'donchian-breakout',
      dataset_id: 'okx-btc-usdt-swap-4h',
      parameters: { entry_bars: 192, exit_bars: 48, quantity: '2' },
      initial_balance: '10000',
      fee_rate: '0.0005',
      slippage_bps: '2',
      warmup_bars: 192,
    },
    optimization: {
      defaults: {},
      max_trials: 100,
      score_name: 'sharpe_annualized',
      direction: 'maximize',
      notice: '預覽樣本',
    },
    validation: {
      example_request: {} as any,
      max_candidates: 20,
      max_runs: 50,
      max_windows: 12,
      max_bar_evaluations: 1000000,
      max_lookback_bars: 500,
      max_curve_points: 2000,
      score_name: 'sharpe_annualized',
      direction: 'maximize',
      notice: '預覽樣本',
    },
    limits: {
      concurrent_tasks: 1,
      max_bars: 200000,
      timeout_seconds: 300,
      max_runs: 200,
      max_output_bytes: 20_000_000,
    },
    model: 'closed_bar_decimal',
  };

  const makePayload = (
    runId: string,
    strategyId: string,
    datasetId: string,
    params: { quantity: string; [k: string]: number | string },
    sim: ReturnType<typeof generateShowcaseSeries>,
    buyHoldReturn: string
  ): BacktestResultPayload => {
    const netPnl = sim.finalEquity - 10000;
    const returnPct = (netPnl / 10000) * 100;
    const lastPt = sim.equityCurve[sim.equityCurve.length - 1];
    const trips = sim.closedTrips;
    const winTrips = trips.filter((t) => t.pnl > 0);
    const lossTrips = trips.filter((t) => t.pnl < 0);
    const closedTrips = Math.max(1, trips.length);
    const grossWin = winTrips.reduce((s, t) => s + t.pnl, 0);
    const grossLossAbs = lossTrips.reduce((s, t) => s + Math.abs(t.pnl), 0);
    const avgWin = winTrips.length ? grossWin / winTrips.length : 0;
    const avgLoss = lossTrips.length ? -grossLossAbs / lossTrips.length : 0;
    const payoffRatio = lossTrips.length && avgLoss !== 0 ? Math.abs(avgWin / avgLoss) : null;
    const profitFactor = grossLossAbs > 0 ? grossWin / grossLossAbs : null;
    const closedTotalPnl = trips.reduce((s, t) => s + t.pnl, 0);
    const expectancy = closedTotalPnl / closedTrips;
    const largestWin = winTrips.length ? Math.max(...winTrips.map((t) => t.pnl)) : 0;
    const largestLoss = lossTrips.length ? Math.min(...lossTrips.map((t) => t.pnl)) : 0;
    const avgHold = trips.length ? trips.reduce((s, t) => s + t.holdHours, 0) / trips.length : 0;
    let maxConsecLoss = 0;
    let curConsec = 0;
    for (const tr of trips) {
      if (tr.pnl < 0) {
        curConsec += 1;
        if (curConsec > maxConsecLoss) maxConsecLoss = curConsec;
      } else {
        curConsec = 0;
      }
    }
    const longTrips = trips.filter((t) => t.side === 1);
    const longWins = longTrips.filter((t) => t.pnl > 0).length;
    const shortTrips = trips.filter((t) => t.side === -1);
    const shortWins = shortTrips.filter((t) => t.pnl > 0).length;

    return {
      run_id: runId,
      created_at: '2024-11-16T00:00:00Z',
      build_id: 'showcase-ui-v1',
      request: {
        strategy_id: strategyId,
        dataset_id: datasetId,
        parameters: params,
        initial_balance: '10000',
        fee_rate: '0.0005',
        slippage_bps: '2',
        warmup_bars: 192,
      },
      provenance: { mode: 'showcase_preview', strategy_version: 'v1' },
      result: {
        config: { strategy_id: strategyId, dataset_id: datasetId },
        warmup_bars: 192,
        evaluation_start_ms: sim.equityCurve[0].time_ms,
        evaluation_end_ms: lastPt.time_ms,
        trades: sim.trades,
        funding: [],
        equity_curve: sim.equityCurve,
        performance: {
          initial_equity: '10000.00',
          final_equity: sim.finalEquity.toFixed(2),
          net_pnl: netPnl.toFixed(2),
          return_pct: returnPct.toFixed(2),
          realized_pnl: lastPt.realized_pnl,
          unrealized_pnl: lastPt.unrealized_pnl,
          fees: lastPt.fees,
          funding_paid: lastPt.funding_paid,
          max_drawdown_pct: sim.maxDrawdownPct.toFixed(2),
          trade_count: sim.trades.length,
        },
        pending_intent: null,
        assumptions: ['預覽樣本資料（僅供介面調整與排版檢視）'],
        liquidation: null,
        margin_rejection_count: 0,
      },
      drawdown_curve: sim.drawdownCurve,
      data_notice: '預覽樣本：已收盤 K 線十進位核心模擬輸出（非真實帳務）',
      trade_count_unit: 'fills',
      costs: {
        price_pnl: (netPnl + parseFloat(lastPt.fees) + 18.4 + parseFloat(lastPt.funding_paid)).toFixed(2),
        fees: lastPt.fees,
        slippage: '18.40',
        funding_paid: lastPt.funding_paid,
        net_pnl: netPnl.toFixed(2),
        traded_notional: '148620.00',
        fill_count: sim.trades.length,
        cost_bps_per_side: '7.00',
        break_even_bps_per_side: '31.40',
        buy_hold: {
          quantity: '2',
          entry_open: '63800.0',
          exit_close: '91265.8',
          pnl: '549.32',
          underlying_return_pct: buyHoldReturn,
        },
        funding_scenario: null,
      },
      trade_stats: {
        closed_trips: trips.length,
        wins: winTrips.length,
        losses: lossTrips.length,
        breakeven: trips.length - winTrips.length - lossTrips.length,
        win_rate: trips.length ? (winTrips.length / trips.length).toFixed(4) : null,
        average_win: winTrips.length ? avgWin.toFixed(2) : null,
        average_loss: lossTrips.length ? avgLoss.toFixed(2) : null,
        payoff_ratio: payoffRatio !== null ? payoffRatio.toFixed(2) : null,
        profit_factor: profitFactor !== null ? profitFactor.toFixed(2) : null,
        expectancy: trips.length ? expectancy.toFixed(2) : null,
        largest_win: winTrips.length ? largestWin.toFixed(2) : null,
        largest_loss: lossTrips.length ? largestLoss.toFixed(2) : null,
        max_consecutive_losses: maxConsecLoss,
        average_hold_hours: trips.length ? avgHold.toFixed(1) : null,
        long: {
          trips: longTrips.length,
          wins: longWins,
          win_rate: longTrips.length ? (longWins / longTrips.length).toFixed(4) : null,
          net_pnl: longTrips.reduce((s, t) => s + t.pnl, 0).toFixed(2),
        },
        short: {
          trips: shortTrips.length,
          wins: shortWins,
          win_rate: shortTrips.length ? (shortWins / shortTrips.length).toFixed(4) : null,
          net_pnl: shortTrips.reduce((s, t) => s + t.pnl, 0).toFixed(2),
        },
        open_trip:
          parseFloat(lastPt.position) !== 0
            ? {
                side: parseFloat(lastPt.position) > 0 ? 1 : -1,
                open_time_ms: lastPt.time_ms - 6 * dayStep,
                net_pnl_with_unrealized: lastPt.unrealized_pnl,
              }
            : null,
        notice: '依平倉回合計算（已扣手續費與滑價，全部指標與曲線數學自洽）',
      },
      daily_loss_limits: {
        method: 'taipei_0000_day_basis',
        days_evaluated: 175,
        span_days: 175,
        years: '0.48',
        first_day: '2024-06-01',
        last_day: '2024-11-22',
        max_daily_loss: {
          day: '2024-08-05',
          loss_pct: '2.84',
          basis: '10312.50',
          low_equity: '10019.62',
          low_bar_open_ms: Date.UTC(2024, 7, 5, 4, 0, 0),
        },
        stopped: null,
        straddling_bars: 0,
        thresholds: [
          {
            key: 'current',
            label: '現行預設 (Soft 5% / Hard 10%)',
            applied_to_risk: true,
            soft: { limit_pct: '5.0', days: 0, per_year: '0.0', first_day: null, listed: [], truncated: false },
            hard: { limit_pct: '10.0', days: 0, per_year: '0.0', first_day: null, listed: [], truncated: false },
          },
        ],
        max_listed_days: 20,
        notice: ['175 天區間內均未觸發 Soft 5% 或 Hard 10% 日損鎖存線'],
      },
      margin_model: {
        enabled: true,
        reason: null,
        reason_text: null,
        tiers_path: 'data/okx/position-tiers/BTC-USDT-SWAP.json',
        tiers_sha256: '1a2b3c4d5e6f',
        tiers: 12,
        tiers_fetched_at_ms: startMs,
        leverage: '1.0',
      },
    };
  };

  const run1Id = 'bt_showcase_donchian_btc_4h';
  const run2Id = 'bt_showcase_tsmom_eth_4h';

  const payload1 = makePayload(
    run1Id,
    'donchian-breakout',
    'okx-btc-usdt-swap-4h',
    { entry_bars: 192, exit_bars: 48, quantity: '2' },
    btcSim,
    '35.94'
  );
  const payload2 = makePayload(
    run2Id,
    'tsmom-trend',
    'okx-eth-usdt-swap-4h',
    { lookback_bars: 90, quantity: '2' },
    ethSim,
    '18.42'
  );

  const runs: ResearchRunStatus[] = [
    {
      run_id: run1Id,
      kind: 'backtest',
      status: 'complete',
      error: null,
      created_at: '2024-11-16T07:42:00Z',
      started_at: '2024-11-16T07:42:01Z',
      finished_at: '2024-11-16T07:42:04Z',
      request: payload1.request,
      provenance: payload1.provenance,
      build_id: 'showcase-ui-v1',
    },
    {
      run_id: run2Id,
      kind: 'backtest',
      status: 'complete',
      error: null,
      created_at: '2024-11-15T21:15:00Z',
      started_at: '2024-11-15T21:15:01Z',
      finished_at: '2024-11-15T21:15:03Z',
      request: payload2.request,
      provenance: payload2.provenance,
      build_id: 'showcase-ui-v1',
    },
  ];

  cachedBacktestBundle = {
    version,
    catalog,
    runs,
    resultsByRunId: {
      [run1Id]: payload1,
      [run2Id]: payload2,
    },
  };
  return cachedBacktestBundle;
}
