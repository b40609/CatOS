/**
 * Labels, grid checks and per-dataset defaults for the fixed research strategies.
 * Bounds and the warm-up rule come from the catalog; the backend
 * (catos/research_catalog.py) stays authoritative and repeats every check.
 */
import type { ResearchDatasetMeta, ResearchStrategyMeta } from '@/adapters/research-api-adapter';

export const SMA_ID = 'sma-trend';
export const DONCHIAN_ID = 'donchian-breakout';

export interface ParamSpec {
  name: string;
  min: number;
  max: number;
}

export interface Axis {
  low: number;
  high: number;
  step: number;
}

const LABELS: Record<string, string> = {
  period: 'SMA 週期', entry_bars: '進場通道', exit_bars: '出場通道',
  vol_scaling: '波動目標（1 開／0 關）', score_filter: '評分濾網（1 開／0 關）',
  rsi_period: 'RSI 計算窗', trend_bars: '趨勢均線窗', oversold: '超賣門檻', overbought: '超買門檻',
  range_bars: '區間震幅窗', k_bps: '突破係數 (bps)',
  vol_bars: '波動計算窗', band_bps: '再平衡帶 (bps)', max_vol_bps: '避險波動上限 (bps)',
  fast_days: '短動能天數', mid_days: '中動能天數', slow_bars: '長動能窗 (根數)',
  vol_days: '波動計算天數', target_vol_pct: '目標年化波動 (%)', max_lev_pct: '單幣曝險上限 (%)',
  exit_mode: '出場模式', window_days: '回踩觀察天數',
};
const SHORT_NAMES: Record<string, string> = {
  [SMA_ID]: 'SMA', [DONCHIAN_ID]: 'Donchian', 'donchian-ensemble': 'Donchian 集成',
  'tsmom-multi': '時序動能', 'dcm-daily': 'DCM 日線',
  'dcm-fade': 'DCM 假突破', 'dcm-pullback': 'DCM 回踩',
  'core-tsmom-1d': '核心 BTC 日線動能',
  'example-sma-cross': 'SMA 交叉範例',
  'example-rsi-reversion': 'RSI2 均值回歸',
  'example-dual-thrust': 'Dual Thrust 突破',
  'example-vol-rebalance': '波動控倉再平衡',
};

export type StrategyArchetypeKey = 'trend' | 'mean_reversion' | 'breakout' | 'vol_harvest' | 'custom';
export type ResearchOriginFilter = 'all' | 'folder' | 'builtin';

export interface StrategyArchetypeMeta {
  key: StrategyArchetypeKey;
  label: string;
}

const ARCHETYPES: Record<string, StrategyArchetypeMeta> = {
  'sma-trend': { key: 'trend', label: '趨勢跟隨' },
  'core-tsmom-1d': { key: 'vol_harvest', label: '波動目標動能' },
  'example-sma-cross': { key: 'trend', label: '趨勢格式範例' },
  'donchian-breakout': { key: 'trend', label: '趨勢突破' },
  'donchian-ensemble': { key: 'vol_harvest', label: '多週期集成' },
  'tsmom-multi': { key: 'vol_harvest', label: '波動目標動能' },
  'dcm-daily': { key: 'breakout', label: '日線通道突破' },
  'dcm-pullback': { key: 'breakout', label: '突破後回踩' },
  'dcm-fade': { key: 'mean_reversion', label: '日內均值回歸' },
  'example-rsi-reversion': { key: 'mean_reversion', label: '均值回歸' },
  'example-dual-thrust': { key: 'breakout', label: '波動區間突破' },
  'example-vol-rebalance': { key: 'vol_harvest', label: '波動控倉再平衡' },
};

export function strategyArchetype(meta: ResearchStrategyMeta): StrategyArchetypeMeta {
  return ARCHETYPES[meta.id] ?? {
    key: 'custom',
    label: meta.origin === 'folder' ? '自訂資料夾' : '內建研究',
  };
}

export function filterResearchCatalog(
  strategies: ResearchStrategyMeta[],
  originFilter: ResearchOriginFilter,
): ResearchStrategyMeta[] {
  if (originFilter === 'all') return strategies;
  if (originFilter === 'folder') return strategies.filter((s) => s.origin === 'folder');
  return strategies.filter((s) => s.origin !== 'folder');
}
const TIMEFRAME_MS: Record<string, number> = {
  '1m': 60_000, '5m': 300_000, '15m': 900_000, '1H': 3_600_000, '4H': 14_400_000, '1Dutc': 86_400_000,
};
const DAY_MS = 86_400_000;
const SYNTHETIC_SOURCE = 'synthetic_closed_bars';

/** The catalog's [lower, upper, strict] parameter orderings (e.g. a Donchian exit below its entry). */
function ordered(meta: ResearchStrategyMeta): [string, string, boolean][] {
  return (meta.constraints ?? []).map(([lower, op, upper]) => [lower, upper, op === '<']);
}

export const paramLabel = (name: string) => LABELS[name] ?? name;
export const shortName = (strategyId?: string | null) => (strategyId && SHORT_NAMES[strategyId]) || strategyId || '未知策略';

/** The selected strategy, falling back to the first registered one when the id is unknown. */
export function pickStrategy(strategies: ResearchStrategyMeta[] | undefined, id: string | null) {
  return strategies?.find((s) => s.id === id) ?? strategies?.[0] ?? null;
}

/** Integer parameters in catalog (constructor) order; quantity is set separately. */
export function paramSpecs(meta: ResearchStrategyMeta): ParamSpec[] {
  return Object.entries(meta.parameters)
    .filter(([name]) => name !== 'quantity')
    .map(([name, bound]) => ({ name, min: bound.min ?? 0, max: bound.max ?? 0 }));
}

/** "entry_bars=192, exit_bars=48" from a request's parameters or a trial's [name, value] pairs. */
export function formatParams(params?: Record<string, unknown> | [string, unknown][] | null): string {
  if (!params) return '';
  const entries = Array.isArray(params) ? params : Object.entries(params).filter(([name]) => name !== 'quantity');
  return entries.map(([name, value]) => `${name}=${String(value)}`).join(', ');
}

/** Trial parameters without names when there is one ("32"), else as name=value pairs. */
export function formatTrialParams(params?: [string, unknown][] | Record<string, unknown> | null): string {
  if (!params) return '';
  const entries = Array.isArray(params) ? params : Object.entries(params);
  return entries.length === 1 ? String(entries[0][1]) : formatParams(entries);
}

/** "entry_bars 96~384/96 · exit_bars 24~72/24" from a request's search space. */
export function formatRanges(space?: Record<string, Axis> | null): string {
  if (!space) return '';
  return Object.entries(space).map(([name, axis]) => `${name} ${axis.low}~${axis.high}/${axis.step}`).join(' · ');
}

/** Bars covering a daily strategy's required whole days on this dataset; 0 when none are required. */
export function minWarmupBars(meta: ResearchStrategyMeta, dataset: ResearchDatasetMeta | null): number {
  const days = meta.warmup.min_days ?? 0;
  const timeframe = dataset ? TIMEFRAME_MS[dataset.timeframe] : undefined;
  return days && timeframe ? Math.ceil((days * DAY_MS) / timeframe) : 0;
}

/** Problems with a warm-up shorter than the whole days a daily strategy needs. */
export function minWarmupProblems(meta: ResearchStrategyMeta, warmup: number, dataset: ResearchDatasetMeta | null): string[] {
  const bars = minWarmupBars(meta, dataset);
  return bars && warmup < bars ? [`預熱根數需至少 ${bars} 根（${meta.warmup.min_days} 天）`] : [];
}

/**
 * Starting axes for strategies with a preset. A preregistered strategy gets the full 0~1 axis of
 * each switch; a strategies/ folder strategy its defaults, with the look-back window doubled once
 * so a search or walk-forward has two candidates to start from.
 */
export function presetAxes(meta: ResearchStrategyMeta): Record<string, Axis> {
  if (meta.origin === 'folder') {
    return Object.fromEntries(paramSpecs(meta).map((spec) => {
      const value = meta.preset?.parameters[spec.name] ?? spec.min;
      if (spec.name !== meta.warmup.covers) return [spec.name, { low: value, high: value, step: 1 }];
      const high = Math.min(spec.max, value * 2);
      return [spec.name, { low: value, high, step: Math.max(1, high - value) }];
    }));
  }
  return Object.fromEntries(paramSpecs(meta).map((spec) => [spec.name, { low: spec.min, high: spec.max, step: 1 }]));
}

/** Problems with a warm-up that would leave no evaluation bar in the dataset. */
export function warmupBarsProblems(warmup: number, dataset: ResearchDatasetMeta | null): string[] {
  return dataset && warmup >= dataset.bars ? [`預熱根數 ${warmup} 需少於資料集的 ${dataset.bars} 根`] : [];
}

/** Problems with one parameter set and its warm-up; empty when the backtest can be submitted. */
export function paramProblems(meta: ResearchStrategyMeta, values: Record<string, number>, warmup: number): string[] {
  const problems: string[] = [];
  for (const spec of paramSpecs(meta)) {
    const value = values[spec.name];
    if (!Number.isInteger(value) || value < spec.min || value > spec.max) {
      problems.push(`${paramLabel(spec.name)}（${spec.name}）需為 ${spec.min}~${spec.max} 的整數`);
    }
  }
  for (const [lower, upper, strict] of ordered(meta)) {
    if (strict ? values[lower] >= values[upper] : values[lower] > values[upper]) {
      problems.push(`${paramLabel(lower)}需${strict ? '小於' : '不大於'}${paramLabel(upper)}`);
    }
  }
  const covers = values[meta.warmup.covers];
  if (!Number.isInteger(warmup) || warmup < covers || warmup >= meta.warmup.below) {
    problems.push(`預熱根數需 ≥ ${paramLabel(meta.warmup.covers)}（${covers}）且小於 ${meta.warmup.below}`);
  }
  return problems;
}

/** Aligned value count on one axis, or null when it is outside the bounds or misaligned. */
export function axisCount(axis: Axis | undefined, spec: ParamSpec): number | null {
  if (!axis) return null;
  const { low, high, step } = axis;
  if (![low, high, step].every(Number.isInteger)) return null;
  if (low < spec.min || high > spec.max || high < low || step < 1 || step > spec.max - spec.min) return null;
  if ((high - low) % step) return null;
  return (high - low) / step + 1;
}

/** Grid size, or null when an axis is invalid. */
export function gridCount(meta: ResearchStrategyMeta, axes: Record<string, Axis>): number | null {
  let count = 1;
  for (const spec of paramSpecs(meta)) {
    const values = axisCount(axes[spec.name], spec);
    if (values === null) return null;
    count *= values;
  }
  return count;
}

/** Axis and ordering problems; every grid point must be a valid parameter set. */
export function gridProblems(meta: ResearchStrategyMeta, axes: Record<string, Axis>): string[] {
  const problems: string[] = [];
  for (const spec of paramSpecs(meta)) {
    if (axisCount(axes[spec.name], spec) === null) {
      problems.push(`${paramLabel(spec.name)}需在 ${spec.min}~${spec.max}、最大值不小於最小值，且差距為步進的整數倍`);
    }
  }
  for (const [lower, upper, strict] of ordered(meta)) {
    if (axes[lower] && axes[upper] && (strict ? axes[lower].high >= axes[upper].low : axes[lower].high > axes[upper].low)) {
      problems.push(`${paramLabel(lower)}的最大值需${strict ? '小於' : '不大於'}${paramLabel(upper)}的最小值`);
    }
  }
  return problems;
}

/** Warm-up covering the grid's highest look-back value. */
export function gridWarmup(meta: ResearchStrategyMeta, axes: Record<string, Axis>): number {
  return axes[meta.warmup.covers]?.high ?? 0;
}

/** The lowest grid point: a valid base parameter set for the request's backtest block. */
export function gridBase(meta: ResearchStrategyMeta, axes: Record<string, Axis>): Record<string, number> {
  return Object.fromEntries(paramSpecs(meta).map((spec) => [spec.name, axes[spec.name]?.low ?? spec.min]));
}

/**
 * Donchian defaults per dataset. A fetched 15m dataset gets 1~4-day entry channels and
 * 6~18-hour exits (12 candidates); the 96-bar synthetic fixture gets channels it can fill.
 */
export function donchianAxes(dataset: ResearchDatasetMeta | null): Record<string, Axis> {
  return dataset?.source === SYNTHETIC_SOURCE || !dataset
    ? { entry_bars: { low: 4, high: 8, step: 2 }, exit_bars: { low: 2, high: 3, step: 1 } }
    : { entry_bars: { low: 96, high: 384, step: 96 }, exit_bars: { low: 24, high: 72, step: 24 } };
}

/** One Donchian parameter set per dataset for the backtest form. */
export function donchianParams(dataset: ResearchDatasetMeta | null): { params: Record<string, number>; warmup: number } {
  return dataset?.source === SYNTHETIC_SOURCE || !dataset
    ? { params: { entry_bars: 6, exit_bars: 3 }, warmup: 6 }
    : { params: { entry_bars: 192, exit_bars: 48 }, warmup: 192 };
}
