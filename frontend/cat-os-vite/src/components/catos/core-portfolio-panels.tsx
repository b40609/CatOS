import { type ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "@tanstack/react-router";
import {
  Area,
  AreaChart,
  ResponsiveContainer,
  Tooltip,
  YAxis,
} from "recharts";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  FolderCheck,
  Layers,
  OctagonX,
  Pause,
  Play,
  Radio,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sliders,
  Sparkles,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { Panel } from "@/components/catos/shell";
import { V2Select } from "@/v2/components/V2Select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  corePortfolioApi,
  type ConfigPreviewResponse,
  type CorePortfolioOverview,
  type FolderStrategyItem,
  type PortfolioBacktestResponse,
  type PortfolioDemoLedger,
  type PortfolioDemoRebalanceResult,
  type PortfolioDemoStatusResponse,
  type PortfolioExtensionsResponse,
  type PortfolioOptimizeResponse,
  type PortfolioStrategiesResponse,
  type PortfolioTradingResponse,
  type StrategyVerifyResponse,
} from "@/adapters/core-portfolio-adapter";
import { formatDateTime, formatDecimal, toneOf } from "@/lib/format";
import { FETCH_MULTI_RESEARCH_CMD } from "@/lib/builder-code";
import { describeFlattenResult, portfolioPresetName } from "@/lib/portfolio-text";
import { cn } from "@/lib/utils";

export const CORE_STRATEGY_OPTIONS = [
  { id: "carry_3_spot_swap", label: "三幣資金費收租 (BTC / DOGE / LINK)" },
  { id: "core_tsmom_1d", label: "BTC 日線多尺度動能 (TSMOM)" },
  { id: "donchian_ens_9", label: "九幣日線唐奇安集成 (Donchian)" },
  { id: "xsmom_14d_stagger7", label: "十幣 14D 七相位跨截面動能" },
] as const;

const CAPITAL_PRESETS = ["100", "1000", "5000", "10000"] as const;

function safeText(v: string | number | null | undefined, fallback = "—"): string {
  if (v === null || v === undefined || v === "") return fallback;
  const s = String(v);
  if (s === "--" || s === "NaN" || s === "undefined") return fallback;
  return s;
}

function HairlineRow({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: string;
}) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-white/[0.05] py-1.5 text-xs last:border-0">
      <span className="text-muted-foreground shrink-0">{label}</span>
      <span className={cn("font-mono tabular-nums truncate font-medium", tone ?? "text-foreground")}>
        {value}
      </span>
    </div>
  );
}

/**
 * 1) 系統總覽 (#/) 開箱預設四大策略全倉疊加總覽帶
 * 採與 AccountEquityBand 一致的雙欄 1px 髮絲帳本，零嵌套小方盒。
 */
export function CorePortfolioOverviewBand() {
  const [ov, setOv] = useState<CorePortfolioOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await corePortfolioApi.overview(signal);
      if (signal?.aborted) return;
      setOv(data);
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(err instanceof Error ? err.message : "無法讀取預設策略組合狀態");
    }
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    void load(ctrl.signal);
    return () => ctrl.abort();
  }, [load]);

  const handleStep = async (days: number) => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.paperStep(days);
      setOv(res.overview);
      toast.success(`預設組合已推進 ${days} 日並完成實倉對帳`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "推進調倉失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleQuickReset = async (cap: string) => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.paperReset(cap);
      setOv(res.overview);
      toast.success(`已重置為 ${cap} USDT 免金鑰 Paper 帳戶`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "重置失敗");
    } finally {
      setBusy(false);
    }
  };

  if (error && !ov) {
    return (
      <section className="rounded-md border border-warn/35 bg-surface px-4 py-3 text-xs text-warn">
        預設策略組合讀取異常：{safeText(error)}
      </section>
    );
  }

  if (!ov) return null;

  if (ov.needs_market_data) {
    return (
      <section
        data-testid="paper-needs-market-data"
        className="rounded-md border border-warn/35 bg-surface overflow-hidden"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-warn/15 px-2.5 py-0.5 text-t2 font-medium text-warn">
              <AlertTriangle className="size-3.5 shrink-0" />
              <span>請先下載本機 OKX 歷史行情</span>
            </span>
            <span className="text-t2 text-muted-foreground">
              Paper 尚未建立帳本，不顯示合成損益
            </span>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={() => void load()}
            className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3 text-xs font-medium text-foreground hover:bg-white/[0.08] cursor-pointer"
          >
            <RefreshCw className="size-3" />
            <span>重新整理行情</span>
          </button>
        </div>

        <div className="p-4 space-y-2.5 text-xs leading-relaxed text-foreground">
          <p className="text-muted-foreground">
            首次啟動尚未找到完整的本機 OKX 歷史行情（10 檔永續與 3 檔現貨至少 380 個連續交易日與完整資金費）。
            下載完成前，Paper 不會建立帳本或顯示合成績效，OKX 模擬盤組合也會暫停啟用。
          </p>
          <ol className="list-decimal pl-5 space-y-1 text-muted-foreground">
            <li>在專案資料夾的終端機執行公開資料抓取指令（免金鑰、不碰帳戶，中斷可重跑續抓）：</li>
            <li>下載完成後點擊上方「重新整理行情」或重新整理瀏覽器，系統將自動建立 Paper 帳本並開放啟用。</li>
          </ol>
          <code className="block rounded-lg bg-black/35 px-3 py-2 font-mono text-t1 text-foreground break-all select-all">
            {FETCH_MULTI_RESEARCH_CMD}
          </code>
        </div>
      </section>
    );
  }

  const acc = ov.account;
  const reconciled = ov.reconcile.reconciled;
  const presetName = portfolioPresetName(acc.preset_id);

  return (
    <section className="rounded-md border border-white/[0.07] bg-surface overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-primary/14 px-2.5 py-0.5 text-t2 font-medium text-primary">
            <Layers className="size-3.5 shrink-0" />
            <span>開箱預設四大策略組合</span>
          </span>
          <span className="text-t2 text-muted-foreground font-mono">
            {presetName} · {acc.td_mode === "cross" ? "USDT 全倉疊加" : "逐倉"} · {safeText(ov.as_of_utc)}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-t1 font-medium",
              reconciled ? "bg-up/12 text-up" : "bg-down/14 text-down",
            )}
          >
            <span className={cn("size-1.5 rounded-full", reconciled ? "bg-up" : "bg-down")} />
            <span>{reconciled ? "虛擬拆帳與實倉對帳一致" : "對帳差異待查"}</span>
          </span>
          <Link
            to="/strategies"
            className="inline-flex h-7 items-center gap-1 rounded-full bg-white/[0.05] px-2.5 text-t2 text-foreground/85 hover:bg-white/[0.1] hover:text-foreground transition-colors"
          >
            <span>配置權重</span>
            <ArrowUpRight className="size-3 opacity-70" />
          </Link>
          <Link
            to="/demo-bot"
            className="inline-flex h-7 items-center gap-1 rounded-full bg-primary/15 px-2.5 text-t2 font-medium text-primary hover:bg-primary/25 transition-colors"
          >
            <Radio className="size-3" />
            <span>OKX 模擬盤執行</span>
          </Link>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-white/[0.06]">
        {/* 左欄：組合淨值、全倉活水池結構與 Paper 免金鑰推進 */}
        <div className="lg:col-span-5 p-4 flex flex-col justify-between gap-3 min-w-0">
          <div>
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-t2 text-muted-foreground">免金鑰 Paper 組合淨值</span>
              <span className={cn("font-mono text-xs font-semibold tabular-nums", toneOf(acc.total_pnl_usdt))}>
                {formatDecimal(acc.total_pnl_usdt, { digits: 2, sign: true, prefix: "$" })}（
                {formatDecimal(acc.total_pnl_pct, { digits: 2, sign: true, suffix: "%" })}）
              </span>
            </div>
            <div className="mt-1 font-sans text-2xl font-bold tracking-tight text-foreground tabular-nums">
              {formatDecimal(acc.total_equity_usdt, { digits: 2, prefix: "$" })}
              <span className="ml-1.5 text-xs font-normal text-muted-foreground">USDT</span>
            </div>
          </div>

          <div className="divide-y divide-white/[0.05] border-y border-white/[0.06] py-1">
            <HairlineRow
              label="套利現貨疊加（BTC / DOGE / LINK）"
              value={`${safeText(ov.pools.carry_spot_pct)}% · ${formatDecimal(ov.pools.carry_spot_value_usdt, { digits: 2, prefix: "$" })}`}
            />
            <HairlineRow
              label="統一全倉 USDT 活水保證金池"
              value={`${safeText(ov.pools.usdt_pool_pct)}% · 方向倍率 ${safeText(acc.directional_multiplier)}x`}
            />
            <HairlineRow
              label="單幣方向上限 / 極端日損防線"
              value={`${safeText(acc.single_coin_dir_cap_pct)}% / -${safeText(acc.disaster_daily_loss_pct)}% 停新增`}
            />
          </div>

          {ov.legacy_synthetic_book && (
            <div className="rounded-lg border border-primary/30 bg-primary/10 px-2.5 py-2 text-t2 text-foreground break-words">
              {safeText(
                ov.legacy_synthetic_notice,
                "此 Paper 帳本建立於舊版內建合成樣本，目前維持原檔不自動換檔或刪除；若要改用真實行情可於下載完成後手動重置。",
              )}
            </div>
          )}

          {ov.market_incomplete && (
            <div className="rounded-lg border border-warn/30 bg-warn/10 px-2.5 py-2 text-t2 text-warn break-words">
              {safeText(
                ov.market_incomplete_notice,
                "本機歷史行情不完整，已保留既有帳本與風控設定並暫停推進與開新倉；補齊行情後重新整理即可繼續。",
              )}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={busy || !ov.can_step_forward}
              onClick={() => void handleStep(1)}
              className="inline-flex h-8 items-center gap-1 rounded-xl bg-primary px-3 text-xs font-semibold text-black hover:opacity-90 disabled:opacity-40 cursor-pointer"
            >
              <Play className="size-3" />
              <span>推進 1 日</span>
            </button>
            <button
              type="button"
              disabled={busy || !ov.can_step_forward}
              onClick={() => void handleStep(7)}
              className="inline-flex h-8 items-center gap-1 rounded-xl border border-white/[0.12] bg-white/[0.04] px-2.5 text-xs font-medium text-foreground hover:bg-white/[0.08] disabled:opacity-40 cursor-pointer"
            >
              <span>+7 日</span>
            </button>
            <div className="flex items-center gap-1 ml-auto">
              <span className="text-t1 text-muted-foreground mr-0.5">本金</span>
              {CAPITAL_PRESETS.map((cap) => (
                <button
                  key={cap}
                  type="button"
                  disabled={busy || Boolean(ov.market_incomplete)}
                  onClick={() => void handleQuickReset(cap)}
                  className={cn(
                    "h-7 rounded-lg px-2 font-mono text-t1 transition-colors cursor-pointer",
                    Number(acc.initial_capital_usdt) === Number(cap)
                      ? "bg-white/[0.14] text-foreground font-semibold"
                      : "bg-white/[0.04] text-muted-foreground hover:text-foreground",
                  )}
                >
                  {cap}U
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* 右欄：內建四大預設策略即時拆帳列 */}
        <div className="lg:col-span-7 p-4 min-w-0">
          <div className="flex items-center justify-between gap-2 pb-2 border-b border-white/[0.06]">
            <span className="text-xs font-medium text-foreground">內建四大預設策略（歷史回測不代表未來績效）</span>
            <span className="font-mono text-t1 text-muted-foreground">已推進 {ov.step_count} 步</span>
          </div>
          <div className="divide-y divide-white/[0.05]">
            {ov.strategies.map((st) => (
              <div
                key={st.strategy_id}
                className="flex flex-wrap sm:flex-nowrap items-center justify-between gap-2 py-2.5 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span
                      className={cn(
                        "size-1.5 rounded-full shrink-0",
                        st.enabled ? "bg-up" : "bg-muted-foreground",
                      )}
                    />
                    <span className="font-medium text-foreground truncate">{st.label}</span>
                  </div>
                  <div className="mt-0.5 pl-3.5 text-t1 text-muted-foreground font-mono truncate">
                    {st.pool} · 持倉 {st.open_legs} 腿 · 持倉價值{" "}
                    {formatDecimal(st.gross_notional_usdt, { digits: 2, prefix: "$" })}
                  </div>
                </div>
                <div className="pl-3.5 sm:pl-0 text-right font-mono tabular-nums shrink-0">
                  <div className={cn("font-semibold", toneOf(st.net_pnl_usdt))}>
                    {formatDecimal(st.net_pnl_usdt, { digits: 2, sign: true, prefix: "$" })}
                  </div>
                  <div className="text-t1 text-muted-foreground">
                    收租 {formatDecimal(st.funding_pnl_usdt, { digits: 2, sign: true, prefix: "$" })} · 費{" "}
                    {formatDecimal(st.fees_paid_usdt, { digits: 2, prefix: "$" })}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}

/**
 * 2) 策略中心 (#/strategies) 開箱四大預設策略、三檔全倉預設、即時壓測與資料夾策略核准
 */
export function CorePortfolioStrategySection({ showConfig = true }: { showConfig?: boolean } = {}) {
  const [data, setData] = useState<PortfolioStrategiesResponse | null>(null);
  const [ext, setExt] = useState<PortfolioExtensionsResponse | null>(null);
  const [preview, setPreview] = useState<ConfigPreviewResponse | null>(null);
  const [busy, setBusy] = useState(false);

  const [tdMode, setTdMode] = useState<"cross" | "isolated">("cross");
  const [carryPct, setCarryPct] = useState("10");
  const [dirMult, setDirMult] = useState("1.00");
  const [coinCapPct, setCoinCapPct] = useState("20");
  const [contractLev, setContractLev] = useState("3");
  const [enabledMap, setEnabledMap] = useState<Record<string, boolean>>({});

  const [verifyMap, setVerifyMap] = useState<Record<string, StrategyVerifyResponse>>({});
  const [approveModal, setApproveModal] = useState<FolderStrategyItem | null>(null);
  const [approveConfirm, setApproveConfirm] = useState("");
  const [approveNote, setApproveNote] = useState("");
  const [revokeModal, setRevokeModal] = useState<FolderStrategyItem | null>(null);
  const [revokeConfirm, setRevokeConfirm] = useState("");

  const syncForm = useCallback((res: PortfolioStrategiesResponse) => {
    const c = res.config;
    setTdMode(c.td_mode === "isolated" ? "isolated" : "cross");
    setCarryPct(c.carry_spot_pct);
    setDirMult(c.directional_multiplier);
    setCoinCapPct(c.single_coin_dir_cap_pct);
    setContractLev(c.contract_leverage);
    setEnabledMap(c.strategy_enabled);
    setPreview(res.preview);
  }, []);

  const loadAll = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const [st, ex] = await Promise.all([
          corePortfolioApi.strategies(signal),
          corePortfolioApi.extensions(signal),
        ]);
        if (signal?.aborted) return;
        setData(st);
        setExt(ex);
        syncForm(st);
      } catch {
        // 靜默保留既有研究目錄顯示
      }
    },
    [syncForm],
  );

  useEffect(() => {
    const ctrl = new AbortController();
    void loadAll(ctrl.signal);
    return () => ctrl.abort();
  }, [loadAll]);

  const currentPatch = useMemo(
    () => ({
      td_mode: tdMode,
      carry_spot_pct: carryPct,
      directional_multiplier: dirMult,
      single_coin_dir_cap_pct: coinCapPct,
      contract_leverage: contractLev,
      strategy_enabled: enabledMap,
    }),
    [tdMode, carryPct, dirMult, coinCapPct, contractLev, enabledMap],
  );

  useEffect(() => {
    if (!data) return;
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => {
      void corePortfolioApi
        .previewConfig(currentPatch, ctrl.signal)
        .then((p) => {
          if (!ctrl.signal.aborted) setPreview(p);
        })
        .catch(() => undefined);
    }, 220);
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [currentPatch, data]);

  const handleApplyPreset = async (presetId: string) => {
    setBusy(true);
    try {
      await corePortfolioApi.applyConfig({ preset_id: presetId });
      const fresh = await corePortfolioApi.strategies();
      setData(fresh);
      syncForm(fresh);
      toast.success(`已切換至預設檔位：${presetId}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "套用預設失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleSaveConfig = async () => {
    setBusy(true);
    try {
      await corePortfolioApi.applyConfig(currentPatch);
      const fresh = await corePortfolioApi.strategies();
      setData(fresh);
      syncForm(fresh);
      toast.success("已儲存開箱四大策略全倉疊加配置");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "配置未通過壓測");
    } finally {
      setBusy(false);
    }
  };

  const handleVerifyFolder = async (folder: string) => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.verifyFolderStrategy(folder);
      setVerifyMap((prev) => ({ ...prev, [folder]: res }));
      if (res.static_ok && res.restart_consistent) {
        toast.success(`${folder} 通過 AST 靜態檢核與雙跑冷重啟一致性驗證`);
      } else {
        toast.error(`${folder} 驗證未通過：${res.issues.join("；") || "請檢查策略狀態"}`);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "驗證執行失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmApprove = async () => {
    if (!approveModal) return;
    setBusy(true);
    try {
      const res = await corePortfolioApi.approveFolderStrategy(
        approveModal.folder,
        approveConfirm,
        approveNote,
      );
      setExt((prev) => (prev ? { ...prev, folder_strategies: res.folder_strategies } : prev));
      setApproveModal(null);
      setApproveConfirm("");
      setApproveNote("");
      toast.success("已完成策略本人簽章核准");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "核准失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmRevoke = async () => {
    if (!revokeModal) return;
    setBusy(true);
    try {
      const res = await corePortfolioApi.revokeFolderStrategy(
        revokeModal.approval_id,
        revokeConfirm,
      );
      setExt((prev) => (prev ? { ...prev, folder_strategies: res.folder_strategies } : prev));
      setRevokeModal(null);
      setRevokeConfirm("");
      toast.success("已撤銷該筆資料夾策略核准");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "撤銷失敗");
    } finally {
      setBusy(false);
    }
  };

  if (!data) return null;

  const activePreset = data.config.preset_id;
  const pv = preview ?? data.preview;

  return (
    <div className="mb-4 space-y-3">
      {showConfig && (
      <Panel
        title="內建四大策略與全倉疊加配置"
        meta={
          <span className="font-mono text-t1 text-primary">
            內建四大預設策略 · 免金鑰 Paper 與 OKX 模擬盤共用（歷史回測僅供參考）
          </span>
        }
      >
        {/* 三檔一鍵預設列 */}
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-border/60">
          <div className="flex flex-wrap items-center gap-1.5">
            {data.presets.map((p) => {
              const isCurrent = activePreset === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  disabled={busy}
                  onClick={() => void handleApplyPreset(p.id)}
                  className={cn(
                    "rounded-xl border px-3 py-1.5 text-left transition-colors cursor-pointer",
                    isCurrent
                      ? "border-primary/70 bg-primary/12 text-foreground"
                      : "border-border/70 bg-surface-raised/50 text-muted-foreground hover:text-foreground hover:border-primary/40",
                  )}
                >
                  <div className="text-xs font-semibold">{p.label}</div>
                  <div className="font-mono text-t1 text-muted-foreground">{safeText(p.summary)}</div>
                </button>
              );
            })}
          </div>
          <Link
            to="/demo-bot"
            className="inline-flex h-8 items-center gap-1.5 rounded-xl bg-primary px-3.5 text-xs font-semibold text-black hover:opacity-90"
          >
            <Radio className="size-3.5" />
            <span>前往 OKX 模擬盤預檢執行</span>
          </Link>
        </div>

        {/* 四大開箱策略明細列（純分隔表，零嵌套四格小卡片） */}
        <div className="overflow-x-auto py-2">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-border/60 text-t1 text-muted-foreground font-mono">
                <th className="py-2 pr-3">啟用</th>
                <th className="py-2 pr-3">預設策略名稱</th>
                <th className="py-2 pr-3">定位與執行</th>
                <th className="py-2 pr-3">4 年累計 / 年化</th>
                <th className="py-2 pr-3">最大回撤</th>
                <th className="py-2 pr-3">Sharpe 風報比</th>
                <th className="py-2">樣本外與風控重點</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {data.history_cards.map((card) => {
                const on = enabledMap[card.strategy_id] ?? true;
                return (
                  <tr key={card.strategy_id} className="hover:bg-white/[0.02]">
                    <td className="py-2.5 pr-3">
                      <input
                        type="checkbox"
                        checked={on}
                        onChange={(e) =>
                          setEnabledMap((prev) => ({ ...prev, [card.strategy_id]: e.target.checked }))
                        }
                        aria-label={`啟用 ${card.title}`}
                        className="size-4 accent-amber-400 cursor-pointer"
                      />
                    </td>
                    <td className="py-2.5 pr-3 font-semibold text-foreground whitespace-nowrap">
                      <div>{card.title}</div>
                      <div className="font-mono text-t1 text-muted-foreground">{card.strategy_id}</div>
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-t2 text-muted-foreground whitespace-nowrap">
                      <div>{card.pool}</div>
                      <div className="text-t1 text-primary">{card.exec_mode}</div>
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-up font-semibold whitespace-nowrap">
                      {safeText(card.return_4y)} / {safeText(card.cagr_4y)}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-warn whitespace-nowrap">
                      {safeText(card.mdd)}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-foreground whitespace-nowrap">
                      {safeText(card.sharpe)}
                    </td>
                    <td className="py-2.5 text-t2 text-muted-foreground min-w-[16rem]">
                      <div>{safeText(card.oos_note)}</div>
                      <div className="text-t1 opacity-80">{safeText(card.risk_note)}</div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* 分離式槓桿／倍率控制 ＋ 儲存前即時「現貨賣不掉」硬壓測 */}
        <div className="mt-2 grid grid-cols-1 lg:grid-cols-12 gap-4 border-t border-border/60 pt-3">
          <div className="lg:col-span-7 grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div className="space-y-1">
              <span className="block text-t2 text-muted-foreground">保證金模式</span>
              <V2Select
                aria-label="保證金模式"
                value={tdMode}
                onChange={(v) => setTdMode(v === "isolated" ? "isolated" : "cross")}
                mono
                className="w-full"
                options={[
                  { value: "cross", label: "全倉疊加 cross（推薦活水池）" },
                  { value: "isolated", label: "逐倉隔離 isolated" },
                ]}
              />
            </div>

            <label className="space-y-1">
              <span className="text-t2 text-muted-foreground">套利現貨占比 (%)</span>
              <input
                type="number"
                min={0}
                max={50}
                step={5}
                value={carryPct}
                onChange={(e) => setCarryPct(e.target.value)}
                className="w-full h-9 rounded-xl border border-border bg-background px-3 text-base md:text-xs font-mono text-foreground"
              />
            </label>

            <label className="space-y-1">
              <div className="flex items-center justify-between">
                <span className="text-t2 text-muted-foreground">策略方向倍率（0.00x 至 5.00x）</span>
                <span
                  className={cn(
                    "font-mono text-xs font-semibold",
                    Number(dirMult) >= 3.5 ? "text-down" : "text-primary",
                  )}
                >
                  {dirMult}x {Number(dirMult) >= 3.5 ? "（紅區）" : ""}
                </span>
              </div>
              <input
                type="range"
                min={0}
                max={5}
                step={0.25}
                value={Number(dirMult) || 0}
                onChange={(e) => setDirMult(Number(e.target.value).toFixed(2))}
                className="w-full accent-amber-400 cursor-pointer"
              />
            </label>

            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className="text-t2 text-muted-foreground">單幣淨上限 (%)</span>
                <input
                  type="number"
                  min={10}
                  max={50}
                  step={5}
                  value={coinCapPct}
                  onChange={(e) => setCoinCapPct(e.target.value)}
                  className="w-full h-9 rounded-xl border border-border bg-background px-2.5 text-base md:text-xs font-mono text-foreground"
                />
              </label>
              <label className="space-y-1">
                <span className="text-t2 text-muted-foreground">交易所槓桿 (x)</span>
                <input
                  type="number"
                  min={1}
                  max={5}
                  step={1}
                  value={contractLev}
                  onChange={(e) => setContractLev(e.target.value)}
                  className="w-full h-9 rounded-xl border border-border bg-background px-2.5 text-base md:text-xs font-mono text-foreground"
                />
              </label>
            </div>
          </div>

          <div className="lg:col-span-5 flex flex-col justify-between gap-2 border-t lg:border-t-0 lg:border-l border-border/60 pt-3 lg:pt-0 lg:pl-4">
            <div className="space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-foreground">儲存前即時「現貨賣不掉」硬壓測</span>
                <span
                  className={cn(
                    "font-mono text-t1 font-semibold",
                    pv.approved ? "text-up" : "text-down",
                  )}
                >
                  {pv.approved ? "壓測通過（>= 3.00x）" : "壓測攔截"}
                </span>
              </div>
              <HairlineRow
                label="全市場雙向 30% 壓後保證金率"
                value={`${safeText(pv.summary.post_30_mgn_ratio_x)}x`}
                tone={pv.summary.stress_30_pass ? "text-up" : "text-down"}
              />
              <HairlineRow
                label="單幣不利 40% 壓後保證金率"
                value={`${safeText(pv.summary.post_40_mgn_ratio_x)}x`}
                tone={pv.summary.stress_40_pass ? "text-up" : "text-down"}
              />
              <HairlineRow
                label="單幣 +100% 軋空模擬保證金率"
                value={`${safeText(pv.summary.post_100_squeeze_mgn_ratio_x)}x（${safeText(pv.summary.worst_squeeze_symbol)}）`}
              />
              {pv.reject_reasons.length > 0 && (
                <div className="text-t1 text-down pt-1">{pv.reject_reasons.join("；")}</div>
              )}
            </div>

            <button
              type="button"
              disabled={busy || !pv.approved}
              onClick={() => void handleSaveConfig()}
              className="inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-semibold text-black hover:opacity-90 disabled:opacity-40 cursor-pointer"
            >
              <Sliders className="size-3.5" />
              <span>套用開箱組合配置</span>
            </button>
          </div>
        </div>
      </Panel>
      )}

      {/* AI Agent strategies/ 資料夾擴充驗證與本人核准 */}
      {ext && ext.folder_strategies.length > 0 && (
        <Panel
          title="strategies/ 資料夾自訂策略冷重啟驗證與核准"
          meta={
            <span className="font-mono text-t1 text-muted-foreground">
              MCP：{ext.agent_mcp.stdio_command}
            </span>
          }
        >
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-border/60 text-t1 text-muted-foreground font-mono">
                  <th className="py-1.5 pr-3">資料夾 / 版本</th>
                  <th className="py-1.5 pr-3">說明</th>
                  <th className="py-1.5 pr-3">來源雜湊</th>
                  <th className="py-1.5 pr-3">狀態與冷重啟檢查</th>
                  <th className="py-1.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {ext.folder_strategies.map((item) => {
                  const ver = verifyMap[item.folder];
                  return (
                    <tr key={item.folder}>
                      <td className="py-2 pr-3 font-mono whitespace-nowrap">
                        <span className="text-foreground font-semibold">{item.folder}</span>{" "}
                        <span className="text-muted-foreground">@{safeText(item.version)}</span>
                      </td>
                      <td className="py-2 pr-3 text-muted-foreground">{safeText(item.description)}</td>
                      <td className="py-2 pr-3 font-mono text-t1 text-primary whitespace-nowrap">
                        {safeText(item.source_sha256)}
                      </td>
                      <td className="py-2 pr-3 text-t2">
                        <span className={item.approved ? "text-up" : "text-muted-foreground"}>
                          {safeText(item.status_note)}
                        </span>
                        {ver && (
                          <div className="font-mono text-t1 text-muted-foreground">
                            比對 {ver.bars_compared} 根 · 誤差 {ver.mismatch_count}
                          </div>
                        )}
                      </td>
                      <td className="py-2 text-right whitespace-nowrap space-x-1.5">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleVerifyFolder(item.folder)}
                          className="rounded-lg border border-border bg-white/[0.04] px-2.5 py-1 text-t2 text-foreground hover:border-primary/50 cursor-pointer"
                        >
                          驗證一致性
                        </button>
                        {item.approved ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => {
                              setRevokeConfirm("");
                              setRevokeModal(item);
                            }}
                            className="rounded-lg border border-down/40 bg-down/10 px-2.5 py-1 text-t2 text-down hover:bg-down/20 cursor-pointer"
                          >
                            撤銷核准
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={busy || !item.static_ok}
                            onClick={() => {
                              setApproveConfirm("");
                              setApproveNote("");
                              setApproveModal(item);
                            }}
                            className="rounded-lg bg-primary/15 border border-primary/40 px-2.5 py-1 text-t2 font-medium text-primary hover:bg-primary/25 disabled:opacity-40 cursor-pointer"
                          >
                            本人核准
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Panel>
      )}

      {/* 本人輸入確認字：核准資料夾策略彈窗（禁點暗幕關閉） */}
      <Dialog open={Boolean(approveModal)} onOpenChange={(o) => !o && setApproveModal(null)}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>本人核准資料夾策略：{approveModal?.folder}</DialogTitle>
            <DialogDescription>
              系統將同步執行雙跑冷重啟一致性檢核並鎖定來源 SHA256（{safeText(approveModal?.source_sha256)}
              ）。請由你本人輸入「核准策略」四字完成簽章。
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2.5 py-2">
            <input
              type="text"
              value={approveConfirm}
              onChange={(e) => setApproveConfirm(e.target.value)}
              placeholder="請輸入：核准策略"
              className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm font-mono"
            />
            <input
              type="text"
              value={approveNote}
              onChange={(e) => setApproveNote(e.target.value)}
              placeholder="備註（選填）"
              className="w-full h-9 rounded-xl border border-border bg-background px-3 text-base md:text-xs"
            />
          </div>
          <DialogFooter>
            <button
              type="button"
              onClick={() => setApproveModal(null)}
              className="h-9 rounded-xl border border-border px-3.5 text-xs text-muted-foreground cursor-pointer"
            >
              取消返回
            </button>
            <button
              type="button"
              disabled={busy || approveConfirm.trim() !== "核准策略"}
              onClick={() => void handleConfirmApprove()}
              className="h-9 rounded-xl bg-primary px-4 text-xs font-semibold text-black disabled:opacity-40 cursor-pointer"
            >
              <FolderCheck className="inline size-3.5 mr-1" />
              確認核准策略
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 本人輸入確認字：撤銷核准彈窗 */}
      <Dialog open={Boolean(revokeModal)} onOpenChange={(o) => !o && setRevokeModal(null)}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>撤銷資料夾策略核准：{revokeModal?.folder}</DialogTitle>
            <DialogDescription>
              請由你本人輸入「撤銷核准」四字寫入雜湊鏈撤銷紀錄。
            </DialogDescription>
          </DialogHeader>
          <input
            type="text"
            value={revokeConfirm}
            onChange={(e) => setRevokeConfirm(e.target.value)}
            placeholder="請輸入：撤銷核准"
            className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm font-mono"
          />
          <DialogFooter>
            <button
              type="button"
              onClick={() => setRevokeModal(null)}
              className="h-9 rounded-xl border border-border px-3.5 text-xs text-muted-foreground cursor-pointer"
            >
              保留核准
            </button>
            <button
              type="button"
              disabled={busy || revokeConfirm.trim() !== "撤銷核准"}
              onClick={() => void handleConfirmRevoke()}
              className="h-9 rounded-xl bg-down px-4 text-xs font-semibold text-white disabled:opacity-40 cursor-pointer"
            >
              確認撤銷核准
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/**
 * 3) OKX 模擬盤 (#/demo-bot) 開箱四大策略全倉疊加 · 模擬盤預檢與調倉控制台
 */
const DEMO_PRESET_STEPS: ReadonlyArray<readonly [string, string]> = [
  ["demo_first_1x", "1.0x 首跑"],
  ["demo_step_1_5x", "1.5x"],
  ["steady", "2.0x"],
];

function StepCard({
  n,
  title,
  hint,
  done,
  children,
}: {
  n: number;
  title: string;
  hint: string;
  done: boolean;
  children: ReactNode;
}) {
  return (
    <li className="flex flex-col gap-2.5 rounded-xl border border-white/[0.08] bg-white/[0.02] p-3.5">
      <div className="flex items-center gap-2">
        <span
          className={cn(
            "inline-flex size-6 items-center justify-center rounded-full text-xs font-semibold",
            done ? "bg-ok/20 text-ok" : "bg-white/[0.08] text-foreground",
          )}
        >
          {done ? "✓" : n}
        </span>
        <span className="text-sm font-semibold text-foreground">{title}</span>
      </div>
      <p className="min-h-[2.5em] text-xs leading-relaxed text-muted-foreground">{hint}</p>
      <div className="mt-auto">{children}</div>
    </li>
  );
}

const ORDER_STATE_ZH: Record<string, string> = {
  FILLED: "成交",
  PARTIAL: "部分成交",
  LIVE: "掛單中",
  CANCELED: "未成交已撤",
  REJECTED: "被拒",
  UNKNOWN: "結果不明",
  SUBMITTING: "送出中",
};

function shortReason(reason: string | undefined): string {
  if (!reason) return "";
  if (reason.includes("50124")) return "金鑰沒有這個市場的交易權限";
  if (reason === "filled" || reason === "canceled") return "";
  return reason.length > 40 ? `${reason.slice(0, 40)}…` : reason;
}

function DemoRunStatus({ hist }: { hist: PortfolioDemoLedger | null }) {
  if (!hist) {
    return <div className="mb-3 text-xs text-muted-foreground">讀取運行紀錄中…</div>;
  }
  const orders = hist.orders.slice(0, 6);
  const lastTs = orders[0]?.ts_utc;
  const positions = Object.entries(hist.owned_positions ?? {});
  return (
    <div className="mb-4 rounded-xl border border-white/[0.08] bg-white/[0.02] p-3.5 text-xs">
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className="text-sm font-semibold text-foreground">運行狀態</span>
        <span className="text-muted-foreground">已啟用的策略會依排程每日 08:05（台北時間）自動調倉；下方可手動預檢與調倉</span>
      </div>
      <div className="grid grid-cols-1 gap-x-6 gap-y-1 md:grid-cols-2">
        <HairlineRow label="上次送單（台北）" value={lastTs ? formatDateTime(Date.parse(lastTs)) : "還沒送過"} />
        <HairlineRow
          label="本組合目前持有"
          value={positions.length ? positions.map(([k, v]) => `${k} ${v}`).join("、") : "沒有部位"}
        />
      </div>
      {orders.length > 0 && (
        <div className="mt-2 overflow-x-auto">
          <table className="w-full text-left font-mono text-t2">
            <thead>
              <tr className="border-b border-white/[0.06] text-t1 text-muted-foreground">
                <th className="py-1 pr-3">時間</th>
                <th className="py-1 pr-3">商品</th>
                <th className="py-1 pr-3">方向</th>
                <th className="py-1 pr-3">成交 / 要求</th>
                <th className="py-1 pr-3">結果</th>
                <th className="py-1">原因</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.05]">
              {orders.map((o) => (
                <tr key={o.cl_ord_id}>
                  <td className="py-1 pr-3 text-muted-foreground">{formatDateTime(Date.parse(o.ts_utc))}</td>
                  <td className="py-1 pr-3 text-foreground">{o.inst_id}</td>
                  <td className={cn("py-1 pr-3", o.side === "buy" ? "text-up" : "text-down")}>{o.side}</td>
                  <td className="py-1 pr-3">
                    {o.filled_qty} / {o.requested_qty}
                  </td>
                  <td
                    className={cn(
                      "py-1 pr-3 font-sans",
                      o.state === "FILLED" ? "text-ok" : o.state === "REJECTED" || o.state === "UNKNOWN" ? "text-bad" : "text-muted-foreground",
                    )}
                  >
                    {ORDER_STATE_ZH[o.state] ?? o.state}
                  </td>
                  <td className="py-1 font-sans text-muted-foreground">{shortReason(o.reason)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function CorePortfolioDemoPanel() {
  const [status, setStatus] = useState<PortfolioDemoStatusResponse | null>(null);
  const [dryPlan, setDryPlan] = useState<PortfolioDemoRebalanceResult | null>(null);
  const [busy, setBusy] = useState(false);

  const [execModalOpen, setExecModalOpen] = useState(false);
  const [execConfirm, setExecConfirm] = useState("");
  const [roundtripModalOpen, setRoundtripModalOpen] = useState(false);
  const [roundtripConfirm, setRoundtripConfirm] = useState("");
  const [flattenModalOpen, setFlattenModalOpen] = useState(false);
  const [flattenConfirm, setFlattenConfirm] = useState("");
  const [rearmModalOpen, setRearmModalOpen] = useState(false);
  const [rearmConfirm, setRearmConfirm] = useState("");
  const [presetId, setPresetId] = useState<string | null>(null);
  const [presetMult, setPresetMult] = useState<string | null>(null);

  const [hist, setHist] = useState<PortfolioDemoLedger | null>(null);

  const loadHist = useCallback(async () => {
    try {
      setHist(await corePortfolioApi.demoHistory());
    } catch {
      setHist(null);
    }
  }, []);

  useEffect(() => {
    void loadHist();
  }, [loadHist]);

  const loadPreset = useCallback(async () => {
    try {
      const res = await corePortfolioApi.strategies();
      setPresetId(res.config.preset_id);
      setPresetMult(res.config.directional_multiplier);
    } catch {
      setPresetId(null);
    }
  }, []);

  useEffect(() => {
    void loadPreset();
  }, [loadPreset]);

  const handlePickPreset = async (pid: string) => {
    setBusy(true);
    try {
      await corePortfolioApi.applyConfig({ preset_id: pid });
      setDryPlan(null);
      toast.success("已切換倍率，請重新預覽");
      await loadPreset();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "切換倍率失敗");
    } finally {
      setBusy(false);
    }
  };

  const handlePreflight = async () => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.demoStatus();
      setStatus(res);
      toast.success("已完成 OKX 模擬盤帳戶預檢與資金費對帳");
      void loadHist();
    } catch (err) {
      const payload = (err as { payload?: PortfolioDemoStatusResponse })?.payload;
      if (payload) setStatus(payload);
      toast.error(err instanceof Error ? err.message : "OKX Demo 連線預檢失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleDryRun = async () => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.demoRebalance(true, "");
      setDryPlan(res.rebalance);
      toast.success("已產出四大策略淨額合併調倉預覽（Dry-Run 零下單）");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Dry-Run 預覽失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleLiveDemoRebalance = async () => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.demoRebalance(false, execConfirm);
      setDryPlan(res.rebalance);
      setExecModalOpen(false);
      void loadHist();
      setExecConfirm("");
      toast.success("已完成 OKX Demo 四大策略實機調倉");
      await handlePreflight();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "模擬盤調倉執行失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleRoundtrip = async () => {
    setBusy(true);
    try {
      await corePortfolioApi.demoTestRoundtrip("DOGE-USDT-SWAP", roundtripConfirm);
      setRoundtripModalOpen(false);
      setRoundtripConfirm("");
      toast.success("已完成 DOGE-USDT-SWAP 最小交易單位開平歸零連通驗證");
      await handlePreflight();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "最小單連通測試失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmFlatten = async () => {
    setBusy(true);
    try {
      const outcome = describeFlattenResult((await corePortfolioApi.demoFlatten(flattenConfirm)).flatten);
      setFlattenModalOpen(false);
      setFlattenConfirm("");
      if (outcome.ok) toast.success(outcome.message);
      else toast.error(outcome.message, { duration: Infinity });
      await handlePreflight();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "全平模擬盤失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmRearm = async () => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.demoRearm(rearmConfirm);
      setRearmModalOpen(false);
      setRearmConfirm("");
      toast.success(`已解除日損鎖定（維持當日基準 ${res.day_baseline_usdt ?? res.new_day_baseline_usdt} USDT）`);
      await handlePreflight();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "解除日損鎖定失敗");
    } finally {
      setBusy(false);
    }
  };

  const pf = status?.preflight;

  return (
    <div className="mb-4 space-y-3">
      <Panel title="四大策略組合 · OKX 模擬盤">
        <DemoRunStatus hist={hist} />
        <ol className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <StepCard
            n={1}
            title="檢查帳戶"
            done={Boolean(pf?.ready_to_trade)}
            hint={
              !status
                ? "先按這裡，確認 OKX 模擬盤連得上、帳戶設定正確。只讀取，不會下單。"
                : !status.connected || !pf
                  ? "連不上，原因在下方。"
                  : pf.ready_to_trade
                    ? `可以交易 · 權益 ${formatDecimal(pf.equity_usdt, { digits: 2, prefix: "$" })}`
                    : `有 ${pf.blockers.length} 個問題要先處理，原因在下方。`
            }
          >
            <button
              type="button"
              disabled={busy}
              onClick={() => void handlePreflight()}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-primary px-3.5 text-xs font-semibold text-black hover:opacity-90 disabled:opacity-40 cursor-pointer"
            >
              <RefreshCw className={cn("size-3.5", busy && "animate-spin")} />
              <span>{status ? "重新檢查" : "檢查帳戶"}</span>
            </button>
          </StepCard>

          <StepCard
            n={2}
            title="選倍率"
            done={presetId === "demo_first_1x"}
            hint={`目前 ${presetMult ? `${Number(presetMult).toFixed(1)}x` : "讀取中"}。首輪 48 小時用 1.0x，沒問題再往上調。`}
          >
            <div className="flex flex-wrap gap-1.5">
              {DEMO_PRESET_STEPS.map(([pid, label]) => (
                <button
                  key={pid}
                  type="button"
                  disabled={busy || presetId === pid}
                  onClick={() => void handlePickPreset(pid)}
                  className={cn(
                    "h-9 rounded-xl border px-3 text-xs font-medium cursor-pointer disabled:cursor-default",
                    presetId === pid
                      ? "border-primary/60 bg-primary/15 text-primary"
                      : "border-white/[0.12] bg-white/[0.04] text-foreground hover:bg-white/[0.08] disabled:opacity-40",
                  )}
                >
                  {label}
                </button>
              ))}
            </div>
          </StepCard>

          <StepCard
            n={3}
            title="預覽後送單"
            done={Boolean(dryPlan && !dryPlan.dry_run)}
            hint={
              !pf?.ready_to_trade
                ? "第 1 步通過後才能送單。"
                : !dryPlan
                  ? "先按預覽，看會下哪些單；預覽不會下單。"
                  : dryPlan.dry_run
                    ? `預覽 ${dryPlan.planned_orders?.length ?? 0} 筆，確認沒問題再送出。`
                    : "已送出，回執在下方。"
            }
          >
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleDryRun()}
                className="h-9 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3 text-xs font-medium text-foreground hover:bg-white/[0.08] disabled:opacity-40 cursor-pointer"
              >
                預覽
              </button>
              <button
                type="button"
                disabled={busy || !pf?.ready_to_trade || !dryPlan}
                onClick={() => {
                  setExecConfirm("");
                  setExecModalOpen(true);
                }}
                className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-primary px-3.5 text-xs font-semibold text-black hover:opacity-90 disabled:opacity-40 cursor-pointer"
              >
                <Play className="size-3.5" />
                <span>確認送單</span>
              </button>
            </div>
          </StepCard>
        </ol>

        {!status ? null : !status.connected || !pf ? (
          <div className="mt-3 rounded-xl border border-bad/40 bg-bad/10 px-3.5 py-2.5 text-xs text-bad">
            連不上：{safeText(status.detail, "找不到 OKX 模擬盤金鑰")}
          </div>
        ) : (
          <div className="mt-3 grid grid-cols-1 lg:grid-cols-12 gap-4">
            <div className="lg:col-span-5 space-y-1">
              <div className="flex items-center justify-between text-xs pb-1">
                <span className="font-semibold text-foreground">
                  帳戶：{safeText(status.connection?.account_config.label)}（acctLv=
                  {safeText(status.connection?.account_config.acctLv)}）
                </span>
                <span className={pf.ready_to_trade ? "text-ok font-semibold" : "text-warn font-semibold"}>
                  {pf.ready_to_trade ? "預檢就緒" : "有阻斷項"}
                </span>
              </div>
              <HairlineRow
                label="模擬盤總權益 / 可用 USDT"
                value={`${formatDecimal(pf.equity_usdt, { digits: 2, prefix: "$" })} / ${formatDecimal(pf.usdt_avail, { digits: 2, prefix: "$" })}`}
              />
              <HairlineRow
                label="目前持倉 / 未成交掛單"
                value={`${pf.open_positions_count} 筆 / ${pf.pending_orders_count} 筆`}
              />
              <HairlineRow
                label="1Dutc 訊號來源與新鮮度"
                value={`${safeText(pf.signal_as_of_utc)} · ${pf.signal_fresh ? "新鮮可用" : "待刷新"}`}
                tone={pf.signal_fresh ? "text-ok" : "text-warn"}
              />
              <HairlineRow
                label="累計已對帳資金費帳單"
                value={formatDecimal(status.history.total_funding_reconciled_usdt, {
                  digits: 4,
                  sign: true,
                  prefix: "$",
                })}
              />
              {pf.disaster_latched && (
                <div className="pt-2 flex items-center justify-between gap-2 rounded-xl border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad">
                  <span>極端日損停新增鎖存已觸發（僅准減倉）</span>
                  <button
                    type="button"
                    onClick={() => {
                      setRearmConfirm("");
                      setRearmModalOpen(true);
                    }}
                    className="rounded-lg border border-bad/50 bg-background px-2.5 py-1 text-t1 text-foreground cursor-pointer"
                  >
                    本人解除鎖定
                  </button>
                </div>
              )}
              {pf.blockers.length > 0 && (
                <div className="pt-1 text-t2 text-bad">{pf.blockers.join("；")}</div>
              )}
            </div>

            <div className="lg:col-span-7 border-t lg:border-t-0 lg:border-l border-white/[0.06] pt-3 lg:pt-0 lg:pl-4">
              <div className="text-xs font-medium text-foreground mb-1.5">
                三幣現貨＋永續套利最小合約數量可行性試算
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-white/[0.06] text-t1 text-muted-foreground font-mono">
                      <th className="py-1.5 pr-3">配對</th>
                      <th className="py-1.5 pr-3">目標持倉價值</th>
                      <th className="py-1.5 pr-3">現貨數量</th>
                      <th className="py-1.5 pr-3">永續合約數量</th>
                      <th className="py-1.5">狀態</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05] font-mono">
                    {pf.carry_feasibility.map((c) => (
                      <tr key={c.pair}>
                        <td className="py-1.5 pr-3 text-foreground">{c.pair}</td>
                        <td className="py-1.5 pr-3">${safeText(c.target_usdt)}</td>
                        <td className="py-1.5 pr-3">{safeText(c.spot_qty)}</td>
                        <td className="py-1.5 pr-3">{safeText(c.swap_contracts)}</td>
                        <td className={cn("py-1.5", c.feasible ? "text-ok" : "text-warn")}>
                          {c.feasible ? "可精準配對" : safeText(c.note)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {dryPlan && (
          <div className="mt-3 border-t border-white/[0.06] pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs mb-2">
              <span className="font-semibold text-foreground">
                {dryPlan.dry_run ? "Dry-Run 合併調倉規劃明細（尚未送單）" : "實機調倉執行回執"} · 基準日{" "}
                {safeText(dryPlan.as_of_utc)}
              </span>
              <span className="font-mono text-t1 text-muted-foreground">
                壓測縮放係數 {safeText(dryPlan.stress_scale, "1.0000")} · 規劃{" "}
                {dryPlan.planned_orders?.length ?? 0} 筆
              </span>
            </div>
            {dryPlan.planned_orders && dryPlan.planned_orders.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs font-mono">
                  <thead>
                    <tr className="border-b border-white/[0.06] text-t1 text-muted-foreground">
                      <th className="py-1.5 pr-3">商品</th>
                      <th className="py-1.5 pr-3">方向</th>
                      <th className="py-1.5 pr-3">執行方式</th>
                      <th className="py-1.5 pr-3">下單數量</th>
                      <th className="py-1.5">調整金額（USDT）</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05]">
                    {dryPlan.planned_orders.map((o, idx) => (
                      <tr key={`${o.inst_id}-${idx}`}>
                        <td className="py-1.5 pr-3 text-foreground">{o.inst_id}</td>
                        <td className={cn("py-1.5 pr-3", o.side === "buy" ? "text-up" : "text-down")}>
                          {o.side}
                        </td>
                        <td className="py-1.5 pr-3 text-muted-foreground">
                          {safeText(o.exec_mode ?? o.order_type)}
                        </td>
                        <td className="py-1.5 pr-3">{safeText(o.quantized_sz ?? o.qty)}</td>
                        <td className="py-1.5">{safeText(o.delta_notional_usdt ?? o.delta_usdt)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="text-xs text-muted-foreground">目前倉位已在緩衝帶內，無須送出新委託。</div>
            )}
          </div>
        )}
        <div className="mt-4 flex flex-wrap items-center justify-end gap-2 border-t border-white/[0.06] pt-3">
          <span className="mr-auto text-t2 text-muted-foreground">其他操作（平常用不到）</span>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setRoundtripConfirm("");
              setRoundtripModalOpen(true);
            }}
            className="h-8 rounded-lg border border-white/[0.1] bg-white/[0.03] px-2.5 text-t2 text-muted-foreground hover:text-foreground disabled:opacity-40 cursor-pointer"
          >
            最小單連通測試
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setFlattenConfirm("");
              setFlattenModalOpen(true);
            }}
            className="inline-flex h-8 items-center gap-1 rounded-lg border border-bad/40 bg-bad/10 px-2.5 text-t2 font-medium text-bad hover:bg-bad/20 disabled:opacity-40 cursor-pointer"
          >
            <OctagonX className="size-3.5" />
            <span>全部平倉</span>
          </button>
        </div>
      </Panel>

      {/* 確認執行模擬盤調倉彈窗 */}
      <Dialog open={execModalOpen} onOpenChange={setExecModalOpen}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>確認送出 OKX 模擬盤四大策略調倉委託</DialogTitle>
            <DialogDescription>
              系統將刷新最新已收盤 1Dutc 行情，並以模擬盤標籤送出淨額合併委託。請由你本人輸入「執行模擬盤調倉」七字確認（代理絕不代按）。
            </DialogDescription>
          </DialogHeader>
          <input
            type="text"
            value={execConfirm}
            onChange={(e) => setExecConfirm(e.target.value)}
            placeholder="請輸入：執行模擬盤調倉"
            className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm font-mono"
          />
          <DialogFooter>
            <button
              type="button"
              onClick={() => setExecModalOpen(false)}
              className="h-9 rounded-xl border border-border px-3.5 text-xs text-muted-foreground cursor-pointer"
            >
              取消返回
            </button>
            <button
              type="button"
              disabled={busy || execConfirm.trim() !== "執行模擬盤調倉"}
              onClick={() => void handleLiveDemoRebalance()}
              className="h-9 rounded-xl bg-primary px-4 text-xs font-semibold text-black disabled:opacity-40 cursor-pointer"
            >
              執行模擬盤調倉
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 確認最小單連通測試彈窗 */}
      <Dialog open={roundtripModalOpen} onOpenChange={setRoundtripModalOpen}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>確認執行 OKX 模擬盤最小單開平測試</DialogTitle>
            <DialogDescription>
              將在 OKX Demo 送出 DOGE-USDT-SWAP 最小交易單位開倉並立即平倉歸零（若帳戶內存在外部陌生倉位或掛單將自動阻斷）。請由你本人輸入「測試最小開平」五字確認。
            </DialogDescription>
          </DialogHeader>
          <input
            type="text"
            value={roundtripConfirm}
            onChange={(e) => setRoundtripConfirm(e.target.value)}
            placeholder="請輸入：測試最小開平"
            className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm font-mono"
          />
          <DialogFooter>
            <button
              type="button"
              onClick={() => setRoundtripModalOpen(false)}
              className="h-9 rounded-xl border border-border px-3.5 text-xs text-muted-foreground cursor-pointer"
            >
              取消返回
            </button>
            <button
              type="button"
              disabled={busy || roundtripConfirm.trim() !== "測試最小開平"}
              onClick={() => void handleRoundtrip()}
              className="h-9 rounded-xl bg-primary px-4 text-xs font-semibold text-black disabled:opacity-40 cursor-pointer"
            >
              執行最小開平測試
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 確認全平模擬盤彈窗 */}
      <Dialog open={flattenModalOpen} onOpenChange={setFlattenModalOpen}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>緊急全平本組合引擎 OKX 模擬盤持倉</DialogTitle>
            <DialogDescription>
              將先平本組合引擎建立之永續合約再賣出本引擎現貨（外部陌生倉位與委託維持不動）。請由你本人輸入「全平模擬盤」五字確認。
            </DialogDescription>
          </DialogHeader>
          <input
            type="text"
            value={flattenConfirm}
            onChange={(e) => setFlattenConfirm(e.target.value)}
            placeholder="請輸入：全平模擬盤"
            className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm font-mono"
          />
          <DialogFooter>
            <button
              type="button"
              onClick={() => setFlattenModalOpen(false)}
              className="h-9 rounded-xl border border-border px-3.5 text-xs text-muted-foreground cursor-pointer"
            >
              取消返回
            </button>
            <button
              type="button"
              disabled={busy || flattenConfirm.trim() !== "全平模擬盤"}
              onClick={() => void handleConfirmFlatten()}
              className="h-9 rounded-xl bg-bad px-4 text-xs font-semibold text-white disabled:opacity-40 cursor-pointer"
            >
              確認全平模擬盤
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 確認解除極端日損鎖定彈窗 */}
      <Dialog open={rearmModalOpen} onOpenChange={setRearmModalOpen}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>人工解除模擬盤極端日損停新增鎖定</DialogTitle>
            <DialogDescription>
              保留當日台北基準不重設虧損額度；僅在跨台北日（00:00，即 UTC 16:00）或當日虧損已回升低於門檻時允許解除。請由你本人輸入「解除日損鎖定」六字確認。
            </DialogDescription>
          </DialogHeader>
          <input
            type="text"
            value={rearmConfirm}
            onChange={(e) => setRearmConfirm(e.target.value)}
            placeholder="請輸入：解除日損鎖定"
            className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm font-mono"
          />
          <DialogFooter>
            <button
              type="button"
              onClick={() => setRearmModalOpen(false)}
              className="h-9 rounded-xl border border-border px-3.5 text-xs text-muted-foreground cursor-pointer"
            >
              保持鎖定
            </button>
            <button
              type="button"
              disabled={busy || rearmConfirm.trim() !== "解除日損鎖定"}
              onClick={() => void handleConfirmRearm()}
              className="h-9 rounded-xl bg-primary px-4 text-xs font-semibold text-black disabled:opacity-40 cursor-pointer"
            >
              確認解除日損鎖定
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/**
 * 4) 本機模擬實例 (#/bots) 開箱四大策略虛擬拆帳 vs 實倉逐筆對帳面板
 */
export function CorePortfolioPaperReconcilePanel() {
  const [tr, setTr] = useState<PortfolioTradingResponse | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await corePortfolioApi.trading(signal);
      if (!signal?.aborted) setTr(data);
    } catch {
      // 靜默降級
    }
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    void load(ctrl.signal);
    return () => ctrl.abort();
  }, [load]);

  const handleStep = async (days: number) => {
    setBusy(true);
    try {
      await corePortfolioApi.paperStep(days);
      await load();
      toast.success(`Paper 組合已推進 ${days} 日並完成單一寫入者對帳`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "推進失敗");
    } finally {
      setBusy(false);
    }
  };

  if (!tr) return null;

  return (
    <div className="mt-3 rounded-xl border border-border/80 bg-surface/90 overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/80 px-3.5 py-2.5 bg-secondary/30">
        <div className="flex items-center gap-2">
          <Layers className="size-4 text-primary" />
          <span className="text-xs font-semibold text-foreground">
            開箱四大策略 · 免金鑰 Paper 虛擬拆帳與合併實倉對帳
          </span>
          <span
            className={cn(
              "font-mono text-t1 font-semibold",
              tr.reconcile.reconciled ? "text-up" : "text-down",
            )}
          >
            {tr.reconcile.reconciled ? "誤差 0（已對帳）" : "對帳異常"}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={busy || Boolean(tr.needs_market_data) || Boolean(tr.market_incomplete)}
            onClick={() => void handleStep(1)}
            className="rounded-lg bg-primary px-2.5 py-1 text-t2 font-semibold text-black hover:opacity-90 disabled:opacity-40 cursor-pointer"
          >
            推進 1 日調倉
          </button>
          <button
            type="button"
            disabled={busy || Boolean(tr.needs_market_data) || Boolean(tr.market_incomplete)}
            onClick={() => void handleStep(5)}
            className="rounded-lg border border-border px-2.5 py-1 text-t2 text-foreground hover:bg-secondary/60 disabled:opacity-40 cursor-pointer"
          >
            +5 日
          </button>
        </div>
      </div>

      {tr.needs_market_data ? (
        <div className="p-4 space-y-2 text-xs text-muted-foreground">
          <div className="font-semibold text-warn">請先下載本機 OKX 歷史行情</div>
          <p>
            下載完成前 Paper 暫不建立帳本，亦不顯示合成損益或提供調倉推進。請先以公開資料抓取工具
            <span className="mx-1 font-mono text-foreground">tools\fetch_okx_multi_research.py</span>
            下載 10 檔永續與 3 檔現貨歷史行情（至少 380 個連續日與完整資金費），完成後重新整理頁面即可建立帳本。
          </p>
          <button
            type="button"
            onClick={() => {
              void navigator.clipboard?.writeText(FETCH_MULTI_RESEARCH_CMD);
              toast.success("已複製歷史行情下載指令");
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-secondary/40 px-3 text-t2 font-medium text-foreground hover:border-primary/50 cursor-pointer"
          >
            <span>複製完整下載指令</span>
          </button>
        </div>
      ) : (
      <div className="overflow-x-auto p-3">
        {tr.legacy_synthetic_book && (
          <div className="mb-2.5 rounded-lg border border-primary/30 bg-primary/10 px-2.5 py-2 text-t2 text-foreground break-words">
            此 Paper 帳本建立於舊版內建合成樣本，目前維持原檔不自動換檔或刪除；若要改用真實行情，請下載歷史行情後手動重置 Paper 帳戶。
          </div>
        )}
        {tr.market_incomplete && (
          <div className="mb-2.5 rounded-lg border border-warn/30 bg-warn/10 px-2.5 py-2 text-t2 text-warn break-words">
            本機 OKX 歷史行情目前不完整，已保留既有帳本與風控設定並暫停推進與開新倉；補齊歷史行情後重新整理即可恢復。
          </div>
        )}
        {tr.reconcile_rows.length === 0 ? (
          <p className="py-4 text-center text-xs text-muted-foreground font-mono">
            目前 Paper 帳戶為全現金初始態，點右上「推進 1 日調倉」即可檢視四策略合併對帳明細
          </p>
        ) : (
          <table className="w-full text-left text-xs font-mono">
            <thead>
              <tr className="border-b border-border/60 text-t1 text-muted-foreground">
                <th className="py-1.5 pr-3">商品</th>
                <th className="py-1.5 pr-3">標記價</th>
                <th className="py-1.5 pr-3">合併實倉數量</th>
                <th className="py-1.5 pr-3">虛擬加總數量</th>
                <th className="py-1.5 pr-3">對帳差額</th>
                <th className="py-1.5">各策略虛擬拆帳腿</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {tr.reconcile_rows.map((r) => (
                <tr key={r.inst_id}>
                  <td className="py-2 pr-3 font-semibold text-foreground whitespace-nowrap">{r.inst_id}</td>
                  <td className="py-2 pr-3">${formatDecimal(r.mark_px, { digits: 4 })}</td>
                  <td className="py-2 pr-3">{formatDecimal(r.exchange_qty, { digits: 4 })}</td>
                  <td className="py-2 pr-3">{formatDecimal(r.virtual_sum_qty, { digits: 4 })}</td>
                  <td className={cn("py-2 pr-3", r.matched ? "text-up" : "text-down")}>
                    {r.matched ? "0" : safeText(r.drift_qty)}
                  </td>
                  <td className="py-2 text-t1 text-muted-foreground font-sans">
                    {r.virtual_legs
                      .map((l) => `${l.label}: ${formatDecimal(l.notional_usdt, { digits: 1, prefix: "$" })}`)
                      .join(" ｜ ")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      )}
    </div>
  );
}

/**
 * 5) 風控中心 (#/risk) 四鍵分離風控與三幣雙腿對沖跳漲監控面板
 */
export function CorePortfolioRiskActionsPanel() {
  const [tr, setTr] = useState<PortfolioTradingResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [flattenOpen, setFlattenOpen] = useState(false);
  const [flattenConfirm, setFlattenConfirm] = useState("");

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await corePortfolioApi.trading(signal);
      if (!signal?.aborted) setTr(data);
    } catch {
      // 靜默降級
    }
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    void load(ctrl.signal);
    return () => ctrl.abort();
  }, [load]);

  const handleTogglePause = async () => {
    if (!tr) return;
    setBusy(true);
    try {
      const res = await corePortfolioApi.pause(!tr.pause_new_entries);
      setTr(res.trading);
      toast.success(!tr.pause_new_entries ? "已暫停組合新增部位（減倉照常）" : "已恢復組合新增部位");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "切換暫停失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleCancelOrders = async () => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.cancelOrders();
      setTr(res.trading);
      toast.success("已撤銷全部未成交掛單並回讀實倉");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "撤單失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleExitOne = async (sid: string, label: string) => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.exitStrategy(sid);
      setTr(res.trading);
      toast.success(`已單獨退出「${label}」，其餘策略倉位不受影響`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "單策略退出被風控攔截");
    } finally {
      setBusy(false);
    }
  };

  const handleFlattenPaper = async () => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.flattenAll(flattenConfirm);
      setTr(res.trading);
      setFlattenOpen(false);
      setFlattenConfirm("");
      toast.success("已完成 Paper 組合全平清倉（先平永續再賣現貨）");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "全平失敗");
    } finally {
      setBusy(false);
    }
  };

  if (!tr) return null;

  return (
    <div className="mt-3">
      <Panel
        title={
          <div className="flex items-center gap-2">
            <ShieldCheck className="size-4 text-primary" />
            <span>開箱四大策略組合 · 四鍵分離風控與雙腿對沖監控</span>
          </div>
        }
        meta={
          <span className="font-mono text-t2 text-muted-foreground">
            單策略退出絕不誤平同幣反向他核倉位
          </span>
        }
      >
        <div className="flex flex-wrap items-center gap-2 pb-3 border-b border-border/50">
          <button
            type="button"
            disabled={busy || Boolean(tr.needs_market_data)}
            onClick={() => void handleTogglePause()}
            className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-border bg-secondary/40 px-3 text-xs font-medium text-foreground hover:border-primary/50 disabled:opacity-40 cursor-pointer"
          >
            <Pause className="size-3.5 text-warn" />
            <span>{tr.pause_new_entries ? "恢復允許新增部位" : "1. 暫停新增部位"}</span>
          </button>

          <button
            type="button"
            disabled={busy || Boolean(tr.needs_market_data)}
            onClick={() => void handleCancelOrders()}
            className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-border bg-secondary/40 px-3 text-xs font-medium text-foreground hover:border-primary/50 disabled:opacity-40 cursor-pointer"
          >
            <XCircle className="size-3.5 text-muted-foreground" />
            <span>2. 撤銷全部掛單（{tr.open_orders_count}）</span>
          </button>

          {CORE_STRATEGY_OPTIONS.map((s) => (
            <button
              key={s.id}
              type="button"
              disabled={busy || Boolean(tr.needs_market_data) || tr.strategy_enabled[s.id] === false}
              onClick={() => void handleExitOne(s.id, s.label)}
              className="inline-flex h-8 items-center gap-1 rounded-xl border border-border/80 bg-background px-2.5 text-t2 text-muted-foreground hover:text-foreground hover:border-warn/50 disabled:opacity-40 cursor-pointer"
            >
              <RotateCcw className="size-3" />
              <span>退出 {s.label.split(" ")[0]}</span>
            </button>
          ))}

          <button
            type="button"
            disabled={busy || Boolean(tr.needs_market_data)}
            onClick={() => {
              setFlattenConfirm("");
              setFlattenOpen(true);
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-down/50 bg-down/12 px-3 text-xs font-semibold text-down hover:bg-down/20 disabled:opacity-40 ml-auto cursor-pointer"
          >
            <AlertTriangle className="size-3.5" />
            <span>4. Paper 全平清倉</span>
          </button>
        </div>

        {tr.carry_pairs.length > 0 && (
          <div className="mt-2.5 overflow-x-auto">
            <table className="w-full text-left text-xs font-mono">
              <thead>
                <tr className="border-b border-border/50 text-t1 text-muted-foreground">
                  <th className="py-1.5 pr-3">套利幣種</th>
                  <th className="py-1.5 pr-3">現貨持倉價值</th>
                  <th className="py-1.5 pr-3">永續 Short 持倉價值</th>
                  <th className="py-1.5 pr-3">雙腿淨失衡</th>
                  <th className="py-1.5 pr-3">空單漲幅 / 縮倉線</th>
                  <th className="py-1.5">近 30 日年化資金費</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {tr.carry_pairs.map((p) => (
                  <tr key={p.coin}>
                    <td className="py-1.5 pr-3 font-semibold text-foreground">{p.coin}</td>
                    <td className="py-1.5 pr-3">${formatDecimal(p.spot_notional_usdt, { digits: 2 })}</td>
                    <td className="py-1.5 pr-3">${formatDecimal(p.swap_notional_usdt, { digits: 2 })}</td>
                    <td className={cn("py-1.5 pr-3", p.hedged ? "text-up" : "text-warn")}>
                      ${formatDecimal(p.imbalance_usdt, { digits: 2 })}
                    </td>
                    <td className="py-1.5 pr-3">
                      {safeText(p.short_jump_pct)}% / +{safeText(p.reduce_trigger_pct)}%
                    </td>
                    <td className="py-1.5 text-primary">{safeText(p.funding_30d_pct)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Dialog open={flattenOpen} onOpenChange={setFlattenOpen}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>確認執行 Paper 組合緊急全平清倉</DialogTitle>
            <DialogDescription>
              將先平掉所有永續合約再賣出現貨，並鎖定帳戶新增開倉。請輸入「全平清倉」四字確認。
            </DialogDescription>
          </DialogHeader>
          <input
            type="text"
            value={flattenConfirm}
            onChange={(e) => setFlattenConfirm(e.target.value)}
            placeholder="請輸入：全平清倉"
            className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm font-mono"
          />
          <DialogFooter>
            <button
              type="button"
              onClick={() => setFlattenOpen(false)}
              className="h-9 rounded-xl border border-border px-3.5 text-xs text-muted-foreground cursor-pointer"
            >
              取消返回
            </button>
            <button
              type="button"
              disabled={busy || flattenConfirm.trim() !== "全平清倉"}
              onClick={() => void handleFlattenPaper()}
              className="h-9 rounded-xl bg-down px-4 text-xs font-semibold text-white disabled:opacity-40 cursor-pointer"
            >
              確認全平清倉
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/**
 * 6) 歷史回測 (#/backtest) 與參數優化 (#/optimization) 開箱四大策略專屬快速實驗室
 */
export function CorePortfolioBacktestLabPanel({ mode }: { mode: "backtest" | "optimize" }) {
  const [strategyId, setStrategyId] = useState<string>("core_tsmom_1d");
  const [capital, setCapital] = useState("1000");
  const [multiplier, setMultiplier] = useState("1.0");
  const [lookbackDays, setLookbackDays] = useState(365);
  const [busy, setBusy] = useState(false);
  const [btRes, setBtRes] = useState<PortfolioBacktestResponse | null>(null);
  const [optRes, setOptRes] = useState<PortfolioOptimizeResponse | null>(null);
  const [marketSource, setMarketSource] = useState<{
    data_source: string;
    data_source_label: string;
  } | null>(null);

  useEffect(() => {
    const ac = new AbortController();
    corePortfolioApi
      .health(ac.signal)
      .then((res) => {
        if (res?.data_source || res?.data_source_label) {
          setMarketSource({
            data_source: res.data_source ?? "",
            data_source_label: res.data_source_label ?? "",
          });
        }
      })
      .catch(() => {
        // 離線或後端尚未就緒時略過，待執行結果回傳再更新來源標籤
      });
    return () => ac.abort();
  }, []);

  const activeDataSource =
    (mode === "backtest" ? btRes?.data_source : optRes?.data_source) ??
    marketSource?.data_source ??
    "";
  const activeDataSourceLabel =
    (mode === "backtest" ? btRes?.data_source_label : optRes?.data_source_label) ??
    marketSource?.data_source_label ??
    "";

  const handleRunBacktest = async () => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.runBacktest({
        strategy_id: strategyId,
        initial_capital_usdt: capital,
        multiplier,
        lookback_days: lookbackDays,
        fee_bps: "5",
        top_k: 2,
        target_ann_vol_pct: "25",
      });
      setBtRes(res);
      toast.success(`已完成 ${res.strategy_label} 70/30 樣本內外純 Decimal 回測`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "回測執行失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleRunOptimize = async () => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.runOptimize({
        strategy_id: strategyId,
        initial_capital_usdt: capital,
        lookback_days: Math.min(730, Math.max(180, lookbackDays)),
        fee_bps: "5",
      });
      setOptRes(res);
      toast.success(`已完成 3×3 參數鄰近高原檢驗（合格格數 ${res.qualified_count}/${res.total_cells}）`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "高原優化失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleApplyDraft = async () => {
    if (!optRes) return;
    setBusy(true);
    try {
      await corePortfolioApi.applyConfig(optRes.draft_patch);
      toast.success("已將高原優化草稿經過壓測套入組合配置");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "套用草稿失敗");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mb-3">
      <Panel
        title={
          mode === "backtest"
            ? "內建四大策略 · 70/30 樣本內外純 Decimal 快速回測"
            : "內建四大策略 · 3×3 參數鄰近高原穩健度優化（防尖峰過擬合）"
        }
        meta={
          <span className="font-mono text-t1 text-primary">
            與全倉執行引擎共用同一套 Decimal 算術
            {activeDataSourceLabel ? ` · 資料來源：${activeDataSourceLabel}` : ""}
          </span>
        }
      >
        {activeDataSource === "synthetic_fallback" && (
          <div
            data-testid="portfolio-synthetic-data-banner"
            className="mb-3 space-y-1 rounded-xl border border-warn/35 bg-warn/10 px-3 py-2 text-xs leading-relaxed text-foreground"
          >
            <div className="font-semibold text-warn">
              目前使用內建合成體驗樣本（{activeDataSourceLabel || "synthetic_fallback"}）
            </div>
            <p className="text-muted-foreground">
              本機尚未補齊 OKX 歷史行情，目前回測與優化結果僅供功能體驗，不代表真實市場績效；OKX 模擬盤組合也會擋下啟用。請先在終端機執行：
            </p>
            <code className="block rounded-lg bg-black/35 px-2.5 py-1.5 font-mono text-t1 text-foreground break-all select-all">
              {FETCH_MULTI_RESEARCH_CMD}
            </code>
          </div>
        )}
        <div className="flex flex-wrap items-end gap-2.5">
          <div className="space-y-1 min-w-[14rem] flex-1">
            <span className="block text-t2 text-muted-foreground">選擇開箱預設策略</span>
            <V2Select
              aria-label="選擇開箱預設策略"
              value={strategyId}
              onChange={(v) => setStrategyId(v)}
              className="w-full"
              options={CORE_STRATEGY_OPTIONS.map((opt) => ({
                value: opt.id,
                label: opt.label,
              }))}
            />
          </div>

          <label className="space-y-1 w-28">
            <span className="text-t2 text-muted-foreground">起始本金 (U)</span>
            <input
              type="number"
              min={100}
              step={100}
              value={capital}
              onChange={(e) => setCapital(e.target.value)}
              className="w-full h-9 rounded-xl border border-border bg-background px-2.5 text-base md:text-xs font-mono"
            />
          </label>

          {mode === "backtest" && (
            <label className="space-y-1 w-24">
              <span className="text-t2 text-muted-foreground">倍率 (x)</span>
              <input
                type="number"
                min={0.5}
                max={5}
                step={0.5}
                value={multiplier}
                onChange={(e) => setMultiplier(e.target.value)}
                className="w-full h-9 rounded-xl border border-border bg-background px-2.5 text-base md:text-xs font-mono"
              />
            </label>
          )}

          <div className="space-y-1 w-28">
            <span className="block text-t2 text-muted-foreground">回溯天數</span>
            <V2Select
              aria-label="回溯天數"
              value={lookbackDays}
              onChange={(v) => setLookbackDays(v)}
              mono
              className="w-full"
              options={[
                { value: 180, label: "180 天" },
                { value: 365, label: "365 天" },
                { value: 730, label: "730 天" },
                ...(mode === "backtest" ? [{ value: 1460, label: "1,460 天" }] : []),
              ]}
            />
          </div>

          <button
            type="button"
            disabled={busy}
            onClick={() => void (mode === "backtest" ? handleRunBacktest() : handleRunOptimize())}
            className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-semibold text-black hover:opacity-90 disabled:opacity-40 cursor-pointer"
          >
            {mode === "backtest" ? <Play className="size-3.5" /> : <Sparkles className="size-3.5" />}
            <span>{mode === "backtest" ? "執行預設策略回測" : "執行 3×3 高原檢驗"}</span>
          </button>
        </div>

        {mode === "backtest" && btRes && (
          <div className="mt-3 grid grid-cols-1 lg:grid-cols-12 gap-4 border-t border-border/60 pt-3">
            <div className="lg:col-span-5 space-y-1">
              <div className="text-xs font-semibold text-foreground pb-1">
                {btRes.strategy_label} · {safeText(btRes.period)}
              </div>
              <div className="text-t1 text-muted-foreground pb-1">
                資料來源：{safeText(btRes.data_source_label)}
              </div>
              <HairlineRow
                label="期末淨值 / 總報酬率"
                value={`$${safeText(btRes.metrics.final_equity_usdt)}（${safeText(btRes.metrics.total_return_pct)}%）`}
                tone={toneOf(btRes.metrics.total_return_pct)}
              />
              <HairlineRow
                label="年化報酬 CAGR / 最大回撤"
                value={`${safeText(btRes.metrics.cagr_pct)}% / -${safeText(btRes.metrics.max_drawdown_pct)}%`}
              />
              <HairlineRow
                label="70% 樣本內 / 30% 樣本外報酬"
                value={`${safeText(btRes.metrics.in_sample_return_pct)}% / ${safeText(btRes.metrics.out_of_sample_return_pct)}%`}
              />
              <HairlineRow
                label="Sharpe / 累計資金費與手續費"
                value={`${safeText(btRes.metrics.sharpe)} · 資 $${safeText(btRes.metrics.total_funding_usdt)} / 費 $${safeText(btRes.metrics.total_fees_usdt)}`}
              />
            </div>
            <div className="lg:col-span-7 h-44 min-w-0">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={btRes.curve} margin={{ top: 6, right: 6, bottom: 0, left: 0 }}>
                  <defs>
                    <linearGradient id="core-bt-eq" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="var(--color-primary)" stopOpacity={0.32} />
                      <stop offset="100%" stopColor="var(--color-primary)" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <YAxis hide domain={["auto", "auto"]} />
                  <Tooltip
                    content={({ active, payload }) => {
                      if (!active || !payload?.length) return null;
                      const p = payload[0].payload as {
                        date: string;
                        equity: number;
                        segment: string;
                      };
                      return (
                        <div className="rounded-lg border border-border bg-surface-raised px-2.5 py-1.5 font-mono text-t2">
                          {p.date}（{p.segment.toUpperCase()}）· ${p.equity.toFixed(2)}
                        </div>
                      );
                    }}
                  />
                  <Area
                    type="monotone"
                    dataKey="equity"
                    stroke="var(--color-primary)"
                    strokeWidth={1.5}
                    fill="url(#core-bt-eq)"
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>
        )}

        {mode === "optimize" && optRes && (
          <div className="mt-3 border-t border-border/60 pt-3 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div>
                <span className="font-semibold text-foreground">{optRes.strategy_label}</span>
                <span className="ml-2 font-mono text-t1 text-muted-foreground">
                  資料來源：{safeText(optRes.data_source_label)}
                </span>
                <span className="ml-2 text-muted-foreground">{safeText(optRes.verdict_note)}</span>
              </div>
              {Object.keys(optRes.draft_patch).length > 0 && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleApplyDraft()}
                  className="inline-flex h-8 items-center gap-1 rounded-xl border border-primary/50 bg-primary/14 px-3 text-xs font-semibold text-primary hover:bg-primary/25 cursor-pointer"
                >
                  <CheckCircle2 className="size-3.5" />
                  <span>將最佳高原草稿套入組合配置</span>
                </button>
              )}
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs font-mono">
                <thead>
                  <tr className="border-b border-border/50 text-t1 text-muted-foreground">
                    <th className="py-1.5 pr-3">{optRes.x_param}</th>
                    <th className="py-1.5 pr-3">{optRes.y_param}</th>
                    <th className="py-1.5 pr-3">樣本內報酬</th>
                    <th className="py-1.5 pr-3">樣本外報酬</th>
                    <th className="py-1.5 pr-3">本身 Sharpe</th>
                    <th className="py-1.5 pr-3">鄰域高原 Sharpe</th>
                    <th className="py-1.5">判定</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/40">
                  {optRes.cells.map((c) => (
                    <tr key={`${c.xi}-${c.yi}`}>
                      <td className="py-1.5 pr-3">{c.x_val}</td>
                      <td className="py-1.5 pr-3">{c.y_val}</td>
                      <td className="py-1.5 pr-3">{c.in_sample_return_pct}%</td>
                      <td className={cn("py-1.5 pr-3", c.oos_pass ? "text-up" : "text-down")}>
                        {c.out_of_sample_return_pct}%
                      </td>
                      <td className="py-1.5 pr-3">{c.sharpe}</td>
                      <td className="py-1.5 pr-3 text-primary font-semibold">{c.plateau_sharpe}</td>
                      <td className="py-1.5 font-sans">
                        {c.qualified ? (
                          <span className="text-up">穩健高原</span>
                        ) : c.is_spike ? (
                          <span className="text-warn">孤立尖峰（剔除）</span>
                        ) : (
                          <span className="text-muted-foreground">樣本外未過</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </Panel>
    </div>
  );
}
