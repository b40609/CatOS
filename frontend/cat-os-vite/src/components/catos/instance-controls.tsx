/**
 * 輕量策略實例操作與狀態元件（零 Recharts 依賴，保留 V2Tooltip）。
 * 由總覽頁與 instance-widgets.tsx 共用，避免首屏被動拉進 Recharts 套件。
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Loader2, Pause, Play, Square } from "lucide-react";
import { toast } from "sonner";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  STRATEGY_SHORT,
  instanceStatus,
  instancesApi,
  type InstancePreview,
  type StopMode,
  type StrategyInstance,
} from "@/adapters/strategy-instances-adapter";
import { useShowcaseMode } from "@/adapters/showcase-mode";
import { invalidateInstancesCache } from "@/state/instancesStore";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { toPlotNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

const TONE_CLASS = {
  ok: "bg-ok/12 text-ok border-ok/30",
  warn: "bg-warn/12 text-warn border-warn/30",
  bad: "bg-bad/12 text-bad border-bad/35",
  muted: "bg-white/[0.04] text-muted-foreground border-white/[0.1]",
  info: "bg-primary/12 text-primary border-primary/30",
} as const;

export function Pill({ tone, children, dot }: { tone: keyof typeof TONE_CLASS; children: ReactNode; dot?: boolean }) {
  return (
    <span className={cn("inline-flex h-5 items-center gap-1.5 whitespace-nowrap rounded border px-1.5 font-mono text-t1 font-medium", TONE_CLASS[tone])}>
      {dot && <span className="size-1.5 rounded-xs bg-current" />}
      {children}
    </span>
  );
}

export function StatusPill({ instance }: { instance: StrategyInstance }) {
  const s = instanceStatus(instance);
  return (
    <Pill tone={s.tone} dot={s.tone === "ok"}>
      {s.label}
    </Pill>
  );
}

function fmtUsd(n: number, digits = 0): string {
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

function coinOf(inst: string): string {
  return inst.replace("-USDT-SWAP", "").replace("-USDT", " 現貨");
}

export function InstanceActions({
  instance,
  onChanged,
  size = "sm",
  usedPct,
  iconOnly = true,
}: {
  instance: StrategyInstance;
  onChanged: () => void;
  size?: "sm" | "md";
  usedPct?: string;
  iconOnly?: boolean;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [stopOpen, setStopOpen] = useState(false);
  const [enableOpen, setEnableOpen] = useState(false);
  const run = async (key: string, fn: () => Promise<{ ok: boolean; error?: string }>, okText: string) => {
    setBusy(key);
    try {
      const res = await fn();
      invalidateInstancesCache();
      if (res.ok) toast.success(okText);
      else toast.error(res.error ? `已改狀態，但這次調倉沒成功：${res.error}` : "已改狀態，但這次調倉沒成功");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(null);
      onChanged();
    }
  };
  // touch-hit：觸控裝置上把點擊熱區撐到 44×44，外觀不變（omnikit-mobile-web 觸控目標）
  const btn = iconOnly
    ? size === "md"
      ? "touch-hit size-8 justify-center"
      : "touch-hit size-7 justify-center"
    : size === "md"
      ? "touch-hit h-8 px-3 text-t3"
      : "touch-hit h-7 px-2.5 text-t2";
  const keepHeld = instance.state === "stopped" && instance.stop_mode === "keep" && Object.keys(instance.last_qty ?? {}).length > 0;
  return (
    <div className="flex shrink-0 flex-nowrap items-center gap-1.5 [@media(pointer:coarse)]:gap-4" onClick={(e) => e.stopPropagation()}>
      {instance.state === "stopped" && (
        <V2Tooltip label="啟用並開始每日自動調倉" side="top">
          <button
            type="button"
            aria-label="啟用策略"
            onClick={() => setEnableOpen(true)}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-primary/60 bg-primary/15 font-semibold text-primary hover:bg-primary/25 active:scale-[0.97] transition-[background-color,border-color,transform] duration-150",
              btn,
            )}
          >
            <Play className="size-3.5" />
            {!iconOnly && <span>啟用</span>}
          </button>
        </V2Tooltip>
      )}
      {instance.state === "running" && (
        <V2Tooltip label="暫停自動調倉" desc="部位留著不動" side="top">
          <button
            type="button"
            disabled={!!busy}
            aria-label="暫停策略"
            onClick={() => run("pause", () => instancesApi.pause(instance.strategy_id), "已暫停：部位留著、不再調倉")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-border bg-background/80 font-medium text-foreground/90 hover:border-warn/60 hover:text-warn active:scale-[0.97] disabled:opacity-50 transition-[background-color,border-color,color,transform] duration-150",
              btn,
            )}
          >
            {busy === "pause" ? <Loader2 className="size-3.5 animate-spin" /> : <Pause className="size-3.5" />}
            {!iconOnly && <span>暫停</span>}
          </button>
        </V2Tooltip>
      )}
      {instance.state === "paused" && (
        <V2Tooltip label="繼續每日自動調倉" side="top">
          <button
            type="button"
            disabled={!!busy}
            aria-label="繼續策略"
            onClick={() => run("resume", () => instancesApi.resume(instance.strategy_id), "已繼續運行並完成一次調倉")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-primary/60 bg-primary/15 font-semibold text-primary hover:bg-primary/25 active:scale-[0.97] disabled:opacity-50 transition-[background-color,border-color,transform] duration-150",
              btn,
            )}
          >
            {busy === "resume" ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
            {!iconOnly && <span>繼續</span>}
          </button>
        </V2Tooltip>
      )}
      {(instance.state !== "stopped" || keepHeld) && (
        <V2Tooltip label={keepHeld ? "平掉留著的部位" : "停止策略"} desc={keepHeld ? undefined : "可選平倉或保留部位"} side="top">
          <button
            type="button"
            disabled={!!busy}
            aria-label={keepHeld ? "平掉留著的部位" : "停止策略"}
            onClick={() => setStopOpen(true)}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded border border-bad/40 bg-bad/10 font-medium text-bad hover:bg-bad/20 active:scale-[0.97] disabled:opacity-50 transition-[background-color,border-color,transform] duration-150",
              btn,
            )}
          >
            <Square className="size-3" />
            {!iconOnly && <span>{keepHeld ? "平掉留著的部位" : "停止"}</span>}
          </button>
        </V2Tooltip>
      )}
      {stopOpen && <StopDialog instance={instance} open={stopOpen} onOpenChange={setStopOpen} onDone={onChanged} />}
      {enableOpen && <EnableDialog instance={instance} open={enableOpen} onOpenChange={setEnableOpen} onDone={onChanged} usedPct={usedPct} />}
    </div>
  );
}

export function StopDialog({ instance, open, onOpenChange, onDone }: { instance: StrategyInstance; open: boolean; onOpenChange: (v: boolean) => void; onDone: () => void }) {
  const keepHeld = instance.state === "stopped" && instance.stop_mode === "keep";
  const [mode, setMode] = useState<StopMode>("flatten");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    try {
      const res = await instancesApi.stop(instance.strategy_id, keepHeld ? "flatten" : mode);
      invalidateInstancesCache();
      if (res.ok) toast.success(mode === "keep" && !keepHeld ? "已停止，部位留著" : "已停止並平掉這個策略的部位");
      else toast.error(`已停止，但平倉沒完成：${res.error ?? res.rebalance?.halt_reason ?? "未知"}（排程會再試）`);
      onOpenChange(false);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
      onDone();
    }
  };
  const options: Array<{ id: StopMode; title: string; body: string }> = keepHeld
    ? [{ id: "flatten", title: "平掉留著的部位", body: "用市價平掉這個策略留下的份額，其他策略不受影響。" }]
    : [
        { id: "flatten", title: "停止並平倉", body: "只平這個策略自己的份額（市價），其他策略不受影響。" },
        { id: "keep", title: "只停止，部位留著", body: "不再調倉，部位先留著；之後可以在這裡一鍵平掉。" },
      ];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md rounded-md border-border bg-popover">
        <DialogTitle className="text-base">
          {keepHeld ? "平掉" : "停止"}「{STRATEGY_SHORT[instance.strategy_id] ?? instance.label}」
        </DialogTitle>
        <div className="space-y-2">
          {options.map((o) => (
            <button
              key={o.id}
              type="button"
              onClick={() => setMode(o.id)}
              className={cn(
                "w-full cursor-pointer rounded-md border px-3.5 py-2.5 text-left transition-colors",
                (keepHeld || mode === o.id) ? "border-primary/60 bg-primary/12" : "border-border/80 bg-background/50 hover:bg-white/[0.04]",
              )}
            >
              <div className="text-t4 font-semibold text-foreground">{o.title}</div>
              <div className="mt-0.5 text-t3 text-muted-foreground">{o.body}</div>
            </button>
          ))}
        </div>
        <div className="flex justify-end gap-2">
          <button type="button" onClick={() => onOpenChange(false)} className="h-8 cursor-pointer rounded-md border border-border px-3.5 text-t3 hover:bg-white/[0.05]">
            取消
          </button>
          <button type="button" disabled={busy} onClick={submit} className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md bg-bad px-3.5 text-t3 font-semibold text-white hover:bg-bad/90 disabled:opacity-60">
            {busy && <Loader2 className="size-3.5 animate-spin" />} 確認停止
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

const ALLOC_CHOICES = ["10", "20", "30", "40"];
const MULT_CHOICES = [
  { v: "1.0", label: "保守 1.0x" },
  { v: "1.5", label: "平衡 1.5x" },
  { v: "2.0", label: "積極 2.0x" },
];

export function EnableDialog({ instance, open, onOpenChange, onDone, usedPct }: { instance: StrategyInstance; open: boolean; onOpenChange: (v: boolean) => void; onDone: () => void; usedPct?: string }) {
  const isCarry = instance.strategy_id === "carry_3_spot_swap";
  const [alloc, setAlloc] = useState(instance.alloc_pct ? String(Math.round(Number(instance.alloc_pct))) : "30");
  const [mult, setMult] = useState(instance.multiplier ? String(Number(instance.multiplier).toFixed(1)) : "1.0");
  const [preview, setPreview] = useState<InstancePreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const reqId = useRef(0);
  const { enabled: showcase } = useShowcaseMode();
  useEffect(() => {
    if (!open || showcase) return;
    const id = ++reqId.current;
    const t = window.setTimeout(async () => {
      try {
        const p = await instancesApi.preview(instance.strategy_id, alloc, isCarry ? "1" : mult);
        if (id === reqId.current) setPreview(p);
      } catch (e) {
        if (id === reqId.current) setPreview(null);
        toast.error((e as Error).message);
      }
    }, 200);
    return () => window.clearTimeout(t);
  }, [open, alloc, mult, instance.strategy_id, isCarry, showcase]);
  useEffect(() => {
    if (!open) setConfirming(false);
  }, [open]);
  const blocked = (preview?.errors.length ?? 0) > 0 || !!preview?.spot_permission_missing;
  const submit = async () => {
    setBusy(true);
    try {
      const res = await instancesApi.start(instance.strategy_id, alloc, isCarry ? "1" : mult);
      invalidateInstancesCache();
      if (res.ok) toast.success("已啟用，第一次調倉完成；之後每天 08:05 自動調倉，直到你按停止");
      else toast.error(`已啟用，但第一次調倉沒成功：${res.error ?? res.rebalance?.halt_reason ?? "未知"}（排程會再試）`);
      onOpenChange(false);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
      onDone();
    }
  };
  const card = preview?.history_card ?? instance.history_card;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92dvh] max-w-3xl overflow-y-auto rounded-md border-white/[0.1] bg-popover p-0" onInteractOutside={(e) => e.preventDefault()}>
        <div className="border-b border-white/[0.07] px-5 py-3.5">
          <DialogTitle className="text-base">啟用「{instance.meta?.name ?? instance.label}」</DialogTitle>
          <div className="mt-0.5 text-t3 text-muted-foreground">{instance.meta?.summary}</div>
        </div>
        <div className="grid gap-0 md:grid-cols-[1fr_300px]">
          <div className="space-y-4 px-5 py-4">
            <Step n={1} title="帳戶">
              <div className="flex flex-wrap gap-2">
                <Choice active>OKX 模擬盤 · {preview ? `權益 ${fmtUsd(toPlotNumber(preview.equity_usdt))} U` : showcase ? "預覽資料，不會送出操作" : "讀取中"}</Choice>
                <Choice disabled>OKX 實盤（鎖住）</Choice>
              </div>
              {preview?.equity_source === "config_total_capital" && <div className="mt-1.5 text-t2 text-warn">還沒有帳戶快照，先用設定本金估算。</div>}
            </Step>
            <Step n={2} title={isCarry ? "現貨占帳戶權益" : "資金占帳戶權益"}>
              <div className="flex flex-wrap items-center gap-2">
                {ALLOC_CHOICES.map((a) => (
                  <Choice key={a} active={alloc === a} onClick={() => setAlloc(a)}>
                    {a}%
                  </Choice>
                ))}
                <label className="inline-flex h-8 items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.03] px-2 text-t3">
                  <input value={alloc} onChange={(e) => setAlloc(e.target.value.replace(/[^\d.]/g, ""))} className="w-12 bg-transparent text-right font-mono outline-none" aria-label="自訂資金占比" />%
                </label>
              </div>
              <AllocBar used={toPlotNumber(preview?.alloc_used_by_others_pct ?? usedPct ?? "0")} mine={toPlotNumber(alloc)} />
            </Step>
            {!isCarry && (
              <Step n={3} title="倍率">
                <div className="flex flex-wrap gap-2">
                  {MULT_CHOICES.map((m) => (
                    <Choice key={m.v} active={mult === m.v} onClick={() => setMult(m.v)}>
                      {m.label}
                    </Choice>
                  ))}
                </div>
                <div className="mt-1.5 text-t2 text-muted-foreground">倍率乘在這個策略自己的部位上，不影響其他策略。</div>
              </Step>
            )}
          </div>
          <aside className="space-y-3 border-t border-white/[0.07] bg-white/[0.015] px-5 py-4 md:border-l md:border-t-0">
            <div className="text-t3 font-semibold text-foreground">預覽</div>
            <Row label="投入" value={preview ? `${fmtUsd(toPlotNumber(preview.capital_usdt))} U` : "—"} />
            <Row label="估算持倉價值（USDT）" value={preview ? `${fmtUsd(toPlotNumber(preview.gross_usdt))} U` : "—"} />
            <Row label="所需保證金" value={preview ? `${fmtUsd(toPlotNumber(preview.est_margin_usdt))} U` : "—"} />
            <Row label="自動調倉" value={instance.meta?.schedule ?? "每天 08:05"} />
            {card && <Row label="歷史回測" value={`${card.return_4y ?? "—"} · 回撤 ${card.mdd ?? "—"}`} />}
            <div>
              <div className="mb-1 text-t2 text-muted-foreground">第一次會建立的部位</div>
              <ul className="max-h-36 space-y-1 overflow-y-auto">
                {(preview?.legs ?? []).length === 0 && <li className="text-t2 text-muted-foreground">目前訊號不持倉（空手）</li>}
                {(preview?.legs ?? []).map((l) => (
                  <li key={l.inst_id} className="flex justify-between text-t2">
                    <span className={l.side === "long" ? "text-up" : "text-down"}>
                      {coinOf(l.inst_id)} {l.side === "long" ? "多" : "空"}
                    </span>
                    <span className="font-mono text-foreground/85">{fmtUsd(Math.abs(toPlotNumber(l.notional_usdt)))} U</span>
                  </li>
                ))}
              </ul>
            </div>
            {preview?.errors.map((e) => (
              <div key={e} className="rounded-lg border border-bad/30 bg-bad/10 px-2.5 py-1.5 text-t2 text-bad">
                {e}
              </div>
            ))}
            {preview?.spot_permission_missing && <div className="rounded-lg border border-warn/30 bg-warn/10 px-2.5 py-1.5 text-t2 text-warn">模擬盤金鑰沒有現貨交易權限，開了現貨權限才能啟用收租。</div>}
            {!confirming ? (
              <button type="button" disabled={blocked || !preview} onClick={() => setConfirming(true)} className="h-10 w-full cursor-pointer rounded-full bg-primary text-t3 font-semibold text-primary-foreground hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50">
                啟用
              </button>
            ) : (
              <div className="space-y-2 rounded-xl border border-primary/40 bg-primary/[0.07] p-3">
                <div className="text-t3 font-semibold text-foreground">確認啟用</div>
                <div className="text-t2 text-muted-foreground">
                  OKX 模擬盤 · 資金 {alloc}%{isCarry ? "" : ` · ${mult}x`}。按下後立刻建立部位，之後每天自動調倉，直到你按停止。
                </div>
                <div className="flex gap-2">
                  <button type="button" onClick={() => setConfirming(false)} className="h-9 flex-1 cursor-pointer rounded-full border border-white/[0.12] text-t3 hover:bg-white/[0.05]">
                    返回修改
                  </button>
                  <button type="button" disabled={busy} onClick={submit} className="inline-flex h-9 flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-full bg-primary text-t3 font-semibold text-primary-foreground disabled:opacity-60">
                    {busy && <Loader2 className="size-3.5 animate-spin" />} 確認啟用
                  </button>
                </div>
              </div>
            )}
          </aside>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <div>
      <div className="mb-2 flex items-center gap-2 text-t3 font-semibold text-foreground">
        <span className="flex size-5 items-center justify-center rounded-full bg-primary/15 font-mono text-t1 text-primary">{n}</span>
        {title}
      </div>
      {children}
    </div>
  );
}

function Choice({ active, disabled, onClick, children }: { active?: boolean; disabled?: boolean; onClick?: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "h-8 cursor-pointer rounded-lg border px-3 text-t3 transition-colors disabled:cursor-not-allowed",
        disabled ? "border-dashed border-white/[0.1] text-muted-foreground/60" : active ? "border-primary/60 bg-primary/12 text-foreground" : "border-white/[0.1] bg-white/[0.02] text-muted-foreground hover:text-foreground",
      )}
    >
      {children}
    </button>
  );
}

function AllocBar({ used, mine }: { used: number; mine: number }) {
  const u = Number.isFinite(used) ? Math.max(0, Math.min(100, used)) : 0;
  const m = Number.isFinite(mine) ? Math.max(0, Math.min(100 - u, mine)) : 0;
  const over = Number.isFinite(mine) && u + mine > 100;
  return (
    <div className="mt-2">
      <div className="flex h-2.5 overflow-hidden rounded-full bg-white/[0.06]">
        <div style={{ width: `${u}%` }} className="bg-zinc-500/70" />
        <div style={{ width: `${m}%` }} className={over ? "bg-bad" : "bg-primary"} />
      </div>
      <div className="mt-1 flex justify-between text-t1 text-muted-foreground">
        <span>其他策略 {u.toFixed(0)}%</span>
        <span className={over ? "text-bad" : ""}>這個 {Number.isFinite(mine) ? mine.toFixed(0) : "—"}% · 剩 {Math.max(0, 100 - u - (Number.isFinite(mine) ? mine : 0)).toFixed(0)}%</span>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-white/[0.05] pb-1.5 text-t2">
      <span className="text-muted-foreground">{label}</span>
      <span className="text-right font-mono text-foreground/90">{value}</span>
    </div>
  );
}
