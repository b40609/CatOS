import { positionSide } from "@/lib/format";
import { useCallback, useEffect, useState } from "react";
import { ArrowUpRight, ChevronLeft, Lock, Save } from "lucide-react";
import { toast } from "sonner";
import { StatStrip } from "@/components/catos/stat-strip";
import { AppShell } from "@/components/catos/shell";
import { Link, useRouter } from "@/lib/router";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import {
  Card,
  EmptyHint,
  EnvBadge,
  EquityAreaChart,
  InstanceActions,
  Money,
  Pill,
  PositionsCard,
  SegTabs,
  StatusPill,
  shareNotional,
  untilText,
  useInstances,
  useNow,
} from "@/components/catos/instance-widgets";
import { STRATEGY_COLOR, instanceStatus, instancesApi, isoMs, type StrategyInstance } from "@/adapters/strategy-instances-adapter";
import { formatDateTime, formatDecimal, toPlotNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

export const Route = { component: StrategyDetailPage };

const TRIGGER_ZH: Record<string, string> = {
  daily: "每日自動",
  start: "啟用",
  resume: "繼續",
  stop_flatten: "停止並平倉",
  pending_retry: "補跑",
  manual: "手動",
};

function since(iso: string | null | undefined, now: number): string {
  const t = isoMs(iso);
  if (t === null) return "—";
  const mins = Math.max(0, Math.floor((now - t) / 60_000));
  const d = Math.floor(mins / 1440);
  const h = Math.floor((mins % 1440) / 60);
  return d > 0 ? `${d} 天 ${h} 時` : `${h} 時 ${mins % 60} 分`;
}

function StrategyDetailPage() {
  const { path } = useRouter();
  const envMode = useV2WorkspaceStore((s) => s.envMode);
  const setEnvMode = useV2WorkspaceStore((s) => s.setEnvMode);
  const sid = decodeURIComponent(path.replace(/^\/strategy\//, ""));
  const list = useInstances(15000);
  const [inst, setInst] = useState<StrategyInstance | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tab, setTab] = useState<"overview" | "positions" | "runs" | "params">("overview");
  const now = useNow();

  const load = useCallback(async () => {
    try {
      const res = await instancesApi.detail(sid);
      setInst(res.instance);
      setErr(null);
    } catch (e) {
      setErr((e as Error).message);
    }
  }, [sid]);
  useEffect(() => {
    void load();
    const t = window.setInterval(() => void load(), 15000);
    return () => window.clearInterval(t);
  }, [load]);
  const changed = () => {
    void load();
    void list.reload();
  };

  const data = list.data;
  if (!inst || !data) {
    return (
      <AppShell>
        <Back />
        <div className="rounded-md border border-border bg-surface">
          <EmptyHint text={err ? `讀不到這個策略：${err}` : "讀取中…"} />
        </div>
      </AppShell>
    );
  }
  const color = STRATEGY_COLOR[inst.strategy_id] ?? "#a1a1aa";
  const notional = shareNotional(inst, data.account?.marks);
  const st = instanceStatus(inst);
  const lr = inst.last_run;
  const card = inst.history_card;
  const curveVals = (inst.pnl_curve ?? []).map(([, v]) => toPlotNumber(v));
  const peak = curveVals.length ? Math.max(...curveVals) : 0;
  const dd = curveVals.length ? Math.min(0, curveVals[curveVals.length - 1] - peak) : 0;

  return (
    <AppShell>
      <div className="w-full space-y-3">
        <Back />
        {envMode !== "demo" && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.10] bg-white/[0.03] px-3.5 py-2 text-t2">
            <span className="inline-flex items-center gap-1.5 text-muted-foreground">
              {envMode === "live" && <Lock className="size-3.5 text-down shrink-0" />}
              {envMode === "live"
                ? "OKX 實盤程式層硬鎖保護中；本詳情頁固定檢視 OKX 模擬盤組合策略。"
                : "頂欄目前為「虛擬（本機模擬）」；本詳情頁屬於 OKX 模擬盤組合策略。"}
            </span>
            <div className="flex items-center gap-2 shrink-0">
              {envMode === "local" && (
                <Link
                  to="/bots"
                  className="inline-flex items-center gap-1 rounded-md border border-primary/40 bg-primary/12 px-2.5 py-1 text-t1 font-medium text-primary hover:bg-primary/20"
                >
                  <span>前往本機模擬盤</span>
                  <ArrowUpRight className="size-3" />
                </Link>
              )}
              {envMode === "live" && (
                <Link
                  to="/live"
                  className="inline-flex items-center gap-1 rounded-md border border-down/40 bg-down/12 px-2.5 py-1 text-t1 font-medium text-down hover:bg-down/20"
                >
                  <span>前往實盤檢核</span>
                  <ArrowUpRight className="size-3" />
                </Link>
              )}
              <button
                type="button"
                onClick={() => setEnvMode("demo")}
                className="rounded-md border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 text-t1 text-muted-foreground hover:text-foreground cursor-pointer"
              >
                切回 OKX 模擬
              </button>
            </div>
          </div>
        )}
        <section className="overflow-hidden rounded-md border border-border bg-surface">
          <div className="h-0.5 w-full" style={{ background: color }} />
          <div className="flex flex-wrap items-start justify-between gap-3 px-5 py-4">
            <div className="min-w-0 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-lg font-semibold text-foreground">{inst.meta?.name ?? inst.label}</h1>
                <EnvBadge env="demo" />
                <StatusPill instance={inst} />
              </div>
              <p className="text-t3 text-muted-foreground">
                {inst.meta?.summary} · {inst.meta?.coins?.join("、")}
              </p>
            </div>
            <InstanceActions instance={inst} onChanged={changed} size="md" usedPct={data.alloc_used_pct} />
          </div>
          {st.tone === "bad" && lr && !lr.ok && (
            <div className="mx-5 mb-4 rounded-md border border-bad/35 bg-bad/10 px-3 py-2 text-t3 text-bad">
              上次調倉沒有成功（{formatDateTime(isoMs(lr.ts))}）：{lr.error ?? lr.halt_reason ?? "未知原因"}。排程今天會再試，最多 {data.scheduler.max_attempts ?? 4} 次。
            </div>
          )}
        </section>

        {/* 5 個關鍵數字收進同一張面板（與帳戶頁、模擬盤頁同一套數據列） */}
        <StatStrip
          items={[
            {
              label: "估算損益（本次運行）",
              value: <Money value={inst.pnl_usdt} sign />,
              sub: curveVals.length > 1 ? `最大回撤 ${dd.toFixed(2)}` : undefined,
            },
            {
              label: "已運行",
              value: inst.state === "stopped" ? "—" : since(inst.started_at, now),
              sub: inst.started_at ? `從 ${formatDateTime(isoMs(inst.started_at))}` : inst.state === "stopped" ? "已停止" : undefined,
            },
            {
              label: "下次自動調倉",
              value: inst.state === "running" ? untilText(data.scheduler.next_run_at, now) : inst.state === "paused" ? "暫停中" : "—",
              sub: inst.meta?.schedule,
            },
            {
              label: "資金占比 / 策略倍率",
              value: `${formatDecimal(inst.alloc_pct, { digits: 0 })}% · ${formatDecimal(inst.multiplier, { digits: 1 })}x`,
            },
            {
              label: "估算持倉價值（USDT）",
              value: notional > 0 ? notional.toLocaleString("en-US", { maximumFractionDigits: 0 }) : "—",
              sub: `${Object.keys(inst.last_qty ?? {}).length} 個商品`,
            },
          ]}
        />

        <div className="flex items-center justify-between">
          <SegTabs
            value={tab}
            onChange={(v) => setTab(v as typeof tab)}
            items={[
              { id: "overview", label: "概覽" },
              { id: "positions", label: "持倉" },
              { id: "runs", label: `調倉紀錄 ${inst.runs?.length ?? 0}` },
              { id: "params", label: "參數" },
            ]}
          />
        </div>

        {tab === "overview" && (
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <Card className="xl:col-span-8" title="估算 PnL走勢" meta={<span className="text-t1 text-muted-foreground">用目標部位按市價估算，不含手續費與資金費</span>}>
              <EquityAreaChart points={inst.pnl_curve ?? []} height={260} color={color} valueLabel="估算 PnL" />
            </Card>
            <Card className="xl:col-span-4" title="健康度">
              <ul className="space-y-2 text-t3">
                <Health label="自動排程" ok={data.scheduler.enabled && !data.scheduler.error} text={data.scheduler.enabled ? (data.scheduler.error ? data.scheduler.error.slice(0, 40) : `每天 ${data.scheduler.daily_run_time_taipei}`) : "沒在跑"} />
                <Health label="上次調倉" ok={!lr || lr.ok} text={lr ? `${formatDateTime(isoMs(lr.ts))} · ${TRIGGER_ZH[lr.trigger] ?? lr.trigger} · ${lr.ok ? `${lr.executed ?? 0} 筆送單、${lr.rejected ?? 0} 筆被拒` : "失敗"}` : "還沒跑過"} />
                <Health label="壓測縮放" ok={!lr?.stress_reduce_only} text={lr?.stress_reduce_only ? "只減倉模式（保證金不夠）" : lr?.stress_scaled_factor ? `目標縮到 ${(toPlotNumber(lr.stress_scaled_factor) * 100).toFixed(0)}%` : "正常"} />
                <Health label="帳戶快照" ok={!!data.account} text={data.account ? formatDateTime(isoMs(data.account.ts)) : "還沒有"} />
                <Health label="Kill-Switch" ok={!data.kill_switch_engaged} text={data.kill_switch_engaged ? "已觸發，不會下單" : "未觸發"} />
                <Health
                  label="日損鎖定"
                  ok={!data.disaster_latched && !data.hard_latched}
                  text={data.hard_latched ? "硬日損全平鎖定" : data.disaster_latched ? "鎖定中：只減不增" : "正常"}
                />
              </ul>
              {card && (
                <div className="mt-4 rounded-md border border-border/70 bg-background/50 p-3">
                  <div className="text-t2 font-semibold text-foreground">歷史回測</div>
                  <div className="mt-1 grid grid-cols-3 gap-2 text-t2">
                    <div>
                      <div className="text-muted-foreground">報酬</div>
                      <div className="font-mono text-up">{card.return_4y ?? "—"}</div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">回撤</div>
                      <div className="font-mono">{card.mdd ?? "—"}</div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">Sharpe</div>
                      <div className="font-mono">{card.sharpe ?? "—"}</div>
                    </div>
                  </div>
                  {card.period && <div className="mt-1.5 text-t1 text-muted-foreground">{card.period}</div>}
                </div>
              )}
            </Card>
          </div>
        )}

        {tab === "positions" && (
          <div className="space-y-3">
            <Card title="這個策略的份額">
              {Object.keys(inst.last_qty ?? {}).length === 0 ? (
                <EmptyHint text="目前沒有部位" />
              ) : (
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {Object.entries(inst.last_qty).map(([k, q]) => {
                    const px = toPlotNumber(data.account?.marks?.[k] ?? inst.last_marks?.[k] ?? null);
                    const qty = toPlotNumber(q);
                    return (
                      <div key={k} className="flex items-center justify-between rounded-md border border-border/70 bg-background/50 px-3 py-2">
                        <div>
                          <div className="text-t3 font-medium text-foreground">{k}</div>
                          <div className={cn("text-t2", qty > 0 ? "text-up" : "text-down")}>{positionSide(q)}</div>
                        </div>
                        <div className="text-right font-mono text-t3 text-foreground/85">{Number.isFinite(px) ? Math.abs(qty * px).toLocaleString("en-US", { maximumFractionDigits: 0 }) : "—"} USDT</div>
                      </div>
                    );
                  })}
                </div>
              )}
            </Card>
            <PositionsCard data={data} filter={inst.strategy_id} />
          </div>
        )}

        {tab === "runs" && (
          <Card title="調倉紀錄" bodyClassName="p-0">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-t3">
                <thead className="text-t1 text-muted-foreground">
                  <tr className="border-b border-white/[0.06]">
                    <th className="px-4 py-2 font-medium">時間</th>
                    <th className="px-2 py-2 font-medium">原因</th>
                    <th className="px-2 py-2 font-medium">結果</th>
                    <th className="px-2 py-2 text-right font-medium">送單</th>
                    <th className="px-2 py-2 text-right font-medium">被拒</th>
                    <th className="px-4 py-2 font-medium">備註</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.04]">
                  {(inst.runs ?? []).length === 0 && (
                    <tr>
                      <td colSpan={6}>
                        <EmptyHint text="還沒有調倉紀錄" />
                      </td>
                    </tr>
                  )}
                  {[...(inst.runs ?? [])].reverse().map((r) => (
                    <tr key={r.ts + r.trigger}>
                      <td className="px-4 py-2 text-muted-foreground">{formatDateTime(isoMs(r.ts))}</td>
                      <td className="px-2 py-2">{TRIGGER_ZH[r.trigger] ?? r.trigger}</td>
                      <td className="px-2 py-2">{r.ok ? <Pill tone="ok">成功</Pill> : <Pill tone="bad">失敗</Pill>}</td>
                      <td className="px-2 py-2 text-right font-mono">{r.executed ?? "—"}</td>
                      <td className="px-2 py-2 text-right font-mono">{r.rejected ?? "—"}</td>
                      <td className="px-4 py-2 text-t2 text-muted-foreground">{r.error ?? r.halt_reason ?? (r.stress_reduce_only ? "只減倉模式" : r.stress_scaled_factor ? `縮放 ${(toPlotNumber(r.stress_scaled_factor) * 100).toFixed(0)}%` : "")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {(inst.sessions ?? []).length > 0 && (
              <div className="border-t border-white/[0.06] px-4 py-3">
                <div className="mb-1.5 text-t2 font-semibold text-foreground">過去的運行</div>
                <ul className="space-y-1 text-t2">
                  {[...(inst.sessions ?? [])].reverse().map((s) => (
                    <li key={s.stopped_at} className="flex flex-wrap gap-x-3 text-muted-foreground">
                      <span>
                        {formatDateTime(isoMs(s.started_at))} → {formatDateTime(isoMs(s.stopped_at))}
                      </span>
                      <Money value={s.pnl_usdt} sign />
                      <span>{s.mode === "keep" ? "只停止" : "停止並平倉"}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Card>
        )}

        {tab === "params" && <ParamsCard inst={inst} onSaved={changed} />}
      </div>
    </AppShell>
  );
}

function Back() {
  return (
    <Link to="/strategies" className="inline-flex items-center gap-1 text-t3 text-muted-foreground hover:text-foreground">
      <ChevronLeft className="size-4" /> 策略
    </Link>
  );
}

function Health({ label, ok, text }: { label: string; ok: boolean; text: string }) {
  return (
    <li className="flex items-center justify-between gap-3 border-b border-white/[0.05] pb-1.5">
      <span className="flex items-center gap-2 text-muted-foreground">
        <span className={cn("size-1.5 rounded-full", ok ? "bg-ok" : "bg-bad")} />
        {label}
      </span>
      <span className={cn("truncate text-right", ok ? "text-foreground/85" : "text-bad")}>{text}</span>
    </li>
  );
}

function ParamsCard({ inst, onSaved }: { inst: StrategyInstance; onSaved: () => void }) {
  const isCarry = inst.strategy_id === "carry_3_spot_swap";
  const [alloc, setAlloc] = useState(String(Number(inst.alloc_pct)));
  const [mult, setMult] = useState(String(Number(inst.multiplier)));
  const [busy, setBusy] = useState(false);
  const editable = inst.state !== "stopped";
  return (
    <Card title="參數" meta={<span className="text-t1 text-muted-foreground">改了在下次自動調倉生效</span>}>
      <div className="grid max-w-xl grid-cols-1 gap-4 sm:grid-cols-2">
        <label className="space-y-1.5">
          <span className="text-t2 text-muted-foreground">{isCarry ? "現貨占帳戶權益 %" : "資金占帳戶權益 %"}</span>
          <input disabled={!editable} value={alloc} onChange={(e) => setAlloc(e.target.value.replace(/[^\d.]/g, ""))} className="h-9 w-full rounded-lg border border-white/[0.1] bg-white/[0.03] px-3 font-mono text-t3 outline-none focus:border-primary/60 disabled:opacity-50" />
        </label>
        {!isCarry && (
          <label className="space-y-1.5">
            <span className="text-t2 text-muted-foreground">倍率（0.1 到 3.0）</span>
            <input disabled={!editable} value={mult} onChange={(e) => setMult(e.target.value.replace(/[^\d.]/g, ""))} className="h-9 w-full rounded-lg border border-white/[0.1] bg-white/[0.03] px-3 font-mono text-t3 outline-none focus:border-primary/60 disabled:opacity-50" />
          </label>
        )}
      </div>
      <div className="mt-4 flex items-center gap-3">
        <button
          type="button"
          disabled={!editable || busy}
          onClick={async () => {
            setBusy(true);
            try {
              await instancesApi.params(inst.strategy_id, alloc, isCarry ? "1" : mult);
              toast.success("已儲存，下次調倉生效");
              onSaved();
            } catch (e) {
              toast.error((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
          className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full bg-primary px-4 text-t3 font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Save className="size-3.5" /> 儲存
        </button>
        {!editable && <span className="text-t2 text-muted-foreground">策略停止時，參數在「啟用」視窗裡設定。</span>}
      </div>
    </Card>
  );
}
