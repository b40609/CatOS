import { useState } from "react";
import { ShieldCheck, Unlock, XCircle } from "lucide-react";
import { toast } from "sonner";
import { AppShell } from "@/components/catos/shell";
import { StatStrip } from "@/components/catos/stat-strip";
import {
  ActivityCard,
  Card,
  EmptyHint,
  EnvBadge,
  EquityAreaChart,
  ExposureCard,
  Money,
  Pill,
  PositionsCard,
  RefreshAccountButton,
  SchedulerLine,
  useInstances,
} from "@/components/catos/instance-widgets";
import { corePortfolioApi, type PortfolioDemoStatusResponse } from "@/adapters/core-portfolio-adapter";
import { isoMs } from "@/adapters/strategy-instances-adapter";
import { formatDateTime, formatDecimal, toPlotNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

export const Route = { component: AccountPage };

type ActionKind = "flatten" | "rearm";

function AccountPage() {
  const { data, error, reload } = useInstances(15000);
  const [pre, setPre] = useState<PortfolioDemoStatusResponse | null>(null);
  const [preBusy, setPreBusy] = useState(false);
  const [confirm, setConfirm] = useState<ActionKind | null>(null);
  const [busy, setBusy] = useState(false);

  if (!data) {
    return (
      <AppShell>
        <div className="rounded-md border border-border bg-surface">
          <EmptyHint text={error ? `讀不到帳戶：${error}` : "讀取中…"} />
        </div>
      </AppShell>
    );
  }
  const acc = data.account;
  const curve = data.equity_curve ?? [];
  const eq = toPlotNumber(acc?.equity_usdt ?? null);
  const base = toPlotNumber(data.day_baseline_usdt);
  const dayPnl = Number.isFinite(eq) && Number.isFinite(base) && base > 0 ? eq - base : null;
  const usage = toPlotNumber(acc?.margin_usage_pct ?? null);

  const runPreflight = async () => {
    setPreBusy(true);
    try {
      setPre(await corePortfolioApi.demoStatus());
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setPreBusy(false);
    }
  };

  const doAction = async (kind: ActionKind) => {
    setBusy(true);
    try {
      if (kind === "flatten") {
        await corePortfolioApi.demoFlatten("全平模擬盤");
        toast.success("已送出全平，本組合的部位會清到 0");
      } else {
        await corePortfolioApi.demoRearm("解除日損鎖定");
        toast.success("已解除日損鎖定");
      }
      setConfirm(null);
      reload();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AppShell>
      <div className="w-full space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-surface px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-2 text-t3">
            <span className="font-semibold text-foreground">OKX 模擬盤帳戶</span>
            <EnvBadge env="demo" />
            <Pill tone="muted">實盤鎖定</Pill>
            {data.kill_switch_engaged && <Pill tone="bad">Kill-Switch 已觸發</Pill>}
            {data.disaster_latched && <Pill tone="bad">日損鎖定中</Pill>}
            <SchedulerLine data={data} />
          </div>
          <div className="flex items-center gap-2 text-t2 text-muted-foreground">
            {acc ? `快照 ${formatDateTime(isoMs(acc.ts))}` : "還沒有帳戶快照"}
            <RefreshAccountButton onDone={reload} />
          </div>
        </div>

        {/* 6 個關鍵數字收進同一張面板（髮絲線分格），不再 6 張獨立小卡 */}
        <StatStrip
          items={[
            { label: "帳戶權益（USDT）", value: <Money value={acc?.equity_usdt} /> },
            {
              label: "今日損益",
              value: dayPnl === null ? "—" : <Money value={dayPnl.toFixed(2)} sign />,
              sub: base > 0 ? `期初權益 ${formatDecimal(data.day_baseline_usdt, { digits: 0 })} USDT` : "還沒有當日基準",
            },
            { label: "可用（USDT）", value: <Money value={acc?.avail_usdt} /> },
            {
              label: "保證金使用率",
              value: Number.isFinite(usage) ? `${usage.toFixed(1)}%` : "—",
              tone: usage >= 50 ? "text-bad" : usage >= 30 ? "text-warn" : undefined,
              sub: acc ? `占用 ${formatDecimal(acc.imr_usdt, { digits: 0 })} USDT` : undefined,
            },
            { label: "未實現損益", value: <Money value={acc?.upl_usdt} sign /> },
            { label: "累計資金費", value: <Money value={data.funding_total_usdt} sign />, sub: `槓桿上限 ${data.contract_leverage}x` },
          ]}
        />

        {/* 同一條 7／5 欄線；每列兩張卡等高（grid 預設 stretch），不留黑洞 */}
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
          <Card className="xl:col-span-7" title="權益走勢" meta={<span className="text-t1 text-muted-foreground">每 5 分鐘記一點</span>}>
            <EquityAreaChart points={curve} height={260} />
          </Card>
          <ExposureCard className="xl:col-span-5" data={data} />
          <PositionsCard className="xl:col-span-7" data={data} />
          <ActivityCard className="xl:col-span-5" data={data} />
        </div>

        <Card title="帳戶操作" meta={<span className="text-t1 text-muted-foreground">只作用在 OKX 模擬盤；全平與解除都要再確認一次</span>} bodyClassName="p-0">
          <div className="divide-y divide-white/[0.05]">
            <ActionTile
              icon={<ShieldCheck className="size-4 text-primary" />}
              title="帳戶預檢"
              text="確認連線、權限、部位與掛單，不會下單。"
              button={
                <button type="button" disabled={preBusy} onClick={() => void runPreflight()} className={btn("primary")}>
                  {preBusy ? "檢查中…" : "開始預檢"}
                </button>
              }
            />
            <ActionTile
              icon={<Unlock className="size-4 text-warn" />}
              title="解除日損鎖定"
              text={data.disaster_latched ? "目前鎖定中：只能減倉。原因消失後才能解除。" : "目前沒有鎖定。"}
              button={
                <button type="button" disabled={!data.disaster_latched || busy} onClick={() => setConfirm("rearm")} className={btn("warn")}>
                  解除
                </button>
              }
            />
            <ActionTile
              icon={<XCircle className="size-4 text-bad" />}
              title="全平本組合"
              text="用只減倉市價單把本組合所有部位清到 0；各策略不會自動停止。"
              button={
                <button type="button" disabled={busy} onClick={() => setConfirm("flatten")} className={btn("bad")}>
                  全平
                </button>
              }
            />
          </div>

          {confirm && (
            <div className={cn("mx-3.5 mb-3.5 flex flex-wrap items-center justify-between gap-3 rounded-md border px-3 py-2.5 text-t3", confirm === "flatten" ? "border-bad/40 bg-bad/10" : "border-warn/40 bg-warn/10")}>
              <span className="text-foreground">{confirm === "flatten" ? "確定要把本組合在 OKX 模擬盤的部位全部平掉？" : "確定要解除日損鎖定？解除後策略可以再加倉。"}</span>
              <div className="flex gap-2">
                <button type="button" onClick={() => setConfirm(null)} className={btn("ghost")}>
                  取消
                </button>
                <button type="button" disabled={busy} onClick={() => void doAction(confirm)} className={btn(confirm === "flatten" ? "bad" : "warn")}>
                  {busy ? "處理中…" : confirm === "flatten" ? "確定全平" : "確定解除"}
                </button>
              </div>
            </div>
          )}

          {pre && (
            <div className="px-3.5 pb-3.5">
              <PreflightResult pre={pre} />
            </div>
          )}
        </Card>
      </div>
    </AppShell>
  );
}

function btn(kind: "primary" | "warn" | "bad" | "ghost") {
  return cn(
    "inline-flex h-8 cursor-pointer items-center justify-center rounded-md px-3 text-t2 font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-45",
    kind === "primary" && "border border-primary/50 bg-primary/15 text-primary hover:bg-primary/25",
    kind === "warn" && "border border-warn/40 bg-warn/15 text-warn hover:bg-warn/25",
    kind === "bad" && "border border-bad/40 bg-bad/15 text-bad hover:bg-bad/25",
    kind === "ghost" && "border border-border bg-background/80 text-foreground hover:bg-white/[0.06]",
  );
}

/** 操作清單的一列：左邊說明、右邊按鈕（設定頁常見的 danger-zone 列表，取代卡中卡）。 */
function ActionTile({ icon, title, text, button }: { icon: React.ReactNode; title: string; text: string; button: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-3">
      <div className="min-w-0 flex-1 space-y-0.5">
        <div className="flex items-center gap-2 text-t3 font-semibold text-foreground">
          {icon}
          {title}
        </div>
        <p className="text-t2 text-muted-foreground">{text}</p>
      </div>
      <div className="shrink-0">{button}</div>
    </div>
  );
}

function PreflightResult({ pre }: { pre: PortfolioDemoStatusResponse }) {
  const p = pre.preflight;
  const cfg = pre.connection?.account_config;
  return (
    <div className="mt-3 space-y-2 rounded-md border border-border/70 bg-background/50 p-3 text-t3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-foreground">預檢結果</span>
        {!pre.connected ? <Pill tone="bad">連不上</Pill> : p?.ready_to_trade ? <Pill tone="ok">可以交易</Pill> : <Pill tone="warn">有阻擋項</Pill>}
        {cfg && (
          <span className="text-t2 text-muted-foreground">
            {cfg.label} · 帳戶模式 {cfg.acctLv} · {cfg.posMode} · 權限 {cfg.perm}
          </span>
        )}
      </div>
      {pre.detail && <div className="text-bad">{pre.detail}</div>}
      {p && (
        <div className="grid grid-cols-2 gap-2 text-t2 sm:grid-cols-4">
          <div>
            <div className="text-muted-foreground">權益</div>
            <div className="font-mono">{formatDecimal(p.equity_usdt, { digits: 2 })}</div>
          </div>
          <div>
            <div className="text-muted-foreground">可用 USDT</div>
            <div className="font-mono">{formatDecimal(p.usdt_avail, { digits: 2 })}</div>
          </div>
          <div>
            <div className="text-muted-foreground">部位</div>
            <div className="font-mono">{p.open_positions_count}</div>
          </div>
          <div>
            <div className="text-muted-foreground">掛單</div>
            <div className="font-mono">{p.pending_orders_count}</div>
          </div>
        </div>
      )}
      {p?.blockers?.length ? (
        <ul className="list-disc space-y-0.5 pl-5 text-bad">
          {p.blockers.map((b) => (
            <li key={b}>{b}</li>
          ))}
        </ul>
      ) : null}
      {p?.warnings?.length ? (
        <ul className="list-disc space-y-0.5 pl-5 text-warn">
          {p.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
