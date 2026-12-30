import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import {
  ArrowUpRight,
  Bell,
  BellRing,
  Check,
  Copy,
  Cpu,
  FolderCode,
  KeyRound,
  Lock,
  Server,
  ShieldAlert,
  ShieldCheck,
  Timer,
} from "lucide-react";
import { researchApi, type ResearchVersion } from "@/adapters/research-api-adapter";
import {
  corePortfolioApi,
  folderVerifyCacheKey,
  pruneFolderVerifyCache,
  type FolderStrategyItem,
  type PortfolioExtensionsResponse,
  type PortfolioStrategiesResponse,
  type StrategyVerifyResponse,
} from "@/adapters/core-portfolio-adapter";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { instancesApi, type InstancesResponse } from "@/adapters/strategy-instances-adapter";
import { fetchDemoBotOverview } from "@/adapters/demo-bot-api-adapter";
import {
  fetchIntelV2Status,
  fetchOpsStatus,
  fetchPortfolioHealth,
  type IntelV2StatusResponse,
  type OpsStatusResponse,
  type OptionalApiResult,
  type PortfolioHealthResponse,
} from "@/adapters/ops-status-adapter";
import type { DemoBotOverviewDTO } from "@/contracts/demo-bot";
import { useCatStore } from "@/state/catStore";
import {
  useV2WorkspaceStore,
  type V2NotificationBadgeScope,
} from "@/v2/store/v2WorkspaceStore";
import { useRouter } from "@/lib/router";
import { formatDateTime, formatDecimal, formatRatioPct } from "@/lib/format";
import { BUILDER_CODE_NOTICE, RISK_DISCLOSURE_LINES, RISK_DISCLOSURE_URL } from "@/lib/builder-code";
import { serviceHost } from "@/lib/service-host";
import { backendSyncText } from "@/lib/status-truth";

function formatUntil(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return "尚未排程";
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return "尚未排程";
  const diffMin = Math.round((ts - nowMs) / 60000);
  if (diffMin <= 0) return "即將執行";
  if (diffMin < 60) return `${diffMin} 分鐘後`;
  const h = Math.floor(diffMin / 60);
  const m = diffMin % 60;
  return m > 0 ? `${h} 小時 ${m} 分後` : `${h} 小時後`;
}

export type SystemSettingsSection = "connection" | "risk" | "ops" | "mcp";

export interface WorkspaceVersion {
  contract: string;
  build_id: string;
  current_build_id: string;
  restart_required: boolean;
  ui: string;
  observed_at: string;
}

export interface SystemSettingsSnapshot {
  checking: boolean;
  hasChecked?: boolean;
  online: boolean;
  researchVer: ResearchVersion | null;
  workspaceVer: WorkspaceVersion | null;
  portfolioHealth: OptionalApiResult<PortfolioHealthResponse> | null;
  portfolioStrategies: PortfolioStrategiesResponse | null;
  portfolioInstances: InstancesResponse | null;
  extensions: PortfolioExtensionsResponse | null;
  demoBot: DemoBotOverviewDTO | null;
  opsStatus: OptionalApiResult<OpsStatusResponse> | null;
  intelStatus: OptionalApiResult<IntelV2StatusResponse> | null;
  refresh: (notify?: boolean) => Promise<void>;
}

export function useSystemSettingsData(enabled = true): SystemSettingsSnapshot {
  const [checking, setChecking] = useState(enabled);
  const [hasChecked, setHasChecked] = useState(false);
  const [online, setOnline] = useState(false);
  const [researchVer, setResearchVer] = useState<ResearchVersion | null>(null);
  const [workspaceVer, setWorkspaceVer] = useState<WorkspaceVersion | null>(null);
  const [portfolioHealth, setPortfolioHealth] = useState<OptionalApiResult<PortfolioHealthResponse> | null>(null);
  const [portfolioStrategies, setPortfolioStrategies] = useState<PortfolioStrategiesResponse | null>(null);
  const [portfolioInstances, setPortfolioInstances] = useState<InstancesResponse | null>(null);
  const [extensions, setExtensions] = useState<PortfolioExtensionsResponse | null>(null);
  const [demoBot, setDemoBot] = useState<DemoBotOverviewDTO | null>(null);
  const [opsStatus, setOpsStatus] = useState<OptionalApiResult<OpsStatusResponse> | null>(null);
  const [intelStatus, setIntelStatus] = useState<OptionalApiResult<IntelV2StatusResponse> | null>(null);

  const refresh = useCallback(async (notify = false) => {
    setChecking(true);
    try {
      const [verRes, wsRes, healthRes, stratRes, instRes, extRes, demoRes, opsRes, intelRes] =
        await Promise.allSettled([
          researchApi.getVersion(),
          fetch("/api/workspace/version", { headers: { Accept: "application/json" } }).then((r) =>
            r.ok ? (r.json() as Promise<WorkspaceVersion>) : null
          ),
          fetchPortfolioHealth(),
          corePortfolioApi.strategies(),
          instancesApi.list(),
          corePortfolioApi.extensions(),
          fetchDemoBotOverview(),
          fetchOpsStatus(),
          fetchIntelV2Status(),
        ]);

      const ver = verRes.status === "fulfilled" ? verRes.value : null;
      const ws = wsRes.status === "fulfilled" ? wsRes.value : null;
      const isUp = Boolean(ver || ws);

      setResearchVer(ver);
      setWorkspaceVer(ws);
      setOnline(isUp);
      setPortfolioHealth(healthRes.status === "fulfilled" ? healthRes.value : null);
      setPortfolioStrategies(stratRes.status === "fulfilled" ? stratRes.value : null);
      setPortfolioInstances(instRes.status === "fulfilled" ? instRes.value : null);
      setExtensions(extRes.status === "fulfilled" ? extRes.value : null);
      setDemoBot(demoRes.status === "fulfilled" && demoRes.value.ok ? demoRes.value.data : null);
      setOpsStatus(opsRes.status === "fulfilled" ? opsRes.value : null);
      setIntelStatus(intelRes.status === "fulfilled" ? intelRes.value : null);

      if (notify) {
        if (isUp) toast.success("本機後端與環境狀態已同步");
        else toast.error(`連不到本機後端服務（${serviceHost()}）`);
      }
    } finally {
      setHasChecked(true);
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;
    void refresh(false);
  }, [enabled, refresh]);

  return {
    checking,
    hasChecked,
    online,
    researchVer,
    workspaceVer,
    portfolioHealth,
    portfolioStrategies,
    portfolioInstances,
    extensions,
    demoBot,
    opsStatus,
    intelStatus,
    refresh,
  };
}

function StatusBadge({
  tone,
  label,
}: {
  tone: "ok" | "warn" | "bad" | "muted";
  label: string;
}) {
  const styles: Record<typeof tone, { bg: string; color: string }> = {
    ok: { bg: "var(--ok-soft)", color: "var(--ok)" },
    warn: { bg: "rgba(224,168,75,0.14)", color: "var(--v2-warn)" },
    bad: { bg: "var(--bad-soft)", color: "var(--bad)" },
    muted: { bg: "rgba(255,255,255,0.06)", color: "var(--v2-muted)" },
  };
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-t1 font-medium shrink-0"
      style={{ background: styles[tone].bg, color: styles[tone].color }}
    >
      <span className="size-1.5 rounded-full" style={{ background: styles[tone].color }} />
      <span>{label}</span>
    </span>
  );
}

function MetricRow({
  label,
  value,
  hint,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
}) {
  return (
    <div
      className="flex flex-col gap-1 py-2.5 text-t2 sm:flex-row sm:items-start sm:justify-between sm:gap-4"
      style={{ borderBottom: "1px solid var(--v2-border)" }}
    >
      <div className="min-w-0">
        <div className="text-foreground/85">{label}</div>
        {hint && <div className="mt-0.5 text-t1 text-muted-foreground leading-relaxed">{hint}</div>}
      </div>
      <div className="v2-num min-w-0 break-words font-medium text-foreground sm:max-w-[60%] sm:shrink-0 sm:text-right">
        {value}
      </div>
    </div>
  );
}

function SectionHead({
  icon: Icon,
  title,
  right,
}: {
  icon: typeof Server;
  title: string;
  right?: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-2 pb-2">
      <div className="flex items-center gap-2 min-w-0">
        <Icon className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
        <h3 className="text-t3 font-semibold text-foreground truncate">{title}</h3>
      </div>
      {right}
    </div>
  );
}

function ageText(ageS: number | null | undefined): string {
  if (ageS === null || ageS === undefined || !Number.isFinite(ageS)) return "—";
  if (ageS < 60) return `${ageS} 秒前`;
  if (ageS < 3600) return `${Math.floor(ageS / 60)} 分鐘前`;
  return `${(ageS / 3600).toFixed(1)} 小時前`;
}

function ownerAlertStatusLabel(status: string): { label: string; tone: "ok" | "warn" | "muted" } {
  switch (status) {
    case "ready":
      return { label: "OmniKeep 已就緒", tone: "ok" };
    case "not_configured":
      return { label: "未設定外部推播", tone: "muted" };
    case "config_unreadable":
      return { label: "設定檔無法解析", tone: "warn" };
    case "omnikeep_not_found":
      return { label: "找不到 OmniKeep 目錄", tone: "warn" };
    case "omnikeep_python_not_found":
      return { label: "找不到 OmniKeep Python", tone: "warn" };
    default:
      return { label: status, tone: "muted" };
  }
}

const NOTIFICATION_BADGE_SCOPE_OPTIONS: ReadonlyArray<{
  id: V2NotificationBadgeScope;
  title: string;
  tag?: string;
  desc: string;
}> = [
  {
    id: "critical",
    title: "僅致命告警",
    tag: "預設",
    desc: "僅於 Kill-Switch、極端日損鎖定、斷線或停損未確認顯示紅底數字；一般警告改為琥珀小點。",
  },
  {
    id: "alerts",
    title: "全部系統告警",
    desc: "致命故障與排程、看門狗、調倉警告一併計入頂欄紅底數字徽章。",
  },
  {
    id: "all",
    title: "告警＋市場異動",
    desc: "系統告警加上情報引擎開啟中的市場異動卡數，全部顯示為頂欄紅底數字。",
  },
];

/**
 * 設定中心「環境與系統總管」四大真實後端分頁內容（置中視窗與 /settings 全頁共用）：
 * - connection：本機服務、資料源與 OKX 模擬盤環境就緒度
 * - risk：四大策略組合 vs 單幣 Bot 風控基準對照（唯讀總覽，不取代策略／風控頁操作）
 * - ops：頂欄通知數字徽章規則、排程器、SoakGuard 日結守護、單幣 Guardian、情報掃描器與推播通道
 * - mcp：AI Agent stdio MCP 設定片段、strategies/ 目錄與核准鏈狀態
 */
export function SystemSettingsContent({
  section = "connection",
  snapshot,
  onNavigateAway,
}: {
  section?: SystemSettingsSection;
  snapshot?: SystemSettingsSnapshot;
  onNavigateAway?: () => void;
}) {
  const internalSnapshot = useSystemSettingsData(!snapshot);
  const data = snapshot ?? internalSnapshot;
  const { navigate } = useRouter();
  const setPendingStrategyTab = useV2WorkspaceStore((s) => s.setPendingStrategyTab);
  const notificationBadgeScope = useV2WorkspaceStore((s) => s.notificationBadgeScope);
  const setNotificationBadgeScope = useV2WorkspaceStore((s) => s.setNotificationBadgeScope);
  const defaultLimits = useCatStore((s) => s.killSwitch?.default_limits ?? null);
  const killSwitch = useCatStore((s) => s.killSwitch);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const goTo = (to: string) => {
    onNavigateAway?.();
    navigate(to);
  };

  const copyText = async (key: string, text: string, successMsg: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      toast.success(successMsg);
      window.setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 1600);
    } catch {
      toast.error("剪貼簿寫入失敗，請手動選取複製");
    }
  };

  /* ==================== 1. 連線與環境 ==================== */
  if (section === "connection") {
    const health = data.portfolioHealth?.status === "ok" ? data.portfolioHealth.data : null;
    const envs = data.extensions?.environments ?? [];
    const syncLabel = !data.hasChecked && data.checking
      ? "正在檢測本機服務連線與版本…"
      : backendSyncText(data.online, data.researchVer, data.workspaceVer);
    const needsRestart = Boolean(data.researchVer?.restart_required || data.workspaceVer?.restart_required);
    const isPendingInit = !data.hasChecked && data.checking;

    return (
      <div className="space-y-6">
        <section>
          <SectionHead
            icon={Server}
            title="本機服務與版本同步"
            right={
              <StatusBadge
                tone={isPendingInit ? "muted" : data.online ? (needsRestart ? "warn" : "ok") : "bad"}
                label={isPendingInit ? "檢測中…" : data.online ? (needsRestart ? "已連線 · 待重啟" : "已連線") : "未連線"}
              />
            }
          />
          <div className="divide-y divide-transparent">
            <MetricRow
              label="服務端點與架構"
              value={`${serviceHost()} · Python / SQLite WAL`}
              hint="僅監聽本機迴路，不對外網公開"
            />
            <MetricRow
              label="執行中 Build ID"
              value={data.online && data.researchVer?.build_id ? data.researchVer.build_id.slice(0, 14) : "—"}
              hint={syncLabel}
            />
            <MetricRow
              label="研究引擎與介面契約"
              value={
                isPendingInit
                  ? "檢測中…"
                  : data.online
                  ? `${data.researchVer?.mode ?? "—"} · ${data.workspaceVer?.contract ?? "—"}`
                  : "未連線"
              }
            />
            <MetricRow
              label="開箱歷史資料源"
              value={
                health
                  ? `${health.data_source_label}（${health.days_available} 日）`
                  : data.portfolioHealth?.status === "not_mounted"
                  ? "未掛載組合健康端點"
                  : "讀取中或未就緒"
              }
              hint={health ? `版本 v${health.version} · 專業模組${health.pro_modules_loaded ? "已載入" : "未載入"}` : undefined}
            />
          </div>
        </section>

        <section>
          <SectionHead
            icon={KeyRound}
            title="交易環境與金鑰隔離狀態"
            right={
              <button
                type="button"
                onClick={() => goTo("/demo-bot")}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-t1 font-medium transition-colors hover:bg-white/[0.06] cursor-pointer"
                style={{ color: "var(--v2-accent)" }}
              >
                <span>前往 OKX 模擬盤操作預檢</span>
                <ArrowUpRight className="size-3.5" />
              </button>
            }
          />
          <p className="pb-2 text-t2 text-muted-foreground">Builder Code 揭露：{BUILDER_CODE_NOTICE}</p>
          <div className="pb-3 space-y-0.5 text-t2 text-muted-foreground">
            {RISK_DISCLOSURE_LINES.map((line) => (
              <p key={line}>{line}</p>
            ))}
            <a href={RISK_DISCLOSURE_URL} target="_blank" rel="noreferrer" className="text-primary underline underline-offset-2">
              完整風險說明（docs/risk-disclosure.md）
            </a>
          </div>
          {envs.length === 0 ? (
            <p className="py-3 text-t2 text-muted-foreground">
              {data.checking ? "正在檢測本機環境與金鑰檔…" : "尚未取得環境就緒度（確認本機服務正在執行）"}
            </p>
          ) : (
            <div className="space-y-2.5">
              {envs.map((env) => {
                const badge =
                  env.status === "active"
                    ? { tone: "ok" as const, label: "啟用中" }
                    : env.status === "ready"
                    ? { tone: "ok" as const, label: "金鑰就緒" }
                    : env.status === "needs_key"
                    ? { tone: "warn" as const, label: "尚未設定金鑰" }
                    : { tone: "bad" as const, label: "程式層硬鎖" };
                return (
                  <div
                    key={env.id}
                    className="rounded-lg p-3 space-y-1"
                    style={{ background: "rgba(255,255,255,0.02)", border: "1px solid var(--v2-border)" }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-t2 font-semibold text-foreground">{env.name}</span>
                      <StatusBadge tone={badge.tone} label={badge.label} />
                    </div>
                    <p className="text-t1 text-muted-foreground leading-relaxed">
                      {env.summary || env.disabled_reason}
                    </p>
                  </div>
                );
              })}
            </div>
          )}
          <p className="mt-2.5 text-t1 text-muted-foreground">
            到「帳戶總覽 → OKX 模擬 → 連線與對帳」填寫模擬金鑰。預設只留在本機服務記憶體，重啟後重填。實盤下單維持程式層硬鎖。
          </p>
        </section>
      </div>
    );
  }

  /* ==================== 2. 風控基準（唯讀總覽） ==================== */
  if (section === "risk") {
    const pfCfg = data.portfolioStrategies?.config ?? null;
    const pfInst = data.portfolioInstances;
    const presetMeta = data.portfolioStrategies?.presets.find((p) => p.id === pfCfg?.preset_id) ?? null;
    const ksEngaged = Boolean(pfInst?.kill_switch_engaged || killSwitch?.engaged);
    const disasterLatched = Boolean(pfInst?.disaster_latched);

    return (
      <div className="space-y-6">
        <section>
          <SectionHead
            icon={ShieldCheck}
            title="四大策略組合風控口徑（OKX 模擬盤主力）"
            right={
              <div className="flex items-center gap-2">
                <StatusBadge
                  tone={ksEngaged || disasterLatched ? "bad" : "ok"}
                  label={ksEngaged ? "Kill-Switch 鎖定" : disasterLatched ? "極端日損鎖定" : "正常運行"}
                />
              </div>
            }
          />
          {pfCfg ? (
            <div>
              <MetricRow
                label="目前組合檔位"
                value={presetMeta ? presetMeta.label : pfCfg.preset_id}
                hint="欲調整各策略獨立啟停、資金配比或倍率，請至「策略中心」操作"
              />
              <MetricRow
                label="保證金模式與交易所槓桿"
                value={`${pfCfg.td_mode === "cross" ? "全倉 (cross)" : "逐倉 (isolated)"} · ${pfCfg.contract_leverage}x`}
                hint={`OKX acctLv=${pfCfg.acct_lv}（單幣種全倉 USDT 活水池）`}
              />
              <MetricRow
                label="方向三核策略倍率 / 單幣淨名目上限"
                value={`${pfCfg.directional_multiplier}x · 單幣 ${pfCfg.single_coin_dir_cap_pct}%`}
                hint={`收租現貨目標占比 ${pfCfg.carry_spot_pct}% · 備用金 ${pfCfg.reserve_pct}%`}
              />
              <MetricRow
                label="分層日損防線（停新增 / 全平）"
                value={
                  pfCfg.hard_daily_loss_pct
                    ? `-${pfCfg.disaster_daily_loss_pct}% / -${pfCfg.hard_daily_loss_pct}%`
                    : `-${pfCfg.disaster_daily_loss_pct}%`
                }
                hint="達停新增線後告警並暫停新開倉；達硬日損線時只減倉全平並觸發 Kill-Switch；須本人人工解除"
              />
              <MetricRow
                label="壓測最低保證金率 / 再平衡緩衝帶"
                value={`>= ${pfCfg.min_stress_mgn_ratio}x · 緩衝 ${(Number(pfCfg.rebalance_buffer_pct) * 100).toFixed(0)}%`}
              />
            </div>
          ) : (
            <p className="py-3 text-t2 text-muted-foreground">
              {data.checking ? "正在讀取四大策略組合風控配置…" : "未取得組合配置（請確認後端 /api/portfolio/strategies 可用）"}
            </p>
          )}
        </section>

        <section>
          <SectionHead
            icon={Lock}
            title="單幣 Bot / 本機模擬 v1 風控基準（獨立口徑）"
            right={<StatusBadge tone="muted" label="單合約 Supervisor" />}
          />
          <div>
            <MetricRow
              label="帳戶有效槓桿上限 / 單幣占比"
              value={
                defaultLimits
                  ? `${formatDecimal(defaultLimits.leverage, { digits: 1, suffix: "x" })} · ${formatRatioPct(defaultLimits.symbol_share, { sign: false })}`
                  : "未連線"
              }
              hint="僅套用於單幣 Bot（demo_bot）與本機合成模擬（local-sim），與上方四大策略組合獨立"
            />
            <MetricRow
              label="R1 台北 00:00 日損鎖存門檻"
              value={
                defaultLimits
                  ? `Soft ${formatRatioPct(defaultLimits.soft_loss, { sign: false })} / Hard ${formatRatioPct(defaultLimits.hard_loss, { sign: false })}`
                  : "未連線"
              }
              hint="Soft 禁增倉；Hard 自動清倉並寫入共用 Kill-Switch 總開關"
            />
            <MetricRow
              label="實盤下單保護"
              value="程式層硬鎖（未授權）"
              hint="所有下單與撤單強制帶模擬盤標記，未授權前拒絕實盤請求"
            />
          </div>

          <div className="mt-4 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => goTo("/risk")}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-t2 font-medium transition-colors hover:bg-white/[0.06] cursor-pointer"
              style={{ border: "1px solid var(--v2-border-strong)", color: "var(--v2-fg)" }}
            >
              <ShieldAlert className="size-3.5" style={{ color: "var(--v2-accent)" }} />
              <span>前往帳戶風控系統（Kill-Switch／解鎖／全平）</span>
              <ArrowUpRight className="size-3.5 text-muted-foreground" />
            </button>
            <button
              type="button"
              onClick={() => {
                setPendingStrategyTab("catalog");
                goTo("/strategies");
              }}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-t2 font-medium transition-colors hover:bg-white/[0.06] cursor-pointer"
              style={{ border: "1px solid var(--v2-border)", color: "var(--v2-muted)" }}
            >
              <span>前往策略中心管理獨立策略</span>
              <ArrowUpRight className="size-3.5" />
            </button>
          </div>
        </section>
      </div>
    );
  }

  /* ==================== 3. 排程、守護與通知 ==================== */
  if (section === "ops") {
    const sched = data.portfolioInstances?.scheduler ?? null;
    const opsOk = data.opsStatus?.status === "ok" ? data.opsStatus.data : null;
    const opsNotMounted = data.opsStatus?.status === "not_mounted";
    const intelOk = data.intelStatus?.status === "ok" ? data.intelStatus.data : null;
    const intelNotMounted = data.intelStatus?.status === "not_mounted";
    const soak = opsOk?.soak_guard ?? null;
    const alertInfo = opsOk?.owner_alert ?? null;
    const demoWatch = data.demoBot?.watch ?? null;
    const nowMs = Date.now();

    return (
      <div className="space-y-6">
        <section>
          <SectionHead
            icon={Bell}
            title="頂欄通知數字徽章"
            right={
              <div className="inline-flex items-center gap-2 shrink-0">
                <span className="text-t1 text-muted-foreground">樣式</span>
                <span
                  aria-hidden="true"
                  className="relative inline-grid size-7 place-items-center rounded-[8px] text-muted-foreground"
                  style={{ background: "rgba(255,255,255,0.03)", border: "1px solid var(--v2-border)" }}
                >
                  <Bell className="size-4" strokeWidth={1.75} />
                  <span
                    className="v2-num absolute -top-0.5 -right-0.5 flex h-[14px] min-w-[14px] items-center justify-center rounded-full px-[3.5px] font-bold leading-none"
                    style={{
                      fontSize: "9px",
                      background: "var(--bad)",
                      color: "#ffffff",
                      boxShadow: "0 0 0 1.5px var(--v2-popover)",
                    }}
                  >
                    9
                  </span>
                </span>
              </div>
            }
          />
          <p className="mb-3 text-t1 text-muted-foreground leading-relaxed">
            選擇右上角通知鈴鐺何時顯示紅底白字數字徽章；變更後立即生效並保存於本機瀏覽器。
          </p>
          <div
            role="radiogroup"
            aria-label="頂欄通知數字徽章顯示範圍"
            data-testid="notif-badge-scope-group"
            className="grid grid-cols-1 gap-2 sm:grid-cols-3"
          >
            {NOTIFICATION_BADGE_SCOPE_OPTIONS.map((opt) => {
              const active = notificationBadgeScope === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  data-badge-scope-option={opt.id}
                  onClick={() => setNotificationBadgeScope(opt.id)}
                  className="flex flex-col items-start gap-1.5 rounded-[10px] p-3 text-left transition-colors cursor-pointer"
                  style={{
                    background: active ? "rgba(255, 255, 255, 0.065)" : "rgba(255, 255, 255, 0.02)",
                    border: active ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                  }}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span
                        className="text-t2 font-semibold truncate"
                        style={{ color: active ? "var(--v2-fg)" : "var(--v2-muted)" }}
                      >
                        {opt.title}
                      </span>
                      {opt.tag && (
                        <span
                          className="rounded px-1.5 py-0.5 text-t1 font-medium shrink-0"
                          style={{
                            background: "var(--v2-accent-soft)",
                            color: "var(--v2-accent)",
                          }}
                        >
                          {opt.tag}
                        </span>
                      )}
                    </div>
                    <span
                      className="grid size-4 shrink-0 place-items-center rounded-full"
                      style={{
                        background: active ? "var(--v2-accent)" : "transparent",
                        border: active ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border-strong)",
                        color: "var(--v2-accent-ink)",
                      }}
                    >
                      {active && <Check className="size-2.5" strokeWidth={3} />}
                    </span>
                  </div>
                  <p className="text-t1 text-muted-foreground leading-relaxed">{opt.desc}</p>
                </button>
              );
            })}
          </div>
        </section>

        <section>
          <SectionHead
            icon={Timer}
            title="策略自動排程與看門狗守護"
            right={
              opsNotMounted ? (
                <StatusBadge tone="muted" label="待重啟 :8770 啟用完整守護檢視" />
              ) : soak?.dev_pause.active ? (
                <StatusBadge tone="warn" label="維護暫停中" />
              ) : soak?.last_check.available && !soak.last_check.stale && soak.attestations.chain_ok ? (
                <StatusBadge tone="ok" label="守護正常" />
              ) : null
            }
          />
          <div>
            <MetricRow
              label="四大策略每日調倉排程"
              value={
                sched
                  ? sched.thread_alive
                    ? `台北 ${sched.daily_run_time_taipei} · ${formatUntil(sched.next_run_at, nowMs)}`
                    : "排程待命（執行緒未啟動）"
                  : "未取得"
              }
              hint={
                sched?.last_result?.ts
                  ? `上次執行：${formatDateTime(Date.parse(sched.last_result.ts))}${sched.last_auto_run_day ? `（${sched.last_auto_run_day}）` : ""}`
                  : sched?.last_auto_run_day
                  ? `最近執行日：${sched.last_auto_run_day}`
                  : undefined
              }
            />

            {opsOk ? (
              <>
                <MetricRow
                  label="組合 10 分鐘看門狗（SoakGuard）"
                  value={
                    soak?.last_check.available
                      ? `第 ${soak.last_check.soak_day ?? "—"} 天 · 連穩 ${soak.last_check.clean_streak_days ?? 0} 天 · ${soak.last_check.invariants_passed ?? "—"}/${soak.last_check.invariants_total ?? "—"}`
                      : "尚未執行"
                  }
                  hint={
                    soak?.last_check.available
                      ? `最後巡檢 ${ageText(soak.last_check.age_s)}${soak.last_check.stale ? "（已逾時）" : ""} · 狀態 ${soak.last_check.status}`
                      : "Windows 排程 CatOS-Portfolio-SoakGuard-10m"
                  }
                />
                <MetricRow
                  label="日結憑證雜湊鏈（soak_attestations）"
                  value={
                    soak?.attestations.chain_ok
                      ? `通過 · ${soak.attestations.rows} 筆（最新 ${soak.attestations.latest_day}）`
                      : soak?.attestations.exists
                      ? `異常（${soak.attestations.errors[0] ?? "校驗失敗"}）`
                      : "尚無日結憑證"
                  }
                />
                <MetricRow
                  label="開發維護暫停鎖（dev-pause.lock）"
                  value={
                    soak?.dev_pause.active
                      ? `暫停至 ${formatDateTime(Date.parse(soak.dev_pause.until_utc ?? ""))}`
                      : "未啟用（看門狗自動巡檢中）"
                  }
                />
              </>
            ) : (
              <MetricRow
                label="組合 10 分鐘看門狗與日結鏈"
                value={opsNotMounted ? "程式已就緒（待重啟 :8770 生效）" : "無法讀取"}
                hint="重啟本機服務後自動顯示 /api/workspace/ops-status 實時日結與看門狗指標"
              />
            )}

            <MetricRow
              label="單幣 Bot 存活監看（Guardian / Autostart）"
              value={
                demoWatch
                  ? `${demoWatch.guardian.stale ? "已逾時" : demoWatch.guardian.verdict ?? "正常"} · 自動接續${demoWatch.autostart.disabled ? "停用" : "啟用"}`
                  : "尚無紀錄"
              }
              hint={
                demoWatch?.guardian.findings?.length
                  ? `發現 ${demoWatch.guardian.findings.length} 項提醒`
                  : "每 5 分鐘監看單幣 Bot 心跳與保底停損"
              }
            />

            <MetricRow
              label="情報引擎掃描器（IntelRadar-Scan-5m）"
              value={
                intelOk?.last_scan
                  ? `${intelOk.last_scan.universe_n} 檔 · ${ageText(intelOk.last_scan.age_s)}`
                  : opsOk?.intel_scanner.available && opsOk.intel_scanner.last_scan_ts_ms
                  ? `${opsOk.intel_scanner.universe_n ?? "—"} 檔 · ${ageText(opsOk.intel_scanner.age_s)} · 開啟異動卡 ${opsOk.intel_scanner.open_cards_count}`
                  : intelNotMounted
                  ? "路由待重啟 :8770 生效"
                  : "尚未有掃描紀錄"
              }
              hint="獨立程序寫入 data/intel_radar.sqlite3，與交易帳本零共用鎖"
            />
          </div>
        </section>

        <section>
          <SectionHead
            icon={BellRing}
            title="手機與本機推播通道"
            right={
              alertInfo ? (
                <StatusBadge
                  tone={ownerAlertStatusLabel(alertInfo.status).tone}
                  label={ownerAlertStatusLabel(alertInfo.status).label}
                />
              ) : null
            }
          />
          <div>
            <MetricRow
              label="OmniKeep 手機推播（Telegram / Web Push）"
              value={
                alertInfo
                  ? ownerAlertStatusLabel(alertInfo.status).label
                  : opsNotMounted
                  ? "待重啟 :8770 檢視"
                  : "無法讀取"
              }
              hint="透過 ~/.catos/owner-alert.json 呼叫 OmniKeep 子行程發送；CatOS 絕不讀取 OmniKeep 金鑰"
            />
            <MetricRow
              label="本機 Windows 桌面通知（Toast）"
              value={
                alertInfo
                  ? alertInfo.windows_toast_available
                    ? "可用（登入桌面時顯示）"
                    : "非 Windows 平台"
                  : "依主機環境自動啟用"
              }
            />
          </div>
        </section>
      </div>
    );
  }

  /* ==================== 4. AI Agent / MCP ==================== */
  const mcp = data.extensions?.agent_mcp ?? null;
  const folderStrategies = data.extensions?.folder_strategies ?? [];
  const chainOk = data.extensions?.approval_chain_ok;

  return (
    <div className="space-y-6">
      <section>
        <SectionHead
          icon={Cpu}
          title="AI Agent stdio MCP 接入（Claude Code / Codex / Antigravity）"
          right={
            chainOk !== undefined ? (
              <StatusBadge
                tone={chainOk ? "ok" : "bad"}
                label={chainOk ? "核准雜湊鏈完整" : "核准鏈異常"}
              />
            ) : null
          }
        />

        {!mcp ? (
          <p className="py-3 text-t2 text-muted-foreground">
            {data.checking ? "正在讀取後端 MCP 設定資訊…" : "尚未取得 MCP 資訊（請確認 8770 後端運行中）"}
          </p>
        ) : (
          <div className="space-y-3">
            <div>
              <MetricRow
                label="策略開發目錄"
                value={<span className="break-all">{mcp.strategies_dir}</span>}
                hint="Agent 將策略寫進 strategies/<id>/ 後即可免重啟進行回測與滾動驗證"
              />
              <MetricRow
                label="MCP 啟動指令"
                value={mcp.stdio_command}
              />
              {mcp.verify_cli_command && (
                <MetricRow
                  label="本機驗證指令（CLI）"
                  value={<span className="break-all">{mcp.verify_cli_command}</span>}
                />
              )}
              <MetricRow
                label="核准閘門狀態"
                value={mcp.approval_gate_status === "operator_ui_enabled" ? "介面＋CLI 雙軌核准啟用" : mcp.approval_gate_status}
                hint={mcp.approval_gate_note}
              />
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-t2 font-medium text-foreground">MCP 伺服器設定片段（直接貼入 Agent 設定）</span>
                <button
                  type="button"
                  onClick={() => void copyText("mcp_json", mcp.mcp_config_snippet, "已複製 MCP JSON 設定")}
                  className="inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-t1 font-medium transition-colors hover:bg-white/[0.08] cursor-pointer"
                  style={{ border: "1px solid var(--v2-border-strong)", color: "var(--v2-accent)" }}
                >
                  {copiedKey === "mcp_json" ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                  <span>{copiedKey === "mcp_json" ? "已複製" : "複製 JSON"}</span>
                </button>
              </div>
              <pre
                className="v2-num overflow-x-auto rounded-lg p-3 text-t1 leading-relaxed text-foreground/90"
                style={{ background: "rgba(0,0,0,0.35)", border: "1px solid var(--v2-border)" }}
              >
                {mcp.mcp_config_snippet}
              </pre>
            </div>
          </div>
        )}
      </section>

      <FolderStrategyApprovalSection
        folderStrategies={folderStrategies}
        onRefresh={() => data.refresh(false)}
        onOpenSingleBotCenter={() => {
          setPendingStrategyTab("catalog");
          goTo("/strategies");
        }}
      />
    </div>
  );
}

/**
 * 組合／影子跟跑（CatOS Lite）資料夾策略核准區塊（獨立核准帳本 outputs/core-portfolio/strategy-approvals/approvals.jsonl）。
 * 單幣 Bot 部署核准仍走策略中心（outputs/strategy-approvals/approvals.jsonl），兩者分開標示避免混淆。
 */
function FolderStrategyApprovalSection({
  folderStrategies,
  onRefresh,
  onOpenSingleBotCenter,
}: {
  folderStrategies: FolderStrategyItem[];
  onRefresh: () => Promise<void>;
  onOpenSingleBotCenter: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [verifyMap, setVerifyMap] = useState<Record<string, StrategyVerifyResponse>>({});
  const [approveModal, setApproveModal] = useState<FolderStrategyItem | null>(null);
  const [approveConfirm, setApproveConfirm] = useState("");
  const [approveNote, setApproveNote] = useState("");
  const [revokeModal, setRevokeModal] = useState<FolderStrategyItem | null>(null);
  const [revokeConfirm, setRevokeConfirm] = useState("");

  useEffect(() => {
    const activeKeys = new Set(
      folderStrategies
        .map((fs) => folderVerifyCacheKey(fs.folder, fs.source_sha256, fs.manifest_sha256))
        .filter(Boolean),
    );
    setVerifyMap((prev) => {
      const entries = Object.entries(prev);
      if (entries.every(([k]) => activeKeys.has(k))) {
        return prev;
      }
      const next: Record<string, StrategyVerifyResponse> = {};
      for (const [k, v] of entries) {
        if (activeKeys.has(k)) {
          next[k] = v;
        }
      }
      return next;
    });
  }, [folderStrategies]);

  const handleVerify = async (folder: string) => {
    setBusy(true);
    try {
      const res = await corePortfolioApi.verifyFolderStrategy(folder);
      const cacheKey = folderVerifyCacheKey(folder, res.source_sha256, res.manifest_sha256);
      setVerifyMap((prev) => {
        const cleaned = pruneFolderVerifyCache(prev, folder);
        return cacheKey ? { ...cleaned, [cacheKey]: res } : cleaned;
      });
      if (res.verifiable) {
        toast.success(`${folder} 通過隔離子行程重啟一致性檢查（比對 ${res.bars_compared} 根，0 偏差）`);
      } else {
        toast.error(`${folder} 驗證未通過：${res.issues.join("；") || "請檢查策略狀態"}`);
      }
      await onRefresh();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "策略驗證失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmApprove = async () => {
    if (!approveModal) return;
    const targetFolder = approveModal.folder;
    setBusy(true);
    try {
      const res = await corePortfolioApi.approveFolderStrategy(
        targetFolder,
        approveConfirm,
        approveNote,
        approveModal.source_sha256,
        approveModal.manifest_sha256,
      );
      setApproveModal(null);
      setApproveConfirm("");
      setApproveNote("");
      if (res.scan_warning) {
        toast.warning(res.scan_warning);
      } else {
        toast.success("已完成組合／影子跟跑資料夾策略本人核准");
      }
      await onRefresh();
    } catch (err) {
      const status = (err as { status?: number })?.status;
      if (status === 409) {
        setVerifyMap((prev) => pruneFolderVerifyCache(prev, targetFolder));
        setApproveModal(null);
        setApproveConfirm("");
        setApproveNote("");
        await onRefresh();
        toast.error(
          err instanceof Error
            ? err.message
            : "策略檔案內容已變動，已重新整理清單，請重看最新雜湊與原始碼後再核准",
        );
      } else {
        toast.error(err instanceof Error ? err.message : "核准失敗");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmRevoke = async () => {
    if (!revokeModal) return;
    const targetFolder = revokeModal.folder;
    setBusy(true);
    try {
      const res = await corePortfolioApi.revokeFolderStrategy(revokeModal.approval_id, revokeConfirm);
      setVerifyMap((prev) => pruneFolderVerifyCache(prev, targetFolder));
      setRevokeModal(null);
      setRevokeConfirm("");
      if (res.scan_warning) {
        toast.warning(res.scan_warning);
      } else {
        toast.success("已撤銷該筆組合／影子跟跑資料夾策略核准");
      }
      await onRefresh();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "撤銷失敗");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <SectionHead
        icon={FolderCode}
        title={`strategies/ 資料夾策略（${folderStrategies.length} 個 · 組合／影子跟跑核准）`}
        right={
          <button
            type="button"
            onClick={onOpenSingleBotCenter}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-t1 font-medium transition-colors hover:bg-white/[0.06] cursor-pointer"
            style={{ color: "var(--v2-accent)" }}
          >
            <span>單幣 Bot 核准請去策略中心</span>
            <ArrowUpRight className="size-3.5" />
          </button>
        }
      />
      <p className="mb-2.5 text-t1 text-muted-foreground leading-relaxed">
        此處核准專供「組合／影子跟跑」使用（寫入組合核准雜湊鏈）；與策略中心的「單幣 Bot」核准帳本分開管理。
        第三方資料夾策略在獨立 Python 子行程執行（非作業系統層級沙盒），核准前請先人工檢視原始碼並比對雜湊。
      </p>
      {folderStrategies.length === 0 ? (
        <p className="py-2 text-t2 text-muted-foreground">尚未掃描到資料夾策略。</p>
      ) : (
        <div className="space-y-2">
          {folderStrategies.map((fs) => {
            const approved = Boolean(fs.approved) && !fs.hash_changed;
            const verKey = folderVerifyCacheKey(fs.folder, fs.source_sha256, fs.manifest_sha256);
            const vr = verKey ? verifyMap[verKey] : undefined;
            const hasFullHashes = fs.source_sha256.length === 64 && fs.manifest_sha256.length === 64;
            return (
              <div
                key={fs.folder}
                className="flex flex-wrap items-center justify-between gap-2.5 rounded-lg px-3 py-2.5 text-t2"
                style={{ background: "rgba(255,255,255,0.02)", border: "1px solid var(--v2-border)" }}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-medium text-foreground truncate">{fs.strategy_id || fs.folder}</span>
                    <StatusBadge
                      tone={fs.hash_changed ? "warn" : approved ? "ok" : "muted"}
                      label={fs.hash_changed ? "雜湊已變動" : approved ? "已核准（組合）" : "未核准（僅研究）"}
                    />
                  </div>
                  <div className="v2-num text-t1 text-muted-foreground truncate mt-0.5">
                    {fs.folder} · {fs.version ? (fs.version.startsWith("v") ? fs.version : `v${fs.version}`) : "—"} · py: {fs.source_sha256 ? fs.source_sha256.slice(0, 12) : "—"} · json: {fs.manifest_sha256 ? fs.manifest_sha256.slice(0, 12) : "—"}
                  </div>
                  <div className="text-t1 text-muted-foreground mt-0.5 break-words">
                    {vr
                      ? vr.verifiable
                        ? `最近驗證通過：比對 ${vr.bars_compared} 根，0 偏差`
                        : `最近驗證未過：${vr.issues.join("；")}`
                      : fs.status_note}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleVerify(fs.folder)}
                    className="rounded-md px-2.5 py-1 text-t1 font-medium text-foreground/90 transition-colors hover:bg-white/[0.08] disabled:opacity-40 cursor-pointer"
                    style={{ border: "1px solid var(--v2-border-strong)" }}
                  >
                    驗證一致性
                  </button>
                  {approved ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        setRevokeModal(fs);
                        setRevokeConfirm("");
                      }}
                      className="rounded-md px-2.5 py-1 text-t1 font-medium text-rose-300 transition-colors hover:bg-rose-500/15 disabled:opacity-40 cursor-pointer"
                      style={{ border: "1px solid rgba(244,63,94,0.35)" }}
                    >
                      撤銷核准
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={busy || !fs.static_ok || !hasFullHashes}
                      onClick={() => {
                        setApproveModal(fs);
                        setApproveConfirm("");
                        setApproveNote("");
                      }}
                      className="rounded-md px-2.5 py-1 text-t1 font-semibold text-black transition-colors disabled:opacity-40 cursor-pointer"
                      style={{ background: "var(--v2-accent)" }}
                    >
                      本人核准
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      <Dialog open={Boolean(approveModal)} onOpenChange={(o) => !o && setApproveModal(null)}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>本人核准組合／影子跟跑策略：{approveModal?.folder}</DialogTitle>
            <DialogDescription>
              本次核准嚴格綁定下方完整 64 碼 SHA-256；若磁碟檔案在檢視後已變動，後端將拒絕（HTTP 409）且不執行程式碼。
              隔離子行程不是作業系統層級沙盒，請確認已人工檢視原始碼，再輸入「核准策略」四字。
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2.5 py-2">
            <div className="rounded-lg border border-border bg-black/30 p-2.5 text-xs font-mono text-muted-foreground space-y-1">
              <div className="break-all">strategy.py: {approveModal?.source_sha256 ?? "—"}</div>
              <div className="break-all">strategy.json: {approveModal?.manifest_sha256 ?? "—"}</div>
            </div>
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
              className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm"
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
              確認核准策略
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(revokeModal)} onOpenChange={(o) => !o && setRevokeModal(null)}>
        <DialogContent onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>撤銷組合／影子跟跑策略核准：{revokeModal?.folder}</DialogTitle>
            <DialogDescription>
              請由本人輸入「撤銷核准」四字寫入組合核准雜湊鏈撤銷紀錄。
            </DialogDescription>
          </DialogHeader>
          <div className="py-2">
            <input
              type="text"
              value={revokeConfirm}
              onChange={(e) => setRevokeConfirm(e.target.value)}
              placeholder="請輸入：撤銷核准"
              className="w-full h-10 rounded-xl border border-border bg-background px-3 text-base md:text-sm font-mono"
            />
          </div>
          <DialogFooter>
            <button
              type="button"
              onClick={() => setRevokeModal(null)}
              className="h-9 rounded-xl border border-border px-3.5 text-xs text-muted-foreground cursor-pointer"
            >
              取消返回
            </button>
            <button
              type="button"
              disabled={busy || revokeConfirm.trim() !== "撤銷核准"}
              onClick={() => void handleConfirmRevoke()}
              className="h-9 rounded-xl bg-rose-500 px-4 text-xs font-semibold text-white disabled:opacity-40 cursor-pointer"
            >
              確認撤銷核准
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
