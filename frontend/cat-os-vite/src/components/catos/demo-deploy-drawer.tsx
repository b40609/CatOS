/**
 * Localhost OKX Demo Bot approval, automated preflight and launch drawer.
 *
 * Allows the user to inspect what a strategy does, how much simulated capital it
 * uses, exit/risk rules and automated preflight checks (source hash, restart
 * consistency, Kill-Switch, active Bot, OKX Demo account state), type the
 * confirmation word personally, and launch + observe live status and next
 * decision time in one uninterrupted flow.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Clock,
  RefreshCw,
  ShieldCheck,
  Square,
  Terminal,
  X,
  XCircle,
} from "lucide-react";
import {
  approveAndStartDemoBot,
  fetchDemoBotDeployable,
  fetchDemoBotOverview,
  runDemoBotPreflight,
  stopDemoBotRun,
  type DemoBotErrorMeta,
} from "@/adapters/demo-bot-api-adapter";
import type {
  DemoBotDeployableDTO,
  DemoBotPreflightDTO,
  DemoBotRunSummaryDTO,
  DemoBotStartResponseDTO,
  DeployableStrategyDTO,
  DeploymentProfileDTO,
} from "@/contracts/demo-bot";
import { BUILDER_CODE_NOTICE, RISK_DISCLOSURE_LINES, RISK_DISCLOSURE_URL } from "@/lib/builder-code";
import { describeDemoControlError, formatNextDecision, formatTimeframeZh } from "@/lib/demo-bot-schedule";
import { formatDateTime, formatDecimal, shortId } from "@/lib/format";
import { paramLabel } from "@/lib/research-strategies";
import { cn } from "@/lib/utils";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2IconButton, V2Tooltip } from "@/v2/components/V2Tooltip";
import { V2Select } from "@/v2/components/V2Select";

const DISASTER_STOP_OPTIONS = [
  { pct: "5", label: "5%" },
  { pct: "10", label: "10%（建議）" },
  { pct: "15", label: "15%" },
  { pct: "0", label: "0%（不掛）" },
] as const;

export interface DemoDeployDrawerProps {
  open: boolean;
  initialStrategyId?: string | null;
  onClose: () => void;
  onChanged?: () => void;
  showcaseBlocked?: boolean;
}

function positionLabel(value: string | null | undefined): string {
  if (value === null || value === undefined) return "不適用";
  if (/^-?0+(\.0*)?$/.test(value)) return "空倉";
  return value.startsWith("-") ? "Short" : "Long";
}

/** Expand Python Decimal scientific strings like "1E+1" into plain decimal text without float rounding. */
function plainDecimalText(value: string | null | undefined): string {
  if (!value) return "—";
  const m = /^([+-]?)(\d+)(?:\.(\d+))?[eE]([+-]?\d+)$/.exec(value.trim());
  if (!m) return value;
  const [, sign, intPart, fracPart = "", expStr] = m;
  const exp = parseInt(expStr, 10);
  const digits = intPart + fracPart;
  const point = intPart.length + exp;
  let out: string;
  if (point <= 0) {
    out = "0." + "0".repeat(-point) + digits;
  } else if (point >= digits.length) {
    out = digits + "0".repeat(point - digits.length);
  } else {
    out = digits.slice(0, point) + "." + digits.slice(point);
  }
  out = out.replace(/(\.\d*?[1-9])0+$/, "$1").replace(/\.0+$/, "");
  return `${sign === "-" ? "-" : ""}${out}`;
}

export function DemoDeployDrawer({
  open,
  initialStrategyId,
  onClose,
  onChanged,
  showcaseBlocked = false,
}: DemoDeployDrawerProps) {
  const [catalog, setCatalog] = useState<DemoBotDeployableDTO | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState<string | null>(null);

  const [selectedStrategyId, setSelectedStrategyId] = useState<string>("");
  const [selectedPresetId, setSelectedPresetId] = useState<string>("");
  const [profile, setProfile] = useState<DeploymentProfileDTO | null>(null);
  const [disasterStopPct, setDisasterStopPct] = useState<string>("10");
  const [showAdvancedParams, setShowAdvancedParams] = useState(false);
  const [showCliDetails, setShowCliDetails] = useState(false);

  const [preflight, setPreflight] = useState<DemoBotPreflightDTO | null>(null);
  const [preflightLoading, setPreflightLoading] = useState(false);
  const [preflightError, setPreflightError] = useState<{ headline: string; detailText: string | null } | null>(null);

  const [confirmWordInput, setConfirmWordInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<{ headline: string; detailText: string | null } | null>(null);

  const [confirmingStopId, setConfirmingStopId] = useState<string | null>(null);
  const [stoppingRun, setStoppingRun] = useState(false);
  const [stopError, setStopError] = useState<string | null>(null);

  const [started, setStarted] = useState<DemoBotStartResponseDTO | null>(null);
  const [liveRun, setLiveRun] = useState<DemoBotRunSummaryDTO | null>(null);
  const [liveStopHint, setLiveStopHint] = useState<string | null>(null);
  const [nowTick, setNowTick] = useState(() => Date.now());

  const preflightAbortRef = useRef<AbortController | null>(null);
  const preflightSeqRef = useRef(0);

  const applyStrategy = useCallback((strategy: DeployableStrategyDTO) => {
    setSelectedStrategyId(strategy.strategy_id);
    const first = strategy.presets[0];
    if (first) {
      setSelectedPresetId(first.id);
      setProfile({ ...first.profile, parameters: { ...first.profile.parameters } });
    }
    setPreflight(null);
    setPreflightError(null);
    setConfirmWordInput("");
    setSubmitError(null);
    setConfirmingStopId(null);
    setStopError(null);
  }, []);

  // Load deployable strategies when opened.
  useEffect(() => {
    if (!open || showcaseBlocked) return;
    setStarted(null);
    setLiveRun(null);
    setLiveStopHint(null);
    setSubmitError(null);
    setConfirmWordInput("");
    setShowAdvancedParams(false);
    setShowCliDetails(false);
    setConfirmingStopId(null);
    setStopError(null);

    const controller = new AbortController();
    setCatalogLoading(true);
    setCatalogError(null);
    void fetchDemoBotDeployable(controller.signal).then((res) => {
      if (controller.signal.aborted) return;
      setCatalogLoading(false);
      if (!res.ok) {
        setCatalogError(describeDemoControlError(res.error, res.meta).headline);
        setCatalog(null);
        return;
      }
      setCatalog(res.data);
      setDisasterStopPct(res.data.risk_defaults.default_disaster_stop_pct || "10");
      const target =
        (initialStrategyId && res.data.strategies.find((s) => s.strategy_id === initialStrategyId)) ||
        res.data.strategies[0];
      if (target) {
        applyStrategy(target);
      }
    });
    return () => controller.abort();
  }, [open, initialStrategyId, showcaseBlocked, applyStrategy]);

  const selectedStrategy = useMemo(
    () => catalog?.strategies.find((s) => s.strategy_id === selectedStrategyId) ?? null,
    [catalog, selectedStrategyId],
  );

  // Trigger read-only preflight automatically whenever profile or disaster stop changes.
  const triggerPreflight = useCallback((nextProfile: DeploymentProfileDTO, stopPct: string) => {
    preflightAbortRef.current?.abort();
    const controller = new AbortController();
    preflightAbortRef.current = controller;
    const seq = ++preflightSeqRef.current;

    setPreflightLoading(true);
    setPreflightError(null);
    setSubmitError(null);
    void runDemoBotPreflight(nextProfile, stopPct, controller.signal).then((res) => {
      if (controller.signal.aborted || seq !== preflightSeqRef.current) return;
      setPreflightLoading(false);
      if (!res.ok) {
        setPreflight(null);
        setPreflightError(describeDemoControlError(res.error, res.meta));
        return;
      }
      setPreflight(res.data);
    });
  }, []);

  useEffect(() => {
    if (!open || showcaseBlocked || !profile || started) return;
    const timer = window.setTimeout(() => {
      triggerPreflight(profile, disasterStopPct);
    }, 600);
    return () => {
      window.clearTimeout(timer);
      preflightAbortRef.current?.abort();
    };
  }, [open, showcaseBlocked, profile, disasterStopPct, started, triggerPreflight]);

  // After launch, poll live Demo Bot overview every 2s so user sees warm-up -> running on the same screen.
  useEffect(() => {
    if (!open || !started) return;
    const controller = new AbortController();
    const poll = async () => {
      const res = await fetchDemoBotOverview(controller.signal);
      if (controller.signal.aborted || !res.ok) return;
      const match =
        (started.run_id && res.data.runs.find((r) => r.run_id === started.run_id)) ||
        (res.data.current && res.data.current.strategy_id === started.strategy_id ? res.data.current : null);
      if (match) {
        setLiveRun(match);
        if (res.data.current && res.data.current.run_id === match.run_id) {
          setLiveStopHint(res.data.current.stop_hint);
        }
      }
      setNowTick(Date.now());
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 2000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [open, started]);

  // Close with Escape only when not mid-submission.
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting && !stoppingRun) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, submitting, stoppingRun, onClose]);

  const { mounted, state: drawerState } = usePresence(open, 180);

  if (!mounted) return null;

  const expectedWord = preflight?.confirm_word ?? catalog?.confirm_word ?? "啟動模擬盤";
  const planMatchesForm = Boolean(
    preflight &&
      profile &&
      preflight.plan.strategy_id === profile.strategy_id &&
      preflight.plan.version === profile.version &&
      preflight.plan.timeframe_ms === profile.timeframe_ms &&
      preflight.plan.quantity === profile.quantity &&
      preflight.plan.warmup_bars === profile.warmup_bars &&
      preflight.plan.disaster_stop_pct === disasterStopPct &&
      JSON.stringify(preflight.plan.parameters) === JSON.stringify(profile.parameters),
  );
  const holdingBranchUntested = Boolean(
    preflight?.plan.holding_branch_untested ||
      preflight?.checks.some((c) => c.code === "holding_branch_untested"),
  );
  const canLaunch =
    !showcaseBlocked &&
    !preflightLoading &&
    !submitting &&
    planMatchesForm &&
    Boolean(preflight?.ready && preflight.preflight_token) &&
    confirmWordInput.trim() === expectedWord;

  async function handleStopBlockingRun(runId: string) {
    setStoppingRun(true);
    setStopError(null);
    const res = await stopDemoBotRun(runId);
    setStoppingRun(false);
    if (!res.ok) {
      setStopError(describeDemoControlError(res.error, res.meta).headline);
      return;
    }
    setConfirmingStopId(null);
    onChanged?.();
    if (profile) {
      triggerPreflight(profile, disasterStopPct);
    }
  }

  async function handleConfirmLaunch() {
    if (!preflight?.preflight_token || !canLaunch) return;
    setSubmitting(true);
    setSubmitError(null);
    const res = await approveAndStartDemoBot({
      preflightToken: preflight.preflight_token,
      confirm: confirmWordInput.trim(),
    });
    setSubmitting(false);
    if (!res.ok) {
      const meta: DemoBotErrorMeta | undefined = res.meta;
      setSubmitError(describeDemoControlError(res.error, meta));
      // Refresh preflight because the one-time token may have been spent or state changed.
      if (profile && res.error !== "confirmation_required") {
        triggerPreflight(profile, disasterStopPct);
      }
      return;
    }
    setStarted(res.data);
    onChanged?.();
  }

  function updateQuantity(raw: string) {
    if (!profile) return;
    const cleaned = raw.replace(/[^0-9]/g, "");
    if (!cleaned) return;
    const n = Math.min(1000000, Math.max(1, Number.parseInt(cleaned, 10)));
    setPreflight(null);
    setSelectedPresetId("custom");
    setProfile({ ...profile, quantity: String(n) });
  }

  function updateTimeframe(tfMs: number) {
    if (!profile) return;
    setPreflight(null);
    setSelectedPresetId("custom");
    setProfile({ ...profile, timeframe_ms: tfMs });
  }

  function updateParam(name: string, raw: string) {
    if (!profile || !selectedStrategy) return;
    const parsed = Number.parseInt(raw, 10);
    if (!Number.isFinite(parsed)) return;
    const nextParams = { ...profile.parameters, [name]: parsed };
    const lookbackVal = nextParams[selectedStrategy.lookback_param] ?? profile.warmup_bars;
    setPreflight(null);
    setSelectedPresetId("custom");
    setProfile({
      ...profile,
      parameters: nextParams,
      warmup_bars: Math.max(profile.warmup_bars, lookbackVal),
    });
  }

  function selectPreset(presetId: string, nextProfile: DeploymentProfileDTO) {
    setPreflight(null);
    setSelectedPresetId(presetId);
    setProfile({ ...nextProfile, parameters: { ...nextProfile.parameters } });
  }

  function updateDisasterStop(pct: string) {
    setPreflight(null);
    setDisasterStopPct(pct);
  }

  const nextDecisionPlan = formatNextDecision(preflight?.plan.next_decision_at_ms, nowTick);
  const liveNextDecision = formatNextDecision(
    liveRun?.next_decision_at_ms ?? started?.next_decision_at_ms,
    nowTick,
  );
  const liveState = liveRun?.state ?? started?.run_state ?? "starting";

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label="在 OKX 模擬盤啟用策略"
      data-testid="demo-deploy-drawer"
    >
      {/* Form drawer intentionally does NOT close on backdrop click (mobile-web UX guardrail). */}
      <div
        data-state={drawerState}
        className="v2-backdrop fixed inset-0 bg-black/68 backdrop-blur-[3px]"
      />
      <div
        data-state={drawerState}
        style={{
          background: "color-mix(in srgb, var(--v2-popover, #11141b) 97%, transparent)",
          backdropFilter: "blur(24px)",
          WebkitBackdropFilter: "blur(24px)",
          borderLeft: "1px solid var(--v2-border-strong, rgba(255,255,255,0.12))",
          transform: drawerState === "open" ? "translateX(0)" : "translateX(24px)",
          opacity: drawerState === "open" ? 1 : 0,
          transition: "transform 200ms cubic-bezier(0.22, 1, 0.36, 1), opacity 180ms ease-out",
        }}
        className="relative z-10 flex h-[100dvh] w-full max-w-[640px] flex-col text-foreground shadow-2xl"
      >
        {/* Header */}
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-white/[0.08] px-5 py-3.5">
          <div className="min-w-0">
            <h2 className="truncate text-base font-semibold tracking-tight text-foreground">
              {started ? "模擬盤 Bot 啟動狀態" : "啟用 OKX 模擬盤策略"}
            </h2>
            <p className="mt-0.5 truncate text-t2 text-muted-foreground">
              {started
                ? "僅連 OKX 模擬盤 · 自動同步預熱與運行狀態"
                : "核對策略、模擬資金與風控後啟動（不觸碰實盤）"}
            </p>
          </div>
          <V2IconButton
            tooltip="關閉"
            shortcut="Esc"
            onClick={onClose}
            disabled={submitting || stoppingRun}
            aria-label="關閉視窗"
            className="v2-icon-hover shrink-0"
          >
            <X className="size-4" />
          </V2IconButton>
        </header>

        {/* Scrollable body */}
        <div className="flex-1 overflow-y-auto overscroll-contain touch-pan-y px-5 py-5 space-y-5 custom-scrollbar">
          {showcaseBlocked ? (
            <div className="rounded-md border border-warn/35 bg-warn/10 p-4 text-sm text-warn">
              目前處於「介面預覽假資料」模式，請先關閉預覽模式回到本機真實服務後，再執行模擬盤核准與啟動。
            </div>
          ) : started ? (
            /* Post-launch live status view (same screen!) */
            <div className="space-y-4" data-testid="demo-deploy-launched">
              <div
                className={cn(
                  "rounded-md border p-4",
                  liveState === "running"
                    ? "border-up/40 bg-up/10"
                    : liveState === "stopped" || liveState === "failed"
                      ? "border-down/40 bg-down/10"
                      : "border-primary/40 bg-primary/10",
                )}
              >
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <span
                      className={cn(
                        "size-2.5 shrink-0 rounded-full",
                        liveState === "running"
                          ? "bg-up"
                          : liveState === "stopped" || liveState === "failed"
                            ? "bg-down"
                            : "bg-primary",
                      )}
                    />
                    <span className="text-base font-semibold text-foreground">
                      {liveState === "running"
                        ? "模擬盤運行中"
                        : liveState === "stopped"
                          ? "Bot 已停止"
                          : liveState === "failed"
                            ? "Bot 發生錯誤停止"
                            : "已啟動 · 正在載入歷史 K 線預熱"}
                    </span>
                  </div>
                  <span className="font-mono text-xs text-muted-foreground">
                    {started.approval_created ? "本次已核准" : "沿用有效核准"} · {shortId(started.approval_id)}
                  </span>
                </div>
                <p className="mt-2 text-xs text-foreground/85">
                  {liveState === "running"
                    ? "預熱已完成並進入即時監看，接下來會依照收盤週期自動執行策略判斷，平時空倉等待屬於正常狀態。"
                    : liveState === "stopped" || liveState === "failed"
                      ? liveStopHint || `停止原因：${liveRun?.stop_reason ?? "未知"}`
                      : "Bot 已在獨立背景程序執行，通常需數秒抓取已收盤 K 線完成預熱，畫面每 2 秒自動更新。"}
                </p>
              </div>

              {/* Three headline metrics right after launch */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-3.5 py-3">
                  <div className="text-t2 text-muted-foreground">目前部位 / 成交</div>
                  <div className="mt-1 font-mono text-base font-semibold tabular-nums text-foreground">
                    {positionLabel(liveRun?.position ?? started.position)}
                  </div>
                  <div className="mt-0.5 font-mono text-t1 text-muted-foreground">
                    累計 {liveRun?.bars ?? started.bars} 根 · {liveRun?.fills ?? started.fills} 筆成交
                  </div>
                </div>

                <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-3.5 py-3">
                  <div className="text-t2 text-muted-foreground">下一次策略判斷</div>
                  <div className="mt-1 text-sm font-semibold text-primary">
                    {liveNextDecision ? liveNextDecision.label : "等待預熱完成"}
                  </div>
                  <div className="mt-0.5 font-mono text-t1 text-muted-foreground">
                    {liveNextDecision ? liveNextDecision.countdown : formatTimeframeZh(started.timeframe_ms)}
                  </div>
                </div>

                <div className="rounded-xl border border-white/[0.08] bg-white/[0.02] px-3.5 py-3">
                  <div className="text-t2 text-muted-foreground">OKX 保底停損</div>
                  <div className="mt-1 font-mono text-base font-semibold tabular-nums text-foreground">
                    {started.disaster_stop_pct === "0" ? "未啟用（0%）" : `${started.disaster_stop_pct}%`}
                  </div>
                  <div className="mt-0.5 font-mono text-t1 text-muted-foreground">
                    run {shortId(liveRun?.run_id ?? started.run_id)}
                  </div>
                </div>
              </div>

              <div className="rounded-xl border border-white/[0.07] bg-white/[0.015] px-4 py-3 text-xs text-muted-foreground space-y-1">
                <div className="flex justify-between gap-2">
                  <span>策略</span>
                  <span className="font-mono text-foreground">{started.strategy_id}@{started.version}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span>合約與週期</span>
                  <span className="font-mono text-foreground">
                    {started.inst_id} · {formatTimeframeZh(started.timeframe_ms)}
                  </span>
                </div>
                {liveRun?.updated_at_ms && (
                  <div className="flex justify-between gap-2">
                    <span>最後心跳更新</span>
                    <span className="font-mono text-foreground">{formatDateTime(liveRun.updated_at_ms)}</span>
                  </div>
                )}
              </div>
            </div>
          ) : catalogLoading ? (
            <div className="py-12 text-center text-sm text-muted-foreground">正在讀取可部署策略與風控設定…</div>
          ) : catalogError ? (
            <div className="rounded-md border border-down/35 bg-down/10 p-4 text-sm text-down">{catalogError}</div>
          ) : !catalog || !selectedStrategy || !profile ? (
            <div className="py-12 text-center text-sm text-muted-foreground">目前沒有可部署至模擬盤的策略。</div>
          ) : (
            <>
              {/* Strategy selector when opened without fixed choice or switching */}
              {catalog.strategies.length > 1 && (
                <section className="space-y-2">
                  <label htmlFor="demo-strategy-select" className="block text-xs font-medium text-muted-foreground">
                    選擇策略
                  </label>
                  <V2Select
                    id="demo-strategy-select"
                    aria-label="選擇策略"
                    size="lg"
                    value={selectedStrategy.strategy_id}
                    onChange={(nextId) => {
                      const next = catalog.strategies.find((s) => s.strategy_id === nextId);
                      if (next) applyStrategy(next);
                    }}
                    className="w-full text-base sm:text-sm"
                    options={catalog.strategies.map((s) => ({
                      value: s.strategy_id,
                      label: `${s.name}（${s.strategy_id}）`,
                      badge: s.active_approvals.length > 0 ? "已核准" : undefined,
                    }))}
                  />
                </section>
              )}

              {/* Section 1: Plain-language explanation (What / Capital / Exit & Risk) */}
              <section className="rounded-md border border-white/[0.08] bg-white/[0.02] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-foreground">{selectedStrategy.name}</h3>
                  <span className="font-mono text-t1 text-muted-foreground">
                    {selectedStrategy.strategy_id}@{selectedStrategy.version}
                  </span>
                </div>
                <dl className="space-y-2.5 text-xs leading-relaxed">
                  <div>
                    <dt className="font-medium text-muted-foreground">策略會做什麼</dt>
                    <dd className="mt-0.5 text-foreground/90">{selectedStrategy.what_it_does}</dd>
                  </div>
                  <div>
                    <dt className="font-medium text-muted-foreground">何時出場與風險保護</dt>
                    <dd className="mt-0.5 text-foreground/90">{selectedStrategy.exit_rule}</dd>
                  </div>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-white/[0.06] pt-2.5 text-t2 text-muted-foreground">
                    <span>單幣曝險上限 <strong className="font-mono text-foreground">{plainDecimalText(catalog.risk_defaults.single_coin_leverage)}x</strong></span>
                    <span>日損 Soft <strong className="font-mono text-foreground">{plainDecimalText(catalog.risk_defaults.soft_loss_pct)}%</strong> 停增倉</span>
                    <span>Hard <strong className="font-mono text-foreground">{plainDecimalText(catalog.risk_defaults.hard_loss_pct)}%</strong> 清倉並鎖 Kill</span>
                  </div>
                </dl>
              </section>

              {/* Section 2: Capital, preset & protection configuration */}
              <section className="space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-foreground">模擬資金與執行設定</h3>
                  {preflight?.account.connected && preflight.account.equity_usdt && (
                    <span className="font-mono text-xs text-primary tabular-nums">
                      OKX 模擬盤權益 ${formatDecimal(preflight.account.equity_usdt, { digits: 2 })} USDT
                    </span>
                  )}
                </div>

                {selectedStrategy.presets.length > 1 && (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {selectedStrategy.presets.map((preset) => {
                      const active = selectedPresetId === preset.id;
                      return (
                        <button
                          key={preset.id}
                          type="button"
                          onClick={() => selectPreset(preset.id, preset.profile)}
                          className={cn(
                            "min-h-[44px] rounded-xl border px-3 py-2 text-left text-xs transition-colors cursor-pointer",
                            active
                              ? "border-primary/70 bg-primary/12 text-foreground"
                              : "border-white/[0.08] bg-white/[0.02] text-muted-foreground hover:border-white/[0.16] hover:text-foreground",
                          )}
                        >
                          <div className="font-medium text-foreground">{preset.label}</div>
                          <div className="mt-0.5 font-mono text-t1 text-muted-foreground">
                            {preset.profile.quantity} 份合約 · {formatTimeframeZh(preset.profile.timeframe_ms)}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1 text-xs">
                    <span className="block text-muted-foreground">執行週期</span>
                    <V2Select
                      aria-label="執行週期"
                      size="lg"
                      value={profile.timeframe_ms}
                      onChange={(tf) => updateTimeframe(tf)}
                      className="w-full text-base sm:text-sm"
                      options={catalog.allowed_timeframes_ms.map((tf) => ({
                        value: tf,
                        label: formatTimeframeZh(tf),
                      }))}
                    />
                  </div>

                  <label className="space-y-1 text-xs">
                    <span className="block text-muted-foreground">最大合約數量（BTC-USDT-SWAP）</span>
                    <input
                      type="number"
                      min={1}
                      max={1000000}
                      step={1}
                      value={profile.quantity}
                      onChange={(e) => updateQuantity(e.target.value)}
                      className="min-h-[44px] w-full rounded-xl border border-white/[0.1] bg-[#141418] px-3 font-mono text-base text-foreground focus:border-primary focus:outline-none sm:text-sm"
                    />
                  </label>
                </div>

                {/* Live notional estimate from OKX mark price */}
                {preflight?.account.connected && preflight.account.estimated_max_notional_usdt && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.07] bg-white/[0.015] px-3.5 py-2.5 text-xs">
                    <span className="text-muted-foreground">
                      依目前標記價 ${formatDecimal(preflight.account.mark_price, { digits: 1 })} 估算，{profile.quantity} 份合約的持倉價值上限
                    </span>
                    <span className="font-mono font-semibold text-foreground tabular-nums">
                      ≈ ${formatDecimal(preflight.account.estimated_max_notional_usdt, { digits: 0 })} USDT
                      {preflight.account.estimated_leverage_ratio ? `（${preflight.account.estimated_leverage_ratio}x 權益）` : ""}
                    </span>
                  </div>
                )}

                {/* Disaster stop selector */}
                <div className="space-y-1.5">
                  <span className="block text-xs text-muted-foreground">OKX 交易所端保底停損（斷線／關機時仍有效）</span>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    {DISASTER_STOP_OPTIONS.map((opt) => (
                      <button
                        key={opt.pct}
                        type="button"
                        onClick={() => updateDisasterStop(opt.pct)}
                        className={cn(
                          "min-h-[44px] rounded-xl border px-2.5 py-2 text-xs font-medium transition-colors cursor-pointer sm:min-h-[38px]",
                          disasterStopPct === opt.pct
                            ? opt.pct === "0"
                              ? "border-warn/70 bg-warn/15 text-warn"
                              : "border-primary/70 bg-primary/12 text-primary"
                            : "border-white/[0.08] bg-white/[0.02] text-muted-foreground hover:text-foreground",
                        )}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Next decision preview */}
                {nextDecisionPlan && (
                  <div className="flex items-center gap-2 text-xs text-muted-foreground">
                    <Clock className="size-3.5 shrink-0 text-primary" />
                    <span>
                      啟動並完成預熱後，下一次策略判斷預計在{" "}
                      <strong className="text-foreground">{nextDecisionPlan.label}</strong>（{nextDecisionPlan.countdown}）
                    </span>
                  </div>
                )}

                {/* Collapsible strategy parameter fine-tuning */}
                <div className="border-t border-white/[0.06] pt-2">
                  <button
                    type="button"
                    onClick={() => setShowAdvancedParams((v) => !v)}
                    className="inline-flex items-center gap-1.5 py-1 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                  >
                    <ChevronDown className={cn("size-3.5 transition-transform", showAdvancedParams && "rotate-180")} />
                    <span>進階：調整策略參數與預熱根數（目前預熱 {profile.warmup_bars} 根）</span>
                  </button>
                  <div className="v2-accordion" data-open={showAdvancedParams ? "true" : "false"}>
                    <div className="v2-accordion-inner">
                      <div className="mt-2.5 grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                        {selectedStrategy.parameters.map((spec) => (
                          <label key={spec.name} className="space-y-1 text-t2">
                            <V2Tooltip label={`${spec.name} (${spec.min} ~ ${spec.max})`} side="top">
                              <span className="block truncate text-muted-foreground">
                                {paramLabel(spec.name)}
                              </span>
                            </V2Tooltip>
                            <input
                              type="number"
                              min={spec.min}
                              max={spec.max}
                              value={profile.parameters[spec.name] ?? spec.min}
                              onChange={(e) => updateParam(spec.name, e.target.value)}
                              className="min-h-[44px] w-full rounded-xl border border-white/[0.1] bg-[#141418] px-2.5 font-mono text-base text-foreground sm:min-h-[38px] sm:text-sm"
                            />
                          </label>
                        ))}
                      </div>
                    </div>
                  </div>
                </div>
              </section>

              {/* Section 3: Automated read-only preflight checklist */}
              <section className="space-y-2.5" data-testid="demo-preflight-section">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-foreground">系統自動核對（版本、風控與 OKX 模擬盤）</h3>
                  <button
                    type="button"
                    onClick={() => triggerPreflight(profile, disasterStopPct)}
                    disabled={preflightLoading}
                    className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-white/[0.09] px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-white/[0.05] hover:text-foreground disabled:opacity-40 cursor-pointer"
                  >
                    <RefreshCw className={cn("size-3.5", preflightLoading && "animate-spin")} />
                    <span>重新檢查</span>
                  </button>
                </div>

                {preflightLoading ? (
                  <div className="rounded-md border border-white/[0.07] bg-white/[0.02] px-4 py-5 text-xs text-muted-foreground">
                    正在核對策略程式碼雜湊、重啟一致性與 OKX 模擬盤部位／掛單／條件單…
                  </div>
                ) : preflightError ? (
                  <div className="rounded-md border border-down/35 bg-down/10 px-4 py-3 text-xs text-down space-y-1">
                    <div className="font-semibold">{preflightError.headline}</div>
                    {preflightError.detailText && <p className="whitespace-pre-wrap text-down/90">{preflightError.detailText}</p>}
                  </div>
                ) : preflight ? (
                  <div className="divide-y divide-white/[0.06] rounded-md border border-white/[0.08] bg-white/[0.015]">
                    {preflight.checks.map((check) => {
                      const isHoldingUntested = check.code === "holding_branch_untested";
                      return (
                        <div
                          key={check.id}
                          data-testid={isHoldingUntested ? "preflight-holding-branch-untested" : undefined}
                          className={cn(
                            "px-4 py-3 text-xs",
                            isHoldingUntested && "bg-[var(--bad-soft)]",
                          )}
                        >
                          <div className="flex items-start gap-2.5">
                            {check.status === "pass" ? (
                              <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-up" />
                            ) : isHoldingUntested ? (
                              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[var(--bad)]" />
                            ) : check.status === "warn" ? (
                              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warn" />
                            ) : (
                              <XCircle className="mt-0.5 size-4 shrink-0 text-down" />
                            )}
                            <div className="min-w-0 flex-1 space-y-1">
                              <div className="flex items-center justify-between gap-2">
                                <span className={cn("font-medium", isHoldingUntested ? "text-[var(--bad)]" : "text-foreground")}>
                                  {check.label}
                                </span>
                                <span
                                  className={cn(
                                    "shrink-0 font-medium",
                                    check.status === "pass"
                                      ? "text-up"
                                      : isHoldingUntested
                                        ? "text-[var(--bad)]"
                                        : check.status === "warn"
                                          ? "text-warn"
                                          : "text-down",
                                  )}
                                >
                                  {check.status === "pass"
                                    ? "通過"
                                    : isHoldingUntested
                                      ? "持倉分支未實測"
                                      : check.status === "warn"
                                        ? "提醒"
                                        : "阻擋"}
                                </span>
                              </div>
                              <p className={cn(isHoldingUntested ? "text-[var(--bad)]" : "text-muted-foreground")}>
                                {check.detail}
                              </p>
                              {check.hint && (
                                <p className={cn(isHoldingUntested ? "text-[var(--bad)]/90" : "text-foreground/85")}>
                                  {check.hint}
                                </p>
                              )}

                              {/* In-place safe stop control when another Bot is occupying the account */}
                              {check.code === "another_bot_running" && preflight.blocking_run_id && (
                                <div className="pt-2">
                                  {confirmingStopId === preflight.blocking_run_id ? (
                                    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-warn/35 bg-warn/10 px-3 py-2">
                                      <span className="text-warn">
                                        發送正常停止請求給 run {shortId(preflight.blocking_run_id)}（保留部位、不強制平倉）？
                                      </span>
                                      <div className="flex gap-2">
                                        <button
                                          type="button"
                                          disabled={stoppingRun}
                                          onClick={() => void handleStopBlockingRun(preflight.blocking_run_id!)}
                                          className="min-h-[36px] rounded-lg border border-warn/60 bg-warn/20 px-3 text-xs font-semibold text-warn hover:bg-warn/30 cursor-pointer disabled:opacity-40"
                                        >
                                          {stoppingRun ? "停止中…" : "確認停止現有 Bot"}
                                        </button>
                                        <button
                                          type="button"
                                          disabled={stoppingRun}
                                          onClick={() => setConfirmingStopId(null)}
                                          className="min-h-[36px] rounded-lg border border-white/[0.1] px-2.5 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                                        >
                                          取消
                                        </button>
                                      </div>
                                    </div>
                                  ) : (
                                    <button
                                      type="button"
                                      onClick={() => setConfirmingStopId(preflight.blocking_run_id)}
                                      className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3 py-1.5 text-xs font-medium text-foreground hover:bg-white/[0.08] cursor-pointer"
                                    >
                                      <Square className="size-3" />
                                      <span>先正常停止目前 Bot（不平倉）</span>
                                    </button>
                                  )}
                                  {stopError && <p className="mt-1 text-down">{stopError}</p>}
                                </div>
                              )}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : null}
              </section>

              {/* Collapsible technical details & CLI reference for advanced users */}
              {preflight && (
                <section className="border-t border-white/[0.06] pt-2">
                  <button
                    type="button"
                    onClick={() => setShowCliDetails((v) => !v)}
                    className="inline-flex items-center gap-1.5 py-1 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                  >
                    <Terminal className="size-3.5" />
                    <span>進階資訊與 CLI 指令（供進階用戶核對雜湊）</span>
                    <ChevronDown className={cn("size-3.5 transition-transform", showCliDetails && "rotate-180")} />
                  </button>
                  {showCliDetails && (
                    <div className="mt-2.5 space-y-2 rounded-xl border border-white/[0.07] bg-black/50 p-3 font-mono text-t1 text-muted-foreground">
                      <div className="break-all">source_sha256: {preflight.plan.source_sha256}</div>
                      <div className="break-all">manifest_sha256: {preflight.plan.manifest_sha256}</div>
                      <div className="pt-1 font-sans text-foreground/80">
                        開機自動接續排程目前固定綁定 {catalog.autostart_profile_name}；若啟動其他設定，電腦重開機後不會由排程自動重拉。
                      </div>
                      <div className="pt-1">
                        <div className="font-sans text-muted-foreground">等效 CLI 核准：</div>
                        <pre className="mt-1 overflow-x-auto rounded bg-white/[0.04] p-2 text-foreground">{preflight.plan.cli_approve_cmd}</pre>
                      </div>
                      <div>
                        <div className="font-sans text-muted-foreground">等效 CLI 啟動：</div>
                        <pre className="mt-1 overflow-x-auto rounded bg-white/[0.04] p-2 text-foreground">{preflight.plan.cli_start_cmd}</pre>
                      </div>
                    </div>
                  )}
                </section>
              )}

              {submitError && (
                <div className="rounded-md border border-down/40 bg-down/10 p-3.5 text-xs text-down space-y-1.5" role="alert">
                  <div className="font-semibold">{submitError.headline}</div>
                  {submitError.detailText && (
                    <pre className="max-h-36 overflow-auto whitespace-pre-wrap rounded-lg bg-black/40 p-2 font-mono text-t1 text-down/90">
                      {submitError.detailText}
                    </pre>
                  )}
                </div>
              )}
            </>
          )}
        </div>

        {/* Sticky Footer */}
        <footer className="shrink-0 border-t border-white/[0.08] bg-[#0a0a0d] px-5 py-4">
          {started ? (
            <div className="flex flex-wrap items-center justify-end gap-2.5">
              <button
                type="button"
                onClick={onClose}
                className="min-h-[44px] rounded-xl border border-white/[0.1] px-4 text-sm text-muted-foreground hover:bg-white/[0.05] hover:text-foreground cursor-pointer"
              >
                留在目前頁面
              </button>
              <Link
                to="/demo-bot"
                onClick={onClose}
                className="inline-flex min-h-[44px] items-center rounded-xl bg-primary px-4 text-sm font-semibold text-black transition-opacity hover:opacity-90"
              >
                前往模擬盤 Bot 完整觀測頁
              </Link>
            </div>
          ) : showcaseBlocked ? (
            <div className="flex justify-end">
              <button
                type="button"
                onClick={onClose}
                className="min-h-[44px] rounded-xl border border-white/[0.1] px-4 text-sm text-foreground hover:bg-white/[0.05] cursor-pointer"
              >
                關閉
              </button>
            </div>
          ) : (
            <div className="space-y-3">
              {preflight?.ready ? (
                <div className="space-y-2">
                  {holdingBranchUntested && (
                    <div
                      role="alert"
                      data-testid="holding-branch-untested-banner"
                      className="flex items-start gap-2 rounded-md border border-[var(--bad)]/45 bg-[var(--bad-soft)] px-3 py-2 text-xs text-[var(--bad)]"
                    >
                      <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                      <span>
                        <strong>紅字警示（holding_branch_untested）：</strong>
                        合成資料經多尺度價格／波動重試後仍 0 筆成交，持倉分支未經重啟一致性實測，請確認策略邏輯後再輸入確認字啟動。
                      </span>
                    </div>
                  )}
                  <div className="flex items-center gap-2 text-xs text-muted-foreground">
                    <ShieldCheck className="size-4 shrink-0 text-up" />
                    <span>
                      僅連 OKX 模擬盤，不動用真實資金。請親自輸入「<strong className="text-foreground">{expectedWord}</strong>」確認（AI 代理要先得到你同意才能代填）：
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground">{BUILDER_CODE_NOTICE}</p>
                  <div className="space-y-0.5 rounded-lg border border-white/[0.08] bg-white/[0.025] px-2.5 py-2 text-xs leading-relaxed text-muted-foreground">
                    {RISK_DISCLOSURE_LINES.map((line) => (
                      <p key={line}>{line}</p>
                    ))}
                    <a
                      href={RISK_DISCLOSURE_URL}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-block underline underline-offset-2 text-foreground/85 hover:text-foreground"
                    >
                      完整風險說明（docs/risk-disclosure.md）
                    </a>
                  </div>
                  <input
                    type="text"
                    value={confirmWordInput}
                    onChange={(e) => setConfirmWordInput(e.target.value)}
                    placeholder={`輸入「${expectedWord}」`}
                    aria-label="親自輸入確認字"
                    disabled={submitting}
                    className="min-h-[44px] w-full rounded-xl border border-white/[0.14] bg-[#141418] px-3.5 text-base text-foreground placeholder:text-muted-foreground/60 focus:border-primary focus:outline-none sm:text-sm"
                  />
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">
                  {preflightLoading
                    ? "正在完成系統自動核對，通過後即可在此確認並啟動模擬盤…"
                    : "尚有阻擋項目尚未排除，請先依上方指引處理後按「重新檢查」。"}
                </p>
              )}

              <div className="flex flex-wrap items-center justify-end gap-2.5">
                <button
                  type="button"
                  onClick={onClose}
                  disabled={submitting}
                  className="min-h-[44px] rounded-xl border border-white/[0.1] px-4 text-sm text-muted-foreground hover:bg-white/[0.05] hover:text-foreground disabled:opacity-40 cursor-pointer"
                >
                  取消
                </button>
                <button
                  type="button"
                  onClick={() => void handleConfirmLaunch()}
                  disabled={!canLaunch}
                  className="min-h-[44px] rounded-xl bg-primary px-5 text-sm font-semibold text-black transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-35 cursor-pointer"
                >
                  {submitting
                    ? "核准並啟動中…"
                    : preflight?.plan.approval_needed === false
                      ? "沿用核准並啟動模擬盤"
                      : "核准並啟動模擬盤"}
                </button>
              </div>
            </div>
          )}
        </footer>
      </div>
    </div>
  );
}
