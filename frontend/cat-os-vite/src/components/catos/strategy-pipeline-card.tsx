import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight } from "lucide-react";
import { CardHeaderTitle } from "./card-header-title";
import { CardHeaderTabs } from "./card-header-tabs";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { useCatStore } from "@/state/catStore";
import { useOverviewSignals } from "@/lib/overview-signals";
import { isOperatorStop } from "@/lib/status-truth";
import { useRouter } from "@/lib/router";
import { cn } from "@/lib/utils";
import { formatTimeframe } from "@/lib/format";

export type PipelineTone = "ok" | "warn" | "gold" | "info" | "fail" | "muted";

interface PipelineRow {
  id: string;
  name: string;
  meta: string;
  stage: 0 | 1 | 2 | 3 | 4;
  stageLabel: string;
  progress: string;
  detail: string;
  color: string;
  tone: PipelineTone;
  route: string;
  active: boolean;
}

const STAGES = ["提案", "研究驗證", "待核准", "模擬盤", "實盤"] as const;
const STAGE_BAR_PCT = [10, 34, 58, 80, 100];

const PREVIEW_PIPELINE: PipelineRow[] = [
  { id: "don4h", name: "Donchian 通道突破", meta: "BTC · 4H", stage: 3, stageLabel: "模擬盤", progress: "23/30d", detail: "模擬盤第 23 天 · 剩 7 天滿期", color: "#e8b45e", tone: "ok", route: "/demo-bot", active: true },
  { id: "tsmom", name: "時間序列動能", meta: "BTC · 1D", stage: 3, stageLabel: "模擬盤", progress: "15/30d", detail: "模擬盤第 15 天 · 回撤 -16.5%", color: "#7faee2", tone: "ok", route: "/demo-bot", active: true },
  { id: "rsi", name: "均值回歸 RSI", meta: "ETH · 1H", stage: 3, stageLabel: "模擬盤", progress: "-0.61%", detail: "模擬偏差 -0.61%（警戒 0.50%）", color: "#f59e0b", tone: "warn", route: "/demo-bot", active: true },
  { id: "ens", name: "Donchian 多週期集成", meta: "BTC · 1D", stage: 2, stageLabel: "待核准", progress: "4/4 過", detail: "驗證通過 · 待 CLI 核准部署", color: "#e8b45e", tone: "gold", route: "/strategies", active: true },
  { id: "fund", name: "資金費擁擠過濾", meta: "BTC · 4H", stage: 1, stageLabel: "研究中", progress: "優化 62%", detail: "48 組參數優化執行中", color: "#7faee2", tone: "info", route: "/optimization", active: true },
  { id: "dcm", name: "DCM 突破後回踩", meta: "BTC · 15m", stage: 1, stageLabel: "未通過", progress: "淨損 -4.6%", detail: "扣除成本後負報酬", color: "#f43f5e", tone: "fail", route: "/backtest", active: false },
  { id: "vol", name: "波動率突破", meta: "SOL · 4H · Agent", stage: 0, stageLabel: "提案", progress: "待審", detail: "Agent 策略資料夾提案", color: "#a1a1aa", tone: "muted", route: "/strategies", active: false },
  { id: "wk", name: "週末效應", meta: "BTC · 1D", stage: 0, stageLabel: "提案", progress: "佇列", detail: "待排程回測", color: "#71717a", tone: "muted", route: "/strategies", active: false },
];

function tonePillClass(tone: PipelineTone): string {
  switch (tone) {
    case "ok": return "bg-up/14 text-up";
    case "warn": return "bg-warn/14 text-warn";
    case "gold": return "bg-primary/14 text-primary";
    case "info": return "bg-info/14 text-info";
    case "fail": return "bg-down/14 text-down";
    default: return "bg-white/[0.06] text-muted-foreground";
  }
}

function toneTextClass(tone: PipelineTone): string {
  switch (tone) {
    case "warn": return "text-warn font-semibold";
    case "gold": return "text-primary font-semibold";
    case "fail": return "text-down font-semibold";
    case "ok": return "text-up font-medium";
    default: return "text-muted-foreground";
  }
}

/**
 * 策略管線卡片 (2A 定案 · 比例驅動自適應)
 * - 窄卡 (< 460px)：緊湊進度條態（< 340px 極窄收合進度條只留階段膠囊與進度）
 * - 標準卡 (460–819px)：策略名 + 5 階段軌道 + 箭頭
 * - 寬卡 (>= 820px)：策略名 + 5 階段軌道 + 右欄當前說明（避免軌道過度拉長）
 * - 扁卡 (< 200px)：自動緊縮行高
 */
export function StrategyPipelineCard({ className }: { className?: string }) {
  const registeredStrategies = useCatStore((s) => s.strategies);
  const bots = useCatStore((s) => s.bots);
  const signals = useOverviewSignals();
  const { navigate } = useRouter();

  const cardRef = useRef<HTMLDivElement>(null);
  const [dims, setDims] = useState({ width: 640, height: 280 });
  const [activeOnly, setActiveOnly] = useState(false);

  useEffect(() => {
    const el = cardRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setDims({ width: entry.contentRect.width, height: entry.contentRect.height });
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const isNarrow = dims.width < 460;
  const isSuperNarrow = dims.width < 340;
  const isUltraWide = dims.width >= 680;
  const isWide = dims.width >= 580;
  const isFlat = dims.height < 210;
  const isMicroH = dims.height < 165;

  const gridColsClass = isUltraWide
    ? "grid-cols-[minmax(200px,1fr)_minmax(0,1.3fr)_minmax(140px,0.9fr)_14px]"
    : isWide
    ? "grid-cols-[minmax(184px,1fr)_minmax(0,1.3fr)_14px]"
    : "grid-cols-[156px_minmax(0,1fr)_14px]";

  const allRows = useMemo<PipelineRow[]>(() => {
    if (signals.previewPick) return PREVIEW_PIPELINE;

    const demoRuns = signals.demoBot?.runs ?? [];
    const approvals = signals.replay?.approvals ?? [];
    const replayRuns = signals.replay?.runs ?? [];
    const catalogStrats = signals.catalog?.strategies ?? [];

    const byId = new Map<string, { id: string; name: string; version: string; origin?: string }>();
    for (const s of catalogStrats) {
      byId.set(s.id, { id: s.id, name: s.name || s.id, version: s.version, origin: s.origin });
    }
    for (const s of registeredStrategies) {
      if (!byId.has(s.strategy_id)) {
        byId.set(s.strategy_id, { id: s.strategy_id, name: s.name || s.strategy_id, version: s.version, origin: "builtin" });
      }
    }

    const result: PipelineRow[] = [];
    for (const item of byId.values()) {
      const demo = demoRuns.find((r) => r.strategy_id === item.id);
      const activeApproval = approvals.find((a) => a.strategy_id === item.id && a.state === "active");
      const replay = replayRuns.find((r) => r.strategy_id === item.id);
      const localBot = bots.find((b) => b.strategy_id === item.id);
      const isBuiltinApproved = registeredStrategies.some((s) => s.strategy_id === item.id && s.approval_state === "approved");

      if (demo) {
        const tf = formatTimeframe(demo.timeframe_ms);
        const sym = demo.inst_id?.replace("-USDT-SWAP", "") ?? "BTC";
        const isStale = demo.state === "running" && demo.stale;
        const isFailed = demo.state === "failed";
        const isRunning = demo.state === "running" && !demo.stale;
        const isAbnormalStop = demo.state === "stopped" && !isOperatorStop(demo.stop_reason);
        result.push({
          id: item.id,
          name: item.name,
          meta: `${sym} · ${tf} · OKX Demo`,
          stage: 3,
          stageLabel: isStale ? "無回應" : isFailed ? "錯誤停止" : isRunning ? "模擬盤" : isAbnormalStop ? "異常停止" : "已停止",
          progress: isStale ? "無回應" : isAbnormalStop ? (demo.stop_reason?.split(":")[0] ?? "異常停止") : `${demo.bars} bars`,
          detail: isAbnormalStop
            ? `OKX 模擬盤異常停止（${demo.stop_reason ?? "未知"}）· ${demo.bars} 根 K 線`
            : `OKX 模擬盤 · ${demo.bars} 根 K 線 · ${demo.fills} 筆成交`,
          color: isFailed ? "#f43f5e" : isStale || isAbnormalStop ? "#f59e0b" : isRunning ? "#e8b45e" : "#a1a1aa",
          tone: isFailed ? "fail" : isStale || isAbnormalStop ? "warn" : isRunning ? "ok" : "muted",
          route: "/demo-bot",
          active: isRunning || isStale || isFailed || isAbnormalStop,
        });
      } else if (activeApproval) {
        const changed = activeApproval.source === "changed";
        const passed = replay?.consistency?.passed === true;
        result.push({
          id: item.id,
          name: item.name,
          meta: `${activeApproval.inst_id.replace("-USDT-SWAP", "")} · ${formatTimeframe(activeApproval.timeframe_ms)}`,
          stage: 2,
          stageLabel: changed ? "來源已變" : "已核准",
          progress: changed ? "需重核" : passed ? "重播一致" : "可上模擬盤",
          detail: changed ? "策略原始碼已變更，核准失效" : "有效核准 · 可由 CLI 啟動模擬盤 Bot",
          color: changed ? "#f43f5e" : "#e8b45e",
          tone: changed ? "fail" : "gold",
          route: "/strategies",
          active: true,
        });
      } else if (isBuiltinApproved || localBot) {
        result.push({
          id: item.id,
          name: item.name,
          meta: `${localBot?.inst_id?.replace("-USDT-SWAP", "") ?? "BTC"} · local-sim`,
          stage: 2,
          stageLabel: "本機已核准",
          progress: localBot ? `${localBot.bars} bars` : "已登錄",
          detail: "本機合成模擬內建製品",
          color: "#7faee2",
          tone: "info",
          route: "/strategies",
          active: true,
        });
      } else if (item.origin === "folder") {
        result.push({
          id: item.id,
          name: item.name,
          meta: "strategies/ 資料夾",
          stage: 0,
          stageLabel: "提案",
          progress: "待驗證",
          detail: "尚未核准 · 可先執行回測與滾動驗證",
          color: "#a1a1aa",
          tone: "muted",
          route: "/backtest",
          active: false,
        });
      } else {
        result.push({
          id: item.id,
          name: item.name,
          meta: item.version,
          stage: 1,
          stageLabel: "研究目錄",
          progress: "僅研究",
          detail: "尚無有效核准 · 僅供研究與回測",
          color: "#7faee2",
          tone: "info",
          route: "/backtest",
          active: false,
        });
      }
    }

    return result.sort((a, b) => b.stage - a.stage || a.name.localeCompare(b.name));
  }, [signals, registeredStrategies, bots]);

  const activeCount = allRows.filter((r) => r.active).length;
  const rows = activeOnly ? allRows.filter((r) => r.active) : allRows;

  return (
    <div ref={cardRef} className={cn("flex flex-col h-full w-full select-none overflow-hidden bg-surface relative", className)}>
      <div
        data-card-subbar="true"
        className={cn(
          "flex items-center justify-between border-b border-white/[0.045] shrink-0 gap-2 cursor-grab active:cursor-grabbing",
          isFlat ? "px-3 h-8" : "px-4 h-10"
        )}
      >
        <CardHeaderTitle
          cardId="pipeline"
          title="策略研發進度"
          subtext={
            !isSuperNarrow ? (
              <span className="text-t1 font-mono text-muted-foreground leading-none tabular-nums">
                {rows.length} 策略
              </span>
            ) : undefined
          }
        />
        <CardHeaderTabs<"all" | "active">
          items={[
            { id: "all", label: "全部", count: allRows.length },
            { id: "active", label: "進行中", count: activeCount },
          ]}
          value={activeOnly ? "active" : "all"}
          onChange={(id) => setActiveOnly(id === "active")}
        />
      </div>

      {/* 寬版 5 階段表頭：去灰底與等寬字，純無襯線髮絲線（極矮卡自動收合保留空間給列表） */}
      {!isNarrow && !isMicroH && rows.length > 0 && (
        <div className={cn("grid gap-3 px-4 border-b border-white/[0.06] text-t1 font-sans text-muted-foreground/85 shrink-0", isFlat ? "py-1" : "py-2", gridColsClass)}>
          <span>策略 / 標的</span>
          <div className="grid grid-cols-5 text-center">
            {STAGES.map((label, idx) => (
              <span key={label} className={cn((idx === 2 || idx === 4) && "text-primary font-medium")}>
                {label}
              </span>
            ))}
          </div>
          {isUltraWide && <span>當前進度與狀態</span>}
          <span />
        </div>
      )}

      <div className="flex-1 min-h-0 overflow-y-auto divide-y divide-white/[0.05] custom-scrollbar pb-2">
        {rows.length === 0 ? (
          <div className="h-full flex items-center justify-center py-8 text-t2 font-sans text-muted-foreground">
            {signals.loaded ? "尚無策略紀錄" : "讀取策略研發進度中…"}
          </div>
        ) : (
          rows.map((row) => (
            <V2Tooltip key={row.id} label={row.detail} disabled={!row.detail} side="top">
              <div
                onClick={() => navigate(row.route)}
                className={cn(
                  "px-4 hover:bg-white/[0.03] transition-colors cursor-pointer items-center group",
                  isFlat ? "py-2" : "py-3",
                  isNarrow ? "grid grid-cols-[minmax(0,1fr)_auto] gap-2.5" : cn("grid gap-3", gridColsClass)
                )}
              >
              <div className="min-w-0">
                <div className="text-t3 font-medium text-foreground group-hover:text-primary transition-colors break-words leading-tight font-sans">
                  {row.name}
                </div>
                <div className="text-t1 font-mono text-muted-foreground/80 break-all mt-0.5">{row.meta}</div>
              </div>

              {isNarrow ? (
                <div className="flex items-center gap-2 text-t1 shrink-0">
                  <span className={cn("px-2 py-0.5 rounded-full font-sans leading-none font-medium", tonePillClass(row.tone))}>
                    {row.stageLabel}
                  </span>
                  {!isSuperNarrow && (
                    <span className="w-12 h-1 rounded-full bg-white/[0.08] overflow-hidden inline-block">
                      <span className="block h-full rounded-full" style={{ width: `${STAGE_BAR_PCT[row.stage]}%`, backgroundColor: row.color }} />
                    </span>
                  )}
                  <span className={cn("min-w-[40px] text-right font-mono tabular-nums", toneTextClass(row.tone))}>{row.progress}</span>
                </div>
              ) : (
                <>
                  <div className={cn("relative grid grid-cols-5 items-start pt-1", isFlat ? "h-7" : "h-8")}>
                    <span className="absolute left-[10%] right-[10%] top-[9px] h-[2px] bg-white/[0.08] rounded-full" />
                    <span
                      className="absolute left-[10%] top-[9px] h-[2px] rounded-full transition-all"
                      style={{ width: `${row.stage * 20}%`, backgroundColor: row.color }}
                    />
                    {STAGES.map((st, idx) => {
                      const isDone = idx < row.stage;
                      const isCurrent = idx === row.stage;
                      return (
                        <div key={st} className="relative z-10 flex flex-col items-center">
                          <span
                            className={cn(
                              "size-2.5 rounded-full border-2",
                              isDone && "border-transparent"
                            )}
                            style={{
                              borderColor: isDone || isCurrent ? row.color : "rgba(255,255,255,0.16)",
                              backgroundColor: isDone || isCurrent
                                ? row.color
                                : "var(--surface)",
                            }}
                          />
                          {isCurrent && (
                            <span className={cn("mt-1.5 text-t1 font-mono whitespace-nowrap leading-none tabular-nums", toneTextClass(row.tone))}>
                              {row.progress}
                            </span>
                          )}
                        </div>
                      );
                    })}
                  </div>
                  {isUltraWide && (
                    <span className="text-t2 text-muted-foreground font-sans line-clamp-2">
                      {row.detail}
                    </span>
                  )}
                  <ChevronRight className="size-3.5 text-muted-foreground/35 group-hover:text-primary transition-colors justify-self-end" />
                </>
              )}
              </div>
            </V2Tooltip>
          ))
        )}
      </div>
    </div>
  );
}
