import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useState, useRef, useCallback } from "react";
import { Play, CheckCircle2, ArrowUpRight, ArrowDownLeft, AlertCircle, RefreshCw, Layers, Clock, XCircle, Loader2 } from "lucide-react";
import { AppShell, PageHead, Panel } from "@/components/catos/shell";
import { V2IconButton, V2Tooltip } from "@/v2/components/V2Tooltip";
import { QuantLabSubNav } from "@/components/catos/section-subnav";
import { CorePortfolioBacktestLabPanel } from "@/components/catos/core-portfolio-panels";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";
import { BacktestUnderwaterChart } from "@/components/catos/backtest-underwater-chart";
import { DatasetPicker, pickDataset } from "@/components/catos/dataset-picker";
import { StrategyPicker } from "@/components/catos/strategy-picker";
import { CostBreakdownPanel, costViewFromBreakdown } from "@/components/catos/cost-breakdown-panel";
import { TradeStatsPanel } from "@/components/catos/trade-stats-panel";
import { DailyLossLimitsPanel } from "@/components/catos/daily-loss-limits-panel";
import { formatDateTimeWithYear, formatDecimal, formatDrawdownPct, formatRatioPct, signOf } from "@/lib/format";
import {
  DONCHIAN_ID, donchianParams, formatParams, minWarmupBars, minWarmupProblems, paramLabel, paramProblems, paramSpecs,
  pickStrategy, shortName,
  warmupBarsProblems,
} from "@/lib/research-strategies";
import {
  researchApi,
  ResearchApiError,
  type ResearchVersion,
  type ResearchCatalog,
  type ResearchRunStatus,
  type BacktestResultPayload,
  type BacktestRequest,
} from "@/adapters/research-api-adapter";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { getShowcaseBacktestBundle } from "@/adapters/showcase-fixtures";

export const Route = createFileRoute("/backtest")({
  head: () => ({
    meta: [
      { title: "歷史回測 (Backtest) — catOS Quant Terminal" },
      { name: "description", content: "catOS 歷史回測工作區：單合約、單週期、Closed Bar 策略回測與績效評估。" },
    ],
  }),
  component: BacktestPage,
});

function formatUtcTime(ms: number | string | null | undefined): string {
  if (!ms) return "--";
  const num = typeof ms === "string" ? Date.parse(ms) : ms;
  const d = new Date(num);
  if (isNaN(d.getTime())) return String(ms);
  const month = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  const hours = String(d.getUTCHours()).padStart(2, "0");
  const mins = String(d.getUTCMinutes()).padStart(2, "0");
  const secs = String(d.getUTCSeconds()).padStart(2, "0");
  return `${month}/${day} ${hours}:${mins}:${secs} UTC`;
}

function BacktestPage() {
  const { enabled: showcaseEnabled } = useShowcaseMode();
  const isMountedRef = useRef(true);
  const requestGenerationRef = useRef<number>(0);
  const abortControllerRef = useRef<AbortController | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const busyPollTimerRef = useRef<number | null>(null);

  const [version, setVersion] = useState<ResearchVersion | null>(null);
  const [catalog, setCatalog] = useState<ResearchCatalog | null>(null);
  const [runs, setRuns] = useState<ResearchRunStatus[]>([]);
  const [selectedRun, setSelectedRun] = useState<ResearchRunStatus | null>(null);
  const [result, setResult] = useState<BacktestResultPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [resultLoading, setResultLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Modal State
  const [openSubmitDialog, setOpenSubmitDialog] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [pollingRunId, setPollingRunId] = useState<string | null>(null);

  // Form Fields
  const [strategyId, setStrategyId] = useState<string | null>(null);
  const [params, setParams] = useState<Record<string, number>>({ period: 2 });
  const [quantity, setQuantity] = useState<string>("2");
  const [initialBalance, setInitialBalance] = useState<string>("1000");
  const [feeRate, setFeeRate] = useState<string>("0.0005");
  const [slippageBps, setSlippageBps] = useState<string>("2");
  const [warmupBars, setWarmupBars] = useState<number>(2);
  const [datasetId, setDatasetId] = useState<string | null>(null);
  const dataset = pickDataset(catalog?.datasets, datasetId);
  const strategy = pickStrategy(catalog?.strategies, strategyId);

  const selectedRunRef = useRef<ResearchRunStatus | null>(null);
  selectedRunRef.current = selectedRun;

  // Cleanup on unmount
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      if (busyPollTimerRef.current !== null) {
        window.clearTimeout(busyPollTimerRef.current);
        busyPollTimerRef.current = null;
      }
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
    };
  }, []);

  // Fetch a specific run's result safely with request generation and abort
  const selectRun = useCallback(async (run: ResearchRunStatus) => {
    const generation = ++requestGenerationRef.current;

    // Abort in-flight result fetch
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }

    setSelectedRun(run);
    selectedRunRef.current = run;
    setResult(null); // Clear previous result immediately
    setErrorMsg(null);

    if (run.status !== "complete") {
      // Incomplete runs must reset resultLoading to false immediately!
      setResultLoading(false);
      return;
    }

    if (showcaseEnabled) {
      const bundle = getShowcaseBacktestBundle();
      setResult(bundle.resultsByRunId[run.run_id] ?? null);
      setResultLoading(false);
      return;
    }

    setResultLoading(true);
    const controller = new AbortController();
    abortControllerRef.current = controller;

    try {
      const res = await researchApi.getRunResult(run.run_id, controller.signal);
      if (!isMountedRef.current || requestGenerationRef.current !== generation) {
        return; // Stale response discarded
      }
      setResult(res);
    } catch (err: any) {
      if (!isMountedRef.current || requestGenerationRef.current !== generation) return;
      if (err.name === "AbortError") return;
      if (err instanceof ResearchApiError) {
        setErrorMsg(`讀取回測結果失敗 [${err.status}]: ${err.detail}`);
      } else {
        setErrorMsg("讀取回測結果時遭遇異常");
      }
    } finally {
      if (isMountedRef.current && requestGenerationRef.current === generation) {
        setResultLoading(false);
      }
    }
  }, [showcaseEnabled]);

  // Non-overlapping poll execution with version refresh & background non-overwrite
  const startPolling = useCallback((targetRunId: string) => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setPollingRunId(targetRunId);

    const pollStep = async () => {
      if (!isMountedRef.current) return;
      try {
        const status = await researchApi.getRunStatus(targetRunId);
        if (!isMountedRef.current) return;

        if (status.status === "complete" || status.status === "failed") {
          setPollingRunId(null);

          // Update both runs and version from backend; do NOT force active_run_id to null.
          // Task completion and busy slot release are decoupled; version continues to reflect backend state.
          const [updatedRuns, updatedVersion] = await Promise.all([
            researchApi.getRuns(),
            researchApi.getVersion(),
          ]);
          if (!isMountedRef.current) return;
          setRuns(updatedRuns);
          setVersion(updatedVersion);

          const found = updatedRuns.find((r) => r.run_id === targetRunId) || status;

          if (status.status === "complete") {
            // Background task complete: DO NOT overwrite if user selected another historical run!
            const currentSelected = selectedRunRef.current;
            if (!currentSelected || currentSelected.run_id === targetRunId) {
              selectRun(found);
            }
          } else {
            const currentSelected = selectedRunRef.current;
            if (!currentSelected || currentSelected.run_id === targetRunId) {
              setSelectedRun(found);
              setResult(null);
              setResultLoading(false);
            }
            setErrorMsg(`回測任務執行失敗: ${status.error || "未知錯誤"}`);
          }

          // If another task is queued or running, continue polling
          const nextActive = updatedRuns.find(
            (r) => r.kind === "backtest" && (r.run_id === updatedVersion.active_run_id || r.status === "running" || r.status === "queued")
          );
          if (nextActive && nextActive.run_id !== targetRunId) {
            startPolling(nextActive.run_id);
          }
        } else {
          // Still queued or running; schedule next non-overlapping poll in 500ms
          pollTimerRef.current = window.setTimeout(pollStep, 500);
        }
      } catch (pollErr: any) {
        if (!isMountedRef.current) return;
        setPollingRunId(null);
        if (pollErr instanceof ResearchApiError) {
          setErrorMsg(`輪詢狀態中斷 [${pollErr.status}]: ${pollErr.detail}`);
        } else {
          setErrorMsg("輪詢任務狀態連線異常");
        }
      }
    };

    pollStep();
  }, [selectRun]);

  // Load initial version, catalog, and runs; auto-resume existing queued/running tasks
  const loadInitialData = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    if (showcaseEnabled) {
      const bundle = getShowcaseBacktestBundle();
      setVersion(bundle.version);
      setCatalog(bundle.catalog);
      setRuns(bundle.runs);
      const { quantity: defaultQuantity, ...defaultParams } = bundle.catalog.defaults.parameters;
      setStrategyId(bundle.catalog.defaults.strategy_id);
      setParams(defaultParams as Record<string, number>);
      setQuantity(defaultQuantity);
      setInitialBalance(bundle.catalog.defaults.initial_balance);
      setFeeRate(bundle.catalog.defaults.fee_rate);
      setSlippageBps(bundle.catalog.defaults.slippage_bps);
      setWarmupBars(bundle.catalog.defaults.warmup_bars);
      setDatasetId(bundle.catalog.defaults.dataset_id);
      const first = bundle.runs[0] ?? null;
      setSelectedRun(first);
      selectedRunRef.current = first;
      setResult(first ? bundle.resultsByRunId[first.run_id] ?? null : null);
      setLoading(false);
      return;
    }
    try {
      const [ver, cat, rList] = await Promise.all([
        researchApi.getVersion(),
        researchApi.getCatalog(),
        researchApi.getRuns(),
      ]);
      if (!isMountedRef.current) return;
      setVersion(ver);
      setCatalog(cat);
      setRuns(rList);

      if (cat.defaults) {
        const { quantity: defaultQuantity, ...defaultParams } = cat.defaults.parameters;
        setStrategyId(cat.defaults.strategy_id);
        setParams(defaultParams as Record<string, number>);
        setQuantity(defaultQuantity);
        setInitialBalance(cat.defaults.initial_balance);
        setFeeRate(cat.defaults.fee_rate);
        setSlippageBps(cat.defaults.slippage_bps);
        setWarmupBars(cat.defaults.warmup_bars);
      }

      const backtestRuns = rList.filter((r) => r.kind === "backtest");

      // Check if there is an active running backtest task to auto-resume polling
      const activeBacktest = backtestRuns.find(
        (r) => r.run_id === ver.active_run_id || r.status === "running" || r.status === "queued"
      );

      if (activeBacktest) {
        // Auto-resume polling for existing active task on page load
        setSelectedRun(activeBacktest);
        startPolling(activeBacktest.run_id);
      } else if (backtestRuns.length > 0) {
        selectRun(backtestRuns[0]);
      } else {
        setSelectedRun(null);
        setResult(null);
      }
    } catch (err) {
      if (!isMountedRef.current) return;
      if (err instanceof ResearchApiError) {
        setErrorMsg(`API 連線異常 [${err.status}]: ${err.detail}`);
      } else {
        setErrorMsg("無法連線至研究 API 服務，請確認 127.0.0.1 服務狀態");
      }
    } finally {
      if (isMountedRef.current) {
        setLoading(false);
      }
    }
  }, [selectRun, startPolling, showcaseEnabled]);

  // Periodically refresh version and runs when backend is busy
  useEffect(() => {
    if (version?.active_run_id && pollingRunId === null) {
      let isCancelled = false;
      const pollBusyStatus = async () => {
        try {
          const [ver, rList] = await Promise.all([
            researchApi.getVersion(),
            researchApi.getRuns(),
          ]);
          if (!isMountedRef.current || isCancelled) return;
          setVersion(ver);
          setRuns(rList);

          // If the active task is a backtest, start polling it!
          const activeBacktest = rList.find(
            (r) => r.kind === "backtest" && (r.run_id === ver.active_run_id || r.status === "running" || r.status === "queued")
          );
          if (activeBacktest) {
            startPolling(activeBacktest.run_id);
            return;
          }

          if (ver.active_run_id) {
            busyPollTimerRef.current = window.setTimeout(pollBusyStatus, 300);
          }
        } catch {
          if (!isMountedRef.current || isCancelled) return;
          busyPollTimerRef.current = window.setTimeout(pollBusyStatus, 1000);
        }
      };
      busyPollTimerRef.current = window.setTimeout(pollBusyStatus, 300);
      return () => {
        isCancelled = true;
        if (busyPollTimerRef.current !== null) {
          window.clearTimeout(busyPollTimerRef.current);
          busyPollTimerRef.current = null;
        }
      };
    }
  }, [version?.active_run_id, pollingRunId, startPolling]);

  useEffect(() => {
    loadInitialData();
  }, [loadInitialData]);

  // Submit backtest
  const handleSubmitBacktest = async () => {
    if (!version || !catalog) return;

    if (version.restart_required) {
      setErrorMsg("原始碼已更新，服務需重新啟動後方可發起新回測");
      return;
    }
    if (version.active_run_id !== null || pollingRunId !== null) {
      setErrorMsg("後端目前有其他任務執行中（忙碌槽佔用），請稍後再試");
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);

    // Strict validation against the catalog bounds; the backend repeats every check.
    const problems = strategy
      ? [...paramProblems(strategy, params, warmupBars), ...minWarmupProblems(strategy, warmupBars, dataset),
         ...warmupBarsProblems(warmupBars, dataset)]
      : ["策略清單尚未載入"];
    if (!strategy || problems.length) {
      setErrorMsg(problems[0]);
      setSubmitting(false);
      return;
    }

    const payload: BacktestRequest = {
      strategy_id: strategy.id,
      dataset_id: dataset?.id || "synthetic-btc-15m-v1",
      parameters: {
        ...Object.fromEntries(paramSpecs(strategy).map((spec) => [spec.name, Number(params[spec.name])])),
        quantity: String(quantity).trim(),
      },
      initial_balance: String(initialBalance).trim(),
      fee_rate: String(feeRate).trim(),
      slippage_bps: String(slippageBps).trim(),
      warmup_bars: Number(warmupBars),
    };

    try {
      const initialStatus = await researchApi.submitBacktest(payload, version.build_id);
      if (!isMountedRef.current) return;
      setOpenSubmitDialog(false);
      // Immediately start non-overlapping poll
      startPolling(initialStatus.run_id);
    } catch (err) {
      if (!isMountedRef.current) return;
      if (err instanceof ResearchApiError) {
        if (err.status === 409) {
          setErrorMsg(`後端拒絕提交 [409]: ${err.detail}（服務忙碌或版本不符）`);
        } else if (err.status === 422) {
          setErrorMsg(`請求欄位不合契約 [422]: ${err.detail}`);
        } else {
          setErrorMsg(`提交失敗 [${err.status}]: ${err.detail}`);
        }
      } else {
        setErrorMsg("網路傳輸異常，未確認提交結果。請檢查歷史清單確認任務狀態，勿盲目重複點擊。");
      }
    } finally {
      if (isMountedRef.current) {
        setSubmitting(false);
      }
    }
  };

  const isRestartRequired = version?.restart_required === true;
  const isBusy = (version?.active_run_id !== null && version?.active_run_id !== undefined) || pollingRunId !== null;
  const backtestRuns = runs.filter((r) => r.kind === "backtest");

  // Derive parameters from actual selected run / result
  const activeRequest = result?.request || selectedRun?.request;
  const perf = result?.result?.performance;
  const liquidation = result?.result?.liquidation ?? null;
  const activeStrategy = pickStrategy(catalog?.strategies, activeRequest?.strategy_id ?? strategy?.id ?? null);
  const formProblems = strategy
    ? [...paramProblems(strategy, params, warmupBars), ...minWarmupProblems(strategy, warmupBars, dataset),
         ...warmupBarsProblems(warmupBars, dataset)]
    : [];

  // Switching strategy (or the Donchian dataset) restores defaults that fit the bounds and data length.
  const applyDefaults = (sid: string, target = dataset) => {
    if (!catalog) return;
    const meta = pickStrategy(catalog.strategies, sid);
    if (meta?.preset) {
      setParams({ ...meta.preset.parameters });
      // Whole days for a daily strategy; at least the look-back window for a strategies/ folder one.
      setWarmupBars(Math.max(minWarmupBars(meta, target), meta.preset.parameters[meta.warmup.covers] ?? 0));
      setQuantity(meta.preset.quantity);
      return;
    }
    if (sid === DONCHIAN_ID) {
      const preset = donchianParams(target);
      setParams(preset.params);
      setWarmupBars(preset.warmup);
      return;
    }
    const defaults = Object.entries(catalog.defaults.parameters).filter(([name]) => name !== "quantity");
    setParams(Object.fromEntries(defaults) as Record<string, number>);
    setWarmupBars(catalog.defaults.warmup_bars);
  };
  const changeStrategy = (sid: string) => {
    setStrategyId(sid);
    applyDefaults(sid);
  };
  const changeDataset = (id: string) => {
    setDatasetId(id);
    if (strategy?.id === DONCHIAN_ID || strategy?.preset) applyDefaults(strategy.id, pickDataset(catalog?.datasets, id));
  };
  const isRunning = selectedRun?.status === "running" || selectedRun?.status === "queued";
  const isFailed = selectedRun?.status === "failed";

  return (
    <AppShell>
      <QuantLabSubNav active="backtest" />
      <PageHead
        code="RESEARCH // BACKTEST"
        title="歷史回測中心"
        desc="單合約收盤 K 線回測 · Decimal 精準結算"
        right={
          <div className="flex items-center gap-1.5">
            {pollingRunId && (
              <span className="flex items-center gap-1.5 px-2.5 py-1 text-xs font-mono bg-primary/10 border border-primary/30 text-primary rounded">
                <RefreshCw className="size-3 animate-spin" />
                <span>執行中 {pollingRunId.slice(0, 8)}</span>
              </span>
            )}
            <V2IconButton
              id="btn-refresh-backtest"
              size="sm"
              tooltip="重新整理清單"
              onClick={() => loadInitialData()}
              className="v2-icon-hover"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
            </V2IconButton>
            <V2Tooltip
              label={
                isRestartRequired
                  ? "原始碼已變更，後端需重啟後才可提交"
                  : isBusy
                  ? "後端目前執行任務中"
                  : "發起新回測"
              }
              side="bottom"
            >
              <Button
                id="btn-open-backtest-modal"
                onClick={() => setOpenSubmitDialog(true)}
                size="sm"
                disabled={submitting || isBusy || isRestartRequired}
                className={cn(
                  "h-7 text-xs font-medium cursor-pointer",
                  isBusy || isRestartRequired
                    ? "bg-muted text-muted-foreground cursor-not-allowed opacity-60"
                    : "bg-primary text-primary-foreground hover:bg-primary/90"
                )}
              >
                <Play className="size-3.5 mr-1 fill-current" />
                {isBusy ? "計算中" : "發起回測"}
              </Button>
            </V2Tooltip>
          </div>
        }
      />

      {!showcaseEnabled && <CorePortfolioBacktestLabPanel mode="backtest" />}

      <div className="space-y-3">
        {/* ==================== 狀態指示與版本橫幅 ==================== */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-md border border-white/[0.07] bg-surface px-4 py-2.5 text-xs">
          <div className="flex items-center gap-3 flex-wrap">
            <span className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-t1 font-mono font-semibold",
              version ? "bg-up/12 text-up" : "bg-down/14 text-down"
            )}>
              <span className={cn("size-1.5 rounded-full", version ? "bg-up" : "bg-down")} />
              {showcaseEnabled ? "預覽假資料" : version ? "研究服務在線" : "服務離線"}
            </span>
            <span className="text-muted-foreground font-sans">
              策略 <strong className="text-foreground font-medium ml-1">{activeStrategy?.name || "SMA 趨勢 (Long / Flat)"}</strong>
            </span>
            <span className="opacity-30">·</span>
            <span className="text-muted-foreground font-sans">
              資料集 <strong className="text-foreground font-medium ml-1">{dataset?.name || "合成 BTC 15m (96 根)"}</strong>
            </span>
          </div>

          <div className="flex items-center gap-2.5 text-t2 font-mono text-muted-foreground">
            <span>版本 <strong className="text-primary">{version?.build_id ? version.build_id.slice(0, 8) : "--"}</strong></span>
            {isRestartRequired && (
              <span className="text-warn font-semibold bg-warn/12 px-2 py-0.5 rounded-full text-t1">
                需重啟服務
              </span>
            )}
            <span className="opacity-30">·</span>
            <span>合約 <strong className="text-foreground">{dataset?.symbol ?? "BTC-USDT-SWAP"}</strong></span>
          </div>
        </div>

        {errorMsg && (
          <div className="flex items-center gap-2 rounded-md border border-down/35 bg-down/10 px-4 py-2.5 text-xs font-sans text-down">
            <AlertCircle className="size-4 shrink-0 text-down" />
            <span>{errorMsg}</span>
          </div>
        )}

        {/* ==================== 頂部核心指標（Sentrix 級別清晰分層 KPI 條） ==================== */}
        <div
          id="backtest-summary-kpis"
          data-selected-run-id={selectedRun?.run_id || ""}
          data-result-run-id={result?.run_id || ""}
          data-result-period={activeRequest?.parameters?.period ?? ""}
          data-result-params={formatParams(activeRequest?.parameters)}
          data-result-net-pnl={perf?.net_pnl ?? ""}
          data-result-trade-count={perf?.trade_count ?? ""}
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-white/[0.07] bg-surface px-4 py-3 text-xs"
        >
          <div className="flex items-center gap-4 flex-wrap">
            <div className="flex flex-col">
              <span className="text-t1 font-sans text-muted-foreground">累計報酬率</span>
              <strong className={cn("font-mono font-semibold text-base tabular-nums leading-tight mt-0.5", perf && signOf(perf.return_pct) === "negative" ? "text-down" : "text-up")}>
                {perf ? formatDecimal(perf.return_pct, { digits: 2, sign: true, suffix: "%" }) : "--"}
              </strong>
            </div>
            <span className="h-6 w-px bg-white/[0.07] hidden sm:inline-block" />
            <div className="flex flex-col">
              <span className="text-t1 font-sans text-muted-foreground">淨損益</span>
              <strong className={cn("font-mono font-semibold text-sm tabular-nums leading-tight mt-0.5", perf && signOf(perf.net_pnl) === "negative" ? "text-down" : "text-up")}>
                {perf ? formatDecimal(perf.net_pnl, { digits: 2, sign: true, suffix: " USDT" }) : "--"}
              </strong>
            </div>
            <span className="h-6 w-px bg-white/[0.07] hidden sm:inline-block" />
            <div className="flex flex-col">
              <span className="text-t1 font-sans text-muted-foreground">最大回撤</span>
              <strong className="font-mono font-semibold text-sm text-down tabular-nums leading-tight mt-0.5">{perf ? formatDrawdownPct(perf.max_drawdown_pct) : "--"}</strong>
            </div>
            <span className="h-6 w-px bg-white/[0.07] hidden sm:inline-block" />
            <div className="flex flex-col">
              <span className="text-t1 font-sans text-muted-foreground">成交筆數</span>
              <strong className="font-mono font-semibold text-sm text-foreground tabular-nums leading-tight mt-0.5">
                {perf ? `${perf.trade_count} 筆` : "--"}
                <span className="text-t1 font-sans font-normal text-muted-foreground/75 ml-1">單邊撮合</span>
              </strong>
            </div>
            <span className="h-6 w-px bg-white/[0.07] hidden sm:inline-block" />
            <div className="flex flex-col">
              <span className="text-t1 font-sans text-muted-foreground">往返勝率</span>
              <div className="mt-0.5 leading-tight">
                {result?.trade_stats?.win_rate != null ? (
                  <V2Tooltip label={result.trade_stats.notice ?? ""} disabled={!result.trade_stats.notice} side="top">
                    <strong className="font-mono font-semibold text-sm text-foreground tabular-nums" data-testid="backtest-header-win-rate">
                      {formatRatioPct(result.trade_stats.win_rate, { sign: false })}
                      <span className="text-t1 font-normal text-muted-foreground ml-1.5">
                        ({result.trade_stats.wins}/{result.trade_stats.closed_trips}) · 賺賠比 {formatDecimal(result.trade_stats.payoff_ratio, { digits: 2 })} · 期望{" "}
                        <span className={cn(signOf(result.trade_stats.expectancy) === "negative" ? "text-down" : "text-up")}>
                          {formatDecimal(result.trade_stats.expectancy, { digits: 2, sign: true, suffix: " USDT" })}
                        </span>
                      </span>
                    </strong>
                  </V2Tooltip>
                ) : !result ? (
                  <span className="font-mono text-sm text-muted-foreground">--</span>
                ) : (
                  <span className="text-muted-foreground/70 font-sans text-t2">
                    {result.trade_stats ? "沒有已平倉的往返交易" : "舊紀錄沒有往返統計"}
                  </span>
                )}
              </div>
            </div>
          </div>
          <div className="flex items-center gap-3 text-t2 text-muted-foreground font-sans">
            <span>初始 <strong className="font-mono text-foreground tabular-nums">{perf ? formatDecimal(perf.initial_equity, { prefix: "$" }) : "--"}</strong></span>
            <span className="opacity-30">·</span>
            <span>期末 <strong className="font-mono text-primary font-semibold tabular-nums">{perf ? formatDecimal(perf.final_equity, { prefix: "$" }) : "--"}</strong></span>
            <span className="text-warn/85 text-t1 hidden xl:inline">期末估值，未強制平倉</span>
          </div>
        </div>

        {result && !resultLoading && result.equity_wiped_out && (
          <p data-testid="backtest-wiped-out"
             className="rounded border border-rose-400/40 bg-rose-400/5 px-3 py-1.5 text-xs text-rose-400">
            <strong className="font-semibold">
              {liquidation ? (
                <>
                  {formatDateTimeWithYear(liquidation.time_ms)}（台北）被強平：以{" "}
                  {formatDecimal(liquidation.fill_price, { digits: 1 })} 平倉
                  {liquidation.gapped ? "（跳空越過強平價，以開盤價成交）" : ""}，之後停止交易。
                </>
              ) : (
                <>
                  權益在 {formatDateTimeWithYear(result.equity_wiped_out.time_ms)}（台北）跌破 0（最低{" "}
                  {formatDecimal(result.equity_wiped_out.min_equity, { digits: 2, suffix: " USDT" })}）。
                </>
              )}
            </strong>{" "}
            {result.equity_wiped_out.notice}
          </p>
        )}

        {/* ==================== 定案：水下載回撤圖、月度收益熱力矩陣與 KLineChart 視圖 ==================== */}
        <BacktestUnderwaterChart
          equityCurve={result?.result?.equity_curve}
          drawdownCurve={result?.drawdown_curve}
          trades={result?.result?.trades}
          initialEquity={perf?.initial_equity}
          symbolLabel={`${activeStrategy?.name ?? "STRATEGY"} · EQUITY`}
          currentEquity={perf ? formatDecimal(perf.final_equity, { suffix: " USDT" }) : undefined}
          returnPct={perf?.return_pct}
          maxDrawdownPct={perf?.max_drawdown_pct}
          dataNotice={result?.data_notice}
          sampling={result?.curve_sampling}
          loading={resultLoading}
        />

        {result && !resultLoading && result.trade_stats && (
          <TradeStatsPanel stats={result.trade_stats} />
        )}

        {result && !resultLoading && <DailyLossLimitsPanel value={result.daily_loss_limits} />}

        {result && !resultLoading && (
          <CostBreakdownPanel
            view={result.costs ? costViewFromBreakdown(result.costs) : null}
            meta="價格損益 = 淨損益 + 手續費 + 滑價 + 資金費"
            testId="backtest-cost-breakdown"
            equitySized={activeStrategy?.sizing === "vol_target"}
          />
        )}

        {/* ==================== 主體分割：左欄回測歷史與約束，右欄模擬成交流 ==================== */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* 左欄：回測任務列表 (5 欄) */}
          <div className="lg:col-span-5 flex min-w-0 flex-col gap-4">
            <Panel
              title="歷史回測清單"
              meta={<span className="text-t2 text-muted-foreground font-mono">{backtestRuns.length} 項紀錄</span>}
            >
              <div
                tabIndex={0}
                aria-label="歷史回測清單"
                className="space-y-2 max-h-[300px] overflow-y-auto pr-1 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary/60 rounded"
              >
                {backtestRuns.length === 0 ? (
                  <p className="text-xs text-muted-foreground py-4 text-center">尚無回測任務紀錄</p>
                ) : (
                  backtestRuns.map((run) => {
                    const isSelected = selectedRun?.run_id === run.run_id;
                    const paramsText = formatParams(run.request?.parameters);
                    const qtyVal = run.request?.parameters?.quantity;
                    return (
                      <div
                        key={run.run_id}
                        data-run-id={run.run_id}
                        data-selected={isSelected ? "true" : "false"}
                        onClick={() => selectRun(run)}
                        className={cn(
                          "group cursor-pointer rounded-lg border p-3 transition-all",
                          isSelected
                            ? "border-primary bg-primary/5 shadow-xs"
                            : "border-border/60 bg-surface/40 hover:border-border hover:bg-surface/70"
                        )}
                      >
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-2">
                            {run.status === "complete" ? (
                              <CheckCircle2 className={cn("size-3.5", isSelected ? "text-primary" : "text-muted-foreground")} />
                            ) : run.status === "failed" ? (
                              <XCircle className="size-3.5 text-rose-400" />
                            ) : (
                              <Clock className="size-3.5 text-amber-400 animate-spin" />
                            )}
                            <span className="font-medium text-xs text-foreground">
                              {shortName(run.request?.strategy_id)} 回測 · {paramsText || "?"}
                            </span>
                          </div>
                          <span className={cn(
                            "font-mono text-t2 px-1.5 py-0.2 rounded font-semibold",
                            run.status === "complete" ? "text-emerald-400 bg-emerald-500/10 border border-emerald-500/30" :
                            run.status === "failed" ? "text-rose-400 bg-rose-500/10 border border-rose-500/30" :
                            "text-amber-400 bg-amber-400/10 border border-amber-400/30"
                          )}>
                            {run.status.toUpperCase()}
                          </span>
                        </div>
                        <div className="mt-2 flex items-center justify-between text-t2 font-mono text-muted-foreground">
                          <span>{run.request?.dataset_id || "synthetic-btc"} · qty={qtyVal || "?"}</span>
                          <span>{formatUtcTime(run.created_at)}</span>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </Panel>

            <Panel title="本筆任務約束與參數" className="flex-1">
              <div className="space-y-2.5 text-xs">
                <div className="flex items-center justify-between border-b border-border/50 pb-2">
                  <span className="text-muted-foreground">K 線週期取樣</span>
                  <span className="font-mono text-foreground font-medium">Closed Bar（次根開盤市價撮合）</span>
                </div>
                <div className="flex items-center justify-between border-b border-border/50 pb-2">
                  <span className="text-muted-foreground">
                    策略參數{activeRequest ? ` (${shortName(activeRequest.strategy_id)})` : ""}
                  </span>
                  <span className="font-mono text-foreground font-medium">{formatParams(activeRequest?.parameters) || "--"}</span>
                </div>
                <div className="flex items-center justify-between border-b border-border/50 pb-2">
                  <span className="text-muted-foreground">下單數量 (quantity)</span>
                  <span className="font-mono text-foreground font-medium">{activeRequest?.parameters?.quantity ?? "--"} 份合約</span>
                </div>
                <div className="flex items-center justify-between border-b border-border/50 pb-2">
                  <span className="text-muted-foreground">預熱根數 (warmup_bars)</span>
                  <span className="font-mono text-foreground font-medium">{activeRequest?.warmup_bars ?? "--"} 根（不計入交易績效）</span>
                </div>
                <div className="flex items-center justify-between border-b border-border/50 pb-2">
                  <span className="text-muted-foreground">手續費費率 (fee_rate)</span>
                  <span className="font-mono text-foreground font-medium">{activeRequest?.fee_rate ?? "--"}</span>
                </div>
                <div className="flex items-center justify-between border-b border-border/50 pb-2">
                  <span className="text-muted-foreground">滑價模型 (slippage_bps)</span>
                  <span className="font-mono text-foreground font-medium">{activeRequest?.slippage_bps ?? "--"} bps</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-muted-foreground">資金費與平倉</span>
                  <span className="font-mono text-foreground font-medium">
                    {activeRequest && activeRequest.dataset_id !== "synthetic-btc-15m-v1"
                      ? `資料集實際費率${perf ? `（本次 ${formatDecimal(perf.funding_paid, { digits: 4, suffix: " USDT" })}）` : ""}${
                          result?.funding_coverage && !result.funding_coverage.complete && result.funding_coverage.from_ms
                            ? ` · 僅涵蓋 ${formatUtcTime(result.funding_coverage.from_ms)} 之後`
                            : ""} · 期末估值平倉`
                      : "明示零資金費 · 期末估值平倉"}
                  </span>
                </div>
                <div className="flex items-center justify-between border-t border-border/50 pt-2" data-testid="backtest-margin-model">
                  <span className="text-muted-foreground">保證金與強平</span>
                  <V2Tooltip label={result?.margin_model?.tiers_sha256 ?? ""} disabled={!result?.margin_model?.tiers_sha256} side="top">
                    <span className="font-mono text-foreground font-medium text-right">
                      {!result
                        ? "--"
                        : !result.margin_model
                          ? "舊結果：未啟用保證金模型"
                          : result.margin_model.enabled
                            ? `全倉檔位模型 · 檔位 ${result.margin_model.tiers_sha256?.slice(0, 12)}…${
                                liquidation ? " · 已強平" : ""}${
                                result.result.margin_rejection_count ? ` · 保證金不足拒單 ${result.result.margin_rejection_count} 次` : ""}`
                            : `未啟用：${result.margin_model.reason_text ?? result.margin_model.reason}`}
                    </span>
                  </V2Tooltip>
                </div>
              </div>
            </Panel>
          </div>

          {/* 右欄：回測成交明細 (7 欄) */}
          <div className="lg:col-span-7 flex min-w-0 flex-col gap-4">
            <Panel
              className="flex-1"
              title={`模擬逐筆成交流 · ${activeRequest?.strategy_id || "sma-trend"}`}
              meta={
                <span className="text-t2 font-mono text-muted-foreground">
                  {result?.result?.trades?.length || 0} 筆成交 · Decimal 精準結算
                </span>
              }
            >
              <div
                tabIndex={0}
                aria-label="模擬逐筆成交流"
                className="overflow-x-auto max-h-[380px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary/60 rounded"
              >
                <table className="w-full text-left border-collapse text-xs">
                  <thead className="border-b border-border text-t2 text-muted-foreground bg-surface sticky top-0 z-10 whitespace-nowrap">
                    <tr>
                      <th className="py-2 px-3 font-normal">時間 (UTC)</th>
                      <th className="py-2 px-3 font-normal">方向</th>
                      <th className="py-2 px-3 text-right font-normal">成交價</th>
                      <th className="py-2 px-3 text-right font-normal">數量</th>
                      <th className="py-2 px-3 text-right font-normal">手續費</th>
                      <th className="py-2 px-3 text-right font-normal">已實現 PnL</th>
                      <th className="py-2 px-3 text-right font-normal">持倉後</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/40 font-mono">
                    {resultLoading ? (
                      <tr>
                        <td colSpan={7} className="py-8 text-center text-muted-foreground">
                          <Loader2 className="size-4 animate-spin inline mr-1 text-primary" />
                          載入成交紀錄中...
                        </td>
                      </tr>
                    ) : isRunning ? (
                      <tr>
                        <td colSpan={7} className="py-8 text-center text-amber-400">
                          <Clock className="size-4 animate-spin inline mr-1" />
                          任務仍在執行中 ({selectedRun?.status})，尚未產生最終結果
                        </td>
                      </tr>
                    ) : isFailed ? (
                      <tr>
                        <td colSpan={7} className="py-8 text-center text-rose-400">
                          <XCircle className="size-4 inline mr-1" />
                          任務執行失敗: {selectedRun?.error || "未知錯誤"}
                        </td>
                      </tr>
                    ) : !result?.result?.trades || result.result.trades.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="py-8 text-center text-muted-foreground">
                          此回測期間無產生任何成交撮合
                        </td>
                      </tr>
                    ) : (
                      result.result.trades.map((t, idx) => {
                        const isBuy = !t.quantity.startsWith("-");
                        return (
                          <tr key={idx} className="hover:bg-secondary/30 transition-colors">
                            <td className="py-2.5 px-3 text-t3 text-muted-foreground">
                              {formatUtcTime(t.time_ms)}
                            </td>
                            <td className="py-2.5 px-3">
                              <span className={cn(
                                "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-t1 font-semibold",
                                isBuy ? "bg-up/10 text-up" : "bg-down/10 text-down"
                              )}>
                                {isBuy ? <ArrowDownLeft className="size-2.5" /> : <ArrowUpRight className="size-2.5" />}
                                {isBuy ? "BUY" : "SELL"}
                              </span>
                            </td>
                            <td className="py-2.5 px-3 text-right font-medium text-foreground">{t.price}</td>
                            <td className="py-2.5 px-3 text-right text-muted-foreground">{t.quantity}</td>
                            <td className="py-2.5 px-3 text-right text-muted-foreground">{t.fee} USDT</td>
                            <td className={cn(
                              "py-2.5 px-3 text-right font-medium",
                              signOf(t.realized_pnl) === "negative" ? "text-down" : "text-up"
                            )}>
                              {signOf(t.realized_pnl) === "positive" ? `+${t.realized_pnl}` : t.realized_pnl} USDT
                            </td>
                            <td className="py-2.5 px-3 text-right text-muted-foreground font-semibold">
                              {t.position_after}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </Panel>

            {/* 回測底層假設說明 */}
            {result?.result?.assumptions && (
              <div className="rounded-lg border border-border/60 bg-surface/40 p-3 text-t3 text-muted-foreground space-y-1">
                <div className="flex items-center gap-1.5 font-medium text-foreground text-xs mb-1">
                  <Layers className="size-3.5 text-primary" />
                  <span>底層架構假設（P7 Decimal 研究核心）</span>
                </div>
                <ul className="list-disc list-inside space-y-0.5 font-mono text-t2">
                  {result.result.assumptions.slice(0, 4).map((a, i) => (
                    <li key={i}>{a}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* ==================== 發起新回測 Dialog ==================== */}
      <Dialog open={openSubmitDialog} onOpenChange={setOpenSubmitDialog}>
        <DialogContent
          className="v2-modal-surface rounded-xl max-w-xl"
          style={{
            background: "var(--v2-popover, var(--popover))",
            borderColor: "var(--v2-border-strong, var(--border))",
          }}
          onInteractOutside={(e) => e.preventDefault()}
        >
          <DialogHeader>
            <DialogTitle className="text-t4 font-semibold text-foreground flex items-center gap-2">
              <Play className="size-4 text-primary fill-current" />
              發起 Closed Bar 策略回測
            </DialogTitle>
            <DialogDescription className="text-t2 text-muted-foreground">
              嚴格遵循 Decimal 計算契約 · 單合約、單週期已收盤 K 線
            </DialogDescription>
          </DialogHeader>

          <div className="min-w-0 space-y-3 py-1">
            <div className="space-y-1">
              <Label className="text-t2 text-muted-foreground">選擇登錄策略</Label>
              <StrategyPicker strategies={catalog?.strategies ?? []} value={strategy?.id ?? null} onChange={changeStrategy} />
            </div>

            <div className="space-y-1">
              <Label className="text-t2 text-muted-foreground">標的與資料集</Label>
              <DatasetPicker datasets={catalog?.datasets ?? []} value={dataset?.id ?? null} onChange={changeDataset} />
            </div>

            <div className="grid grid-cols-2 gap-3">
              {(strategy ? paramSpecs(strategy) : []).map((spec) => (
                <div key={spec.name} className="space-y-1">
                  <Label className="text-t2 text-muted-foreground">
                    {paramLabel(spec.name)} (<span className="font-mono">{spec.name}: {spec.min}~{spec.max}</span>)
                  </Label>
                  <Input
                    type="number"
                    min={spec.min}
                    max={spec.max}
                    value={params[spec.name] ?? spec.min}
                    onChange={(e) => setParams((current) => ({ ...current, [spec.name]: parseInt(e.target.value) || spec.min }))}
                    className="font-mono text-base sm:text-t2 bg-background h-8"
                  />
                </div>
              ))}

              <div className="space-y-1">
                <Label className="text-t2 text-muted-foreground">
                    {strategy?.sizing === "vol_target" ? "合約數量上限 (quantity: 1~1000000，合約數量依權益與波動計算)" : "下單合約數量 (quantity: 1~1000000)"}
                  </Label>
                <Input
                  type="text"
                  value={quantity}
                  onChange={(e) => setQuantity(e.target.value)}
                  className="font-mono text-base sm:text-t2 bg-background h-8"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label className="text-t2 text-muted-foreground">初始本金 (USDT)</Label>
                <Input
                  type="text"
                  value={initialBalance}
                  onChange={(e) => setInitialBalance(e.target.value)}
                  className="font-mono text-base sm:text-t2 bg-background h-8"
                />
              </div>

              <div className="space-y-1">
                <Label className="text-t2 text-muted-foreground">
                  {strategy?.warmup.min_days
                    ? `預熱根數 (warmup: >= ${minWarmupBars(strategy, dataset)} 根，${strategy.warmup.min_days} 天)`
                    : `預熱根數 (warmup: >= ${strategy?.warmup.covers ?? "period"})`}
                </Label>
                <Input
                  type="number"
                  min={strategy ? params[strategy.warmup.covers] : 2}
                  max={strategy ? strategy.warmup.below - 1 : 63}
                  value={warmupBars}
                  onChange={(e) => setWarmupBars(parseInt(e.target.value) || (strategy ? params[strategy.warmup.covers] : 2))}
                  className="font-mono text-base sm:text-t2 bg-background h-8"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label className="text-t2 text-muted-foreground">手續費率 (fee_rate)</Label>
                <Input
                  type="text"
                  value={feeRate}
                  onChange={(e) => setFeeRate(e.target.value)}
                  className="font-mono text-base sm:text-t2 bg-background h-8"
                />
              </div>

              <div className="space-y-1">
                <Label className="text-t2 text-muted-foreground">滑價 (slippage_bps)</Label>
                <Input
                  type="text"
                  value={slippageBps}
                  onChange={(e) => setSlippageBps(e.target.value)}
                  className="font-mono text-base sm:text-t2 bg-background h-8"
                />
              </div>
            </div>

            {formProblems.length > 0 && (
              <ul className="space-y-0.5 text-t2 text-down">
                {formProblems.map((problem) => <li key={problem}>· {problem}</li>)}
              </ul>
            )}
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setOpenSubmitDialog(false)}
              className="text-xs h-8 cursor-pointer"
            >
              取消
            </Button>
            <Button
              id="btn-confirm-submit-backtest"
              type="button"
              size="sm"
              disabled={submitting || formProblems.length > 0}
              onClick={handleSubmitBacktest}
              className="text-xs h-8 bg-primary text-primary-foreground hover:bg-primary/90 font-medium cursor-pointer"
            >
              {submitting ? "提交中..." : "確認發起回測"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </AppShell>
  );
}
