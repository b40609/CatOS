import { useState } from "react";
import { toast } from "sonner";
import {
  AlertTriangle,
  CheckCircle2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Unlock,
  XCircle,
} from "lucide-react";
import { Panel } from "@/components/catos/shell";
import { StatStrip } from "@/components/catos/stat-strip";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useInstances } from "@/components/catos/instance-widgets";
import { corePortfolioApi, type PortfolioDemoStatusResponse } from "@/adapters/core-portfolio-adapter";
import { instancesApi, isoMs } from "@/adapters/strategy-instances-adapter";
import { formatDateTime, formatDecimal, toPlotNumber } from "@/lib/format";
import { describeFlattenResult } from "@/lib/portfolio-text";
import { cn } from "@/lib/utils";

type DemoRiskAction = "flatten" | "rearm";

/**
 * OKX 模擬盤四大策略組合 · 風控狀態、連線預檢、強制同步、日損解鎖與全平
 * （將原先孤立於 /account 的真實 OKX Demo 風控與預檢操作歸位至「帳戶風控系統」）
 */
export function OkxDemoPortfolioRiskPanel() {
  const { data, error, reload } = useInstances(15000);
  const [refreshing, setRefreshing] = useState(false);
  const [preflightBusy, setPreflightBusy] = useState(false);
  const [preflight, setPreflight] = useState<PortfolioDemoStatusResponse | null>(null);
  const [confirmKind, setConfirmKind] = useState<DemoRiskAction | null>(null);
  const [confirmText, setConfirmText] = useState("");
  const [actionBusy, setActionBusy] = useState(false);

  const handleRefreshAccount = async () => {
    setRefreshing(true);
    try {
      await instancesApi.refreshAccount();
      toast.success("已同步最新 OKX 模擬盤帳戶快照");
      reload();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "同步 OKX 模擬盤帳戶失敗");
    } finally {
      setRefreshing(false);
    }
  };

  const handlePreflight = async () => {
    setPreflightBusy(true);
    try {
      const res = await corePortfolioApi.demoStatus();
      setPreflight(res);
      toast.success("已完成 OKX 模擬盤連線預檢與對帳");
      reload();
    } catch (err) {
      const payload = (err as { payload?: PortfolioDemoStatusResponse })?.payload;
      if (payload) setPreflight(payload);
      toast.error(err instanceof Error ? err.message : "OKX 模擬盤預檢失敗");
    } finally {
      setPreflightBusy(false);
    }
  };

  const expectedPhrase = confirmKind === "flatten" ? "全平模擬盤" : "解除日損鎖定";

  const handleSubmitAction = async () => {
    if (!confirmKind) return;
    setActionBusy(true);
    try {
      if (confirmKind === "flatten") {
        const outcome = describeFlattenResult((await corePortfolioApi.demoFlatten(confirmText)).flatten);
        if (outcome.ok) toast.success(outcome.message);
        else toast.error(outcome.message, { duration: Infinity });
      } else {
        await corePortfolioApi.demoRearm(confirmText);
        toast.success("已解除 OKX 模擬盤極端日損鎖定");
      }
      setConfirmKind(null);
      setConfirmText("");
      reload();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "操作失敗");
    } finally {
      setActionBusy(false);
    }
  };

  if (error && !data) {
    return (
      <Panel title="OKX 模擬盤組合風控與預檢" className="mt-3">
        <p className="py-4 text-center font-mono text-xs text-warn">讀不到 OKX 模擬盤帳本：{error}</p>
      </Panel>
    );
  }

  if (!data) {
    return (
      <Panel title="OKX 模擬盤組合風控與預檢" className="mt-3">
        <p className="py-4 text-center font-mono text-xs text-muted-foreground">正在讀取四大策略組合帳本…</p>
      </Panel>
    );
  }

  const acc = data.account;
  const eq = toPlotNumber(acc?.equity_usdt ?? null);
  const base = toPlotNumber(data.day_baseline_usdt);
  const dayPnl = Number.isFinite(eq) && Number.isFinite(base) && base > 0 ? eq - base : null;
  const usage = toPlotNumber(acc?.margin_usage_pct ?? null);
  const dayDd = toPlotNumber(data.day_dd_pct);
  const runningCount = data.instances.filter((i) => i.state === "running").length;

  return (
    <div className="mt-3 space-y-3">
      <Panel
        title={
          <div className="flex items-center gap-2">
            {data.disaster_latched || data.hard_latched || data.kill_switch_engaged ? (
              <ShieldAlert className="size-4 text-down" />
            ) : (
              <ShieldCheck className="size-4 text-up" />
            )}
            <span>OKX 模擬盤四大策略組合 · 風控狀態與帳戶預檢</span>
          </div>
        }
        meta={
          <span className="font-mono text-t2 text-muted-foreground">
            {acc ? `快照 ${formatDateTime(isoMs(acc.ts))}` : "尚無帳戶快照"} · 運行策略 {runningCount}/{data.instances.length}
          </span>
        }
      >
        <div className="space-y-3">
          <StatStrip
            items={[
              {
                label: "模擬盤權益（USDT）",
                value: acc ? formatDecimal(acc.equity_usdt, { prefix: "$", digits: 2 }) : "未取得",
                sub: acc ? `可用 ${formatDecimal(acc.avail_usdt, { prefix: "$", digits: 0 })}` : "點右側「同步帳戶」拉取",
              },
              {
                label: "台北當日損益 / 回撤",
                value:
                  dayPnl !== null
                    ? formatDecimal(dayPnl.toFixed(2), { prefix: "$", sign: true })
                    : "尚無基準",
                tone:
                  data.hard_latched || data.disaster_latched
                    ? "text-down"
                    : dayPnl !== null && dayPnl < 0
                    ? "text-down"
                    : dayPnl !== null && dayPnl > 0
                    ? "text-up"
                    : undefined,
                sub:
                  Number.isFinite(dayDd)
                    ? `當日回撤 ${dayDd.toFixed(2)}% / 防線 -${data.disaster_daily_loss_pct}%${data.hard_daily_loss_pct ? ` · 全平 -${data.hard_daily_loss_pct}%` : ""}`
                    : `停新增 -${data.disaster_daily_loss_pct}%${data.hard_daily_loss_pct ? ` / 全平 -${data.hard_daily_loss_pct}%` : ""}`,
              },
              {
                label: "保證金使用率 / 槓桿上限",
                value: Number.isFinite(usage) ? `${usage.toFixed(1)}%` : "—",
                tone: usage >= 50 ? "text-down" : usage >= 30 ? "text-warn" : undefined,
                sub: `合約槓桿 ${data.contract_leverage}x · 單幣上限 ${data.single_coin_dir_cap_pct}%`,
              },
              {
                label: "組合鎖存與排程狀態",
                value:
                  data.kill_switch_engaged && data.hard_latched
                    ? "Kill-Switch + 硬日損鎖定"
                    : data.kill_switch_engaged && data.disaster_latched
                    ? "Kill-Switch + 停新增鎖定"
                    : data.kill_switch_engaged
                    ? "Kill-Switch 鎖定"
                    : data.hard_latched
                    ? "硬日損全平鎖定"
                    : data.disaster_latched
                    ? "停新增日損鎖定"
                    : "正常運作",
                tone:
                  data.kill_switch_engaged || data.hard_latched || data.disaster_latched ? "text-down" : "text-up",
                sub: data.scheduler.thread_alive
                  ? `每日 ${data.scheduler.daily_run_time_taipei} 自動調倉`
                  : "排程待命",
              },
            ]}
          />

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              type="button"
              disabled={preflightBusy}
              onClick={() => void handlePreflight()}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-primary/45 bg-primary/12 px-3 text-t2 font-semibold text-primary hover:bg-primary/20 disabled:opacity-45 cursor-pointer"
            >
              <CheckCircle2 className="size-3.5" />
              <span>{preflightBusy ? "預檢中…" : "連線預檢 OKX Demo"}</span>
            </button>

            <button
              type="button"
              disabled={refreshing}
              onClick={() => void handleRefreshAccount()}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-secondary/40 px-3 text-t2 font-medium text-foreground hover:border-primary/50 disabled:opacity-45 cursor-pointer"
            >
              <RefreshCw className={cn("size-3.5", refreshing && "animate-spin")} />
              <span>同步帳戶快照</span>
            </button>

            <button
              type="button"
              disabled={!data.disaster_latched && !data.hard_latched}
              onClick={() => {
                setConfirmText("");
                setConfirmKind("rearm");
              }}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-warn/45 bg-warn/10 px-3 text-t2 font-medium text-warn hover:bg-warn/20 disabled:opacity-40 cursor-pointer"
            >
              <Unlock className="size-3.5" />
              <span>解除日損鎖定</span>
            </button>

            <button
              type="button"
              onClick={() => {
                setConfirmText("");
                setConfirmKind("flatten");
              }}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-down/50 bg-down/12 px-3 text-t2 font-semibold text-down hover:bg-down/20 ml-auto cursor-pointer"
            >
              <XCircle className="size-3.5" />
              <span>OKX 模擬盤全平</span>
            </button>
          </div>

          {preflight && (
            <div className="rounded-lg border border-border/80 bg-background/50 p-3 text-t2 space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-foreground">
                  預檢結果：{preflight.connected ? "OKX 模擬盤已連線" : "預檢未通過"}
                </span>
                {preflight.preflight?.checked_at_utc && (
                  <span className="font-mono text-t1 text-muted-foreground">
                    {formatDateTime(Date.parse(preflight.preflight.checked_at_utc))}
                  </span>
                )}
              </div>
              {preflight.detail && (
                <p className="text-down text-t2">{preflight.detail}</p>
              )}
              {preflight.preflight && (
                <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-t1 text-muted-foreground">
                  <span>權益 ${preflight.preflight.equity_usdt}</span>
                  <span>可用 ${preflight.preflight.usdt_avail}</span>
                  <span>
                    帳戶模式 acctLv={preflight.connection?.account_config.acctLv ?? "—"} / {preflight.connection?.account_config.posMode ?? "—"}
                  </span>
                  <span>訊號新鮮度：{preflight.preflight.signal_fresh ? "正常" : preflight.preflight.signal_fresh_note || "請留意"}</span>
                </div>
              )}
              {preflight.preflight?.blockers && preflight.preflight.blockers.length > 0 && (
                <ul className="space-y-0.5 text-t1 text-down">
                  {preflight.preflight.blockers.map((b, i) => (
                    <li key={i} className="flex items-start gap-1.5">
                      <AlertTriangle className="size-3.5 shrink-0 mt-0.5" />
                      <span>{b}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      </Panel>

      <Dialog
        open={confirmKind !== null}
        onOpenChange={(open) => {
          if (!open && !actionBusy) {
            setConfirmKind(null);
            setConfirmText("");
          }
        }}
      >
        <DialogContent className="max-w-md" onInteractOutside={(e) => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>
              {confirmKind === "flatten" ? "確認全平 OKX 模擬盤部位" : "確認解除極端日損鎖定"}
            </DialogTitle>
            <DialogDescription>
              {confirmKind === "flatten"
                ? "此操作會向 OKX 模擬盤送出只減倉平倉單，將四大策略組合名下持倉清零。請輸入「全平模擬盤」五字確認。"
                : "解除後組合將恢復允許新開倉（保留當日基準，若當日虧損仍達門檻後端會拒絕解除）。請輸入「解除日損鎖定」六字確認。"}
            </DialogDescription>
          </DialogHeader>

          <input
            type="text"
            value={confirmText}
            onChange={(e) => setConfirmText(e.target.value)}
            placeholder={`請輸入「${expectedPhrase}」`}
            className="h-10 w-full rounded-lg border border-border bg-background px-3 text-base sm:text-t3 text-foreground focus:border-primary focus:outline-none"
          />

          <DialogFooter>
            <button
              type="button"
              disabled={actionBusy}
              onClick={() => {
                setConfirmKind(null);
                setConfirmText("");
              }}
              className="min-h-[38px] rounded-lg border border-border px-3.5 text-t2 text-muted-foreground hover:text-foreground cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              disabled={actionBusy || confirmText.trim() !== expectedPhrase}
              onClick={() => void handleSubmitAction()}
              className={cn(
                "min-h-[38px] rounded-lg border px-4 text-t2 font-semibold disabled:opacity-40 cursor-pointer",
                confirmKind === "flatten"
                  ? "border-down/60 bg-down/15 text-down hover:bg-down/25"
                  : "border-warn/60 bg-warn/15 text-warn hover:bg-warn/25",
              )}
            >
              {actionBusy ? "處理中…" : confirmKind === "flatten" ? "執行全平模擬盤" : "執行解除日損鎖定"}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
