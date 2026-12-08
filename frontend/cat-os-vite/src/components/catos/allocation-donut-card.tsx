import { positionValueUsdt } from "@/lib/format";
import { useState, useMemo, useRef, useEffect } from "react";
import { CardHeaderTitle } from "./card-header-title";
import { CardHeaderTabs } from "./card-header-tabs";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { cn } from "@/lib/utils";
import { useCatStore } from "@/state/catStore";
import type { BotControlState, DecimalString, PositionDTO, RiskStatus } from "@/contracts";
import { formatDecimal, formatRatioPct, signOf, toPlotNumber } from "@/lib/format";
import { usePortfolioDashboard } from "@/state/dashboardData";
import type { InstancesResponse } from "@/adapters/strategy-instances-adapter";
import {
  INSTANCE_STATE_LABEL,
  STRATEGY_SHORT_NAME,
  TEXT_NOT_FETCHED,
  coinOf,
  fmtPct,
  fmtUsdt,
  heldRows,
  portfolioFigures,
  strategyNotional,
} from "@/lib/portfolio-dashboard";

const COLORS = {
  position: "#e8b45e",
  second: "#7faee2",
  violet: "#8b8df8",
  budget: "#10b981",
  short: "#f43f5e",
  fee: "#71717a",
  neutral: "#a1a1aa",
  rem: "#3f3f46",
  muted: "#27272a",
};

const BOT_PALETTE = ["#e8b45e", "#7faee2", "#8b8df8", "#10b981", "#f59e0b"];

interface DonutItem {
  key: string;
  shortLabel: string;
  compactLabel?: string;
  sub: string;
  amount: DecimalString | null;
  amountStr: string;
  pct_share: number;
  color: string;
  badgeStr: string;
  compactBadge?: string;
  isLoss?: boolean;
  isMuted?: boolean;
  nearLimit?: boolean;
  hidePct?: boolean;
}

const VB_SIZE = 200;
const CX = 100;
const CY = 100;
const R = 74;
const STROKE_WIDTH = 14;
const CIRCUMFERENCE = 2 * Math.PI * R;
const SLICE_GAP = 2.6;
const HUD_INNER_WIDTH = 128;

export type DonutViewMode = "bots" | "allocation" | "delta" | "pnl" | "margin";
export type HudUnit = "pct" | "leverage" | "money";

const TABS: { id: DonutViewMode; label: string; shortLabel: string }[] = [
  { id: "bots", label: "策略", shortLabel: "策" },
  { id: "allocation", label: "幣種", shortLabel: "幣" },
  { id: "delta", label: "多空", shortLabel: "向" },
  { id: "pnl", label: "損益", shortLabel: "益" },
  { id: "margin", label: "保證金", shortLabel: "保" },
];

const VIEW_CAPTION: Record<DonutViewMode, string> = {
  bots: "依策略拆解單幣額度",
  allocation: "跨策略單幣集中度檢查",
  delta: "全帳戶淨部位價值",
  pnl: "已實現與持倉浮盈結構",
  margin: "帳戶保證金模型狀態",
};

const SHARE_CAPTION: Record<DonutViewMode, string> = {
  bots: "佔額度",
  allocation: "佔單幣上限",
  delta: "占持倉總值",
  pnl: "佔損益規模",
  margin: "",
};

const BOT_STATE_LABEL: Record<BotControlState, string> = {
  starting: "啟動中",
  running: "運行中",
  stopping: "停止中",
  completed: "已完成",
  stopped: "已停止",
  failed: "失敗",
  recovery_required: "待恢復",
};

const RISK_STATUS_CHIP: Record<RiskStatus, { label: string; className: string }> = {
  normal: { label: "正常", className: "bg-emerald-500/15 border-emerald-500/35 text-emerald-400" },
  soft_latch: { label: "軟鎖存", className: "bg-amber-500/15 border-amber-500/35 text-amber-400" },
  hard_latch: { label: "硬鎖存", className: "bg-rose-500/15 border-rose-500/35 text-rose-400" },
  missing: { label: "缺基準", className: "bg-zinc-500/15 border-zinc-500/35 text-zinc-400" },
};
const NO_OBSERVATION_CHIP = { label: "尚無觀測", className: "bg-zinc-500/15 border-zinc-500/35 text-zinc-400" };

const TEXT_UNAVAILABLE = "不適用";

const DECIMAL_STR_RE = /^[+-]?(\d+)(?:\.(\d*))?$/;

/** 純字串 BigInt 計算 max(0, cap - |used|)，維持 Decimal 精確度、不經 float */
function subtractDecimalNonNegative(
  cap: DecimalString | null | undefined,
  used: DecimalString | null | undefined,
): DecimalString | null {
  if (!cap) return null;
  const parsePart = (v: string) => {
    const t = v.trim();
    const m = DECIMAL_STR_RE.exec(t);
    if (!m) {
      if (/^[+-]?0(?:\.0*)?E[+-]?\d+$/i.test(t)) return { neg: false, int: "0", frac: "" };
      return null;
    }
    return { neg: t.startsWith("-"), int: m[1], frac: m[2] ?? "" };
  };
  const a = parsePart(cap);
  if (!a) return null;
  const b = used ? parsePart(used) : { neg: false, int: "0", frac: "" };
  if (!b) return null;
  const scale = Math.max(a.frac.length, b.frac.length);
  const aBig = BigInt(a.int + a.frac.padEnd(scale, "0"));
  const bBig = BigInt(b.int + b.frac.padEnd(scale, "0"));
  const diff = aBig > bBig ? aBig - bBig : 0n;
  if (scale === 0) return diff.toString();
  const raw = diff.toString().padStart(scale + 1, "0");
  return `${raw.slice(0, raw.length - scale)}.${raw.slice(raw.length - scale)}`;
}

function shareOf(part: DecimalString | null | undefined, whole: DecimalString | null | undefined): number {
  return sharePlot(toPlotNumber(part), toPlotNumber(whole));
}

function sharePlot(part: number, whole: number): number {
  if (!Number.isFinite(part) || !Number.isFinite(whole) || whole === 0) return 0;
  const pct = (Math.abs(part) / Math.abs(whole)) * 100;
  if (!Number.isFinite(pct)) return 0;
  return Math.min(100, Math.max(0, pct));
}

function leverageText(value: DecimalString | null | undefined): string {
  const text = formatDecimal(value, { digits: 2 });
  return text === TEXT_UNAVAILABLE ? text : `${text}x`;
}


function hudFontSize(text: string, max: number): number {
  let units = 0;
  for (const ch of text) units += /[　-鿿＀-￯]/.test(ch) ? 1 : 0.62;
  if (units === 0) return max;
  return Math.max(9, Math.min(max, Math.floor(HUD_INNER_WIDTH / units)));
}

function nextHudUnit(unit: HudUnit): HudUnit {
  return unit === "pct" ? "leverage" : unit === "leverage" ? "money" : "pct";
}

interface PortfolioDonutView {
  items: DonutItem[];
  hudValue: string;
  hudSub: string;
  hudColor: string;
  hudUnavailable: boolean;
  topRight: string;
  foot: string;
  chip: { label: string; className: string };
  chipTooltip: string;
  kpi: {
    left: { label: string; meta: string; value: string; sub: string; valueTone: string };
    right: { label: string; meta: string; value: string; sub: string; valueTone: string };
  };
}

const NA_ITEM = (label: string, sub: string): DonutItem => ({
  key: "na",
  shortLabel: label,
  compactLabel: label,
  sub,
  amount: null,
  amountStr: TEXT_NOT_FETCHED,
  pct_share: 0,
  color: COLORS.neutral,
  badgeStr: TEXT_NOT_FETCHED,
  isMuted: true,
  hidePct: true,
});

/** 四大策略組合（OKX 模擬盤）的五個分頁；只用帳本與帳戶快照，拿不到就顯示「未取得」 */
function buildPortfolioDonut(data: InstancesResponse | null, viewMode: DonutViewMode, hudUnit: HudUnit, loadError: string | null): PortfolioDonutView {
  const fig = data ? portfolioFigures(data) : null;
  const acc = data?.account ?? null;
  const equity = fig?.equity ?? null;
  const gross = fig?.grossNotional ?? null;
  const lev = fig?.effectiveLeverage ?? null;
  const levText = lev !== null ? `${lev.toFixed(2)}x` : TEXT_NOT_FETCHED;
  const capPct = fig?.singleCoinCapPct ?? null;
  const coinCap = equity !== null && capPct !== null ? (equity * capPct) / 100 : null;

  const chip = !data
    ? { label: loadError ? "讀取失敗" : "讀取中", className: "bg-zinc-500/15 border-zinc-500/35 text-zinc-400" }
    : data.kill_switch_engaged
    ? { label: "總開關鎖住", className: "bg-rose-500/15 border-rose-500/35 text-rose-400" }
    : data.disaster_latched
    ? { label: "災難日損鎖住", className: "bg-rose-500/15 border-rose-500/35 text-rose-400" }
    : !acc
    ? { label: "無帳戶快照", className: "bg-zinc-500/15 border-zinc-500/35 text-zinc-400" }
    : { label: "正常", className: "bg-emerald-500/15 border-emerald-500/35 text-emerald-400" };
  const chipTooltip = data
    ? [
        data.kill_switch_engaged ? "共用 Kill-Switch 已觸發" : "Kill-Switch 未觸發",
        data.disaster_latched ? "災難日損已鎖存" : `災難日損門檻 -${fig?.disasterPct ?? "?"}%`,
        `單幣方向上限 ${capPct ?? "?"}% 權益`,
      ].join(" · ")
    : loadError ?? "讀取四大策略帳本中";

  let items: DonutItem[] = [];
  let hudValue = TEXT_NOT_FETCHED;
  let hudSub = "";
  let hudColor = "#f8fafc";
  let topRight = "";
  let foot = "";

  if (viewMode === "bots") {
    const rows: DonutItem[] = (data?.instances ?? []).map((inst, idx) => {
      const n = strategyNotional(inst, acc?.marks);
      const isZero = n === 0;
      return {
        key: `pf:${inst.strategy_id}`,
        shortLabel: inst.meta?.name ?? inst.label,
        compactLabel: STRATEGY_SHORT_NAME[inst.strategy_id] ?? inst.strategy_id,
        sub: inst.strategy_id,
        amount: null,
        amountStr: n === null ? TEXT_NOT_FETCHED : fmtUsdt(n) ?? TEXT_NOT_FETCHED,
        pct_share: n !== null && gross ? sharePlot(n, gross) : 0,
        color: isZero ? COLORS.rem : BOT_PALETTE[idx % BOT_PALETTE.length],
        badgeStr: `${INSTANCE_STATE_LABEL[inst.state] ?? inst.state} · ${inst.alloc_pct}% · ${inst.multiplier}x`,
        compactBadge: INSTANCE_STATE_LABEL[inst.state] ?? inst.state,
        isMuted: isZero || inst.state === "stopped",
      };
    });
    items = rows.length ? rows : [NA_ITEM("尚無策略", "實例")];
    topRight = `資金已分配 ${fig?.allocUsedPct ?? "?"}%`;
    foot = `有效槓桿 ${levText} · 合約槓桿 ${fig?.contractLeverage ?? "?"}x`;
    if (hudUnit === "pct") {
      hudValue = fig?.allocUsedPct !== null && fig?.allocUsedPct !== undefined ? `${Math.round(fig.allocUsedPct)}%` : TEXT_NOT_FETCHED;
      hudSub = "資金已分配給策略";
    } else if (hudUnit === "leverage") {
      hudValue = levText;
      hudSub = "有效槓桿（持倉價值／權益）";
    } else {
      hudValue = fmtUsdt(gross, { digits: 0 }) ?? TEXT_NOT_FETCHED;
      hudSub = "帳戶持倉總值";
    }
  } else if (viewMode === "allocation") {
    const held = data ? heldRows(data) : [];
    const spotCcy = new Set((acc?.spot ?? []).map((a) => `${a.ccy}-USDT`));
    items = held.map((r, idx) => {
      const isSpot = spotCcy.has(r.inst_id);
      const spot = isSpot ? acc?.spot.find((a) => `${a.ccy}-USDT` === r.inst_id) : undefined;
      const value = isSpot ? toPlotNumber(spot?.eq_usd ?? null) : Math.abs(toPlotNumber(r.position?.notional_usdt ?? null));
      const share = coinCap ? sharePlot(value, coinCap) : 0;
      const side = isSpot ? "Spot" : toPlotNumber(r.qty) > 0 ? "Long" : "Short";
      return {
        key: `pfc:${r.inst_id}`,
        shortLabel: r.inst_id,
        compactLabel: coinOf(r.inst_id),
        sub: `${r.shares.length} 策略`,
        amount: null,
        amountStr: Number.isFinite(value) ? `${fmtUsdt(value)}${isSpot ? " USD" : ""}` : TEXT_NOT_FETCHED,
        pct_share: share,
        color: BOT_PALETTE[idx % BOT_PALETTE.length],
        badgeStr: `${side} · ${r.shares.length > 1 ? `${r.shares.length} 策略疊加` : STRATEGY_SHORT_NAME[r.shares[0]?.strategy_id ?? ""] ?? "帳戶"}`,
        compactBadge: side,
        nearLimit: share >= 80,
      };
    });
    if (!items.length) items = [NA_ITEM(acc ? "目前沒有持倉" : "尚無帳戶快照", "合約")];
    const maxShare = items.reduce((m, i) => Math.max(m, i.pct_share), 0);
    topRight = `單幣上限 ${capPct ?? "?"}% 權益`;
    foot = coinCap !== null ? `單幣上限 ${fmtUsdt(coinCap, { digits: 0 })} · 帳戶持倉 ${held.length} 筆` : "單幣上限未取得";
    hudValue = coinCap !== null && items[0]?.key !== "na" ? `${Math.round(maxShare)}%` : TEXT_NOT_FETCHED;
    hudSub = "最集中幣種占單幣上限";
  } else if (viewMode === "delta") {
    const pos = acc?.positions ?? [];
    let longV = 0;
    let shortV = 0;
    const deltaValue = new Map<string, number>();
    items = pos
      .filter((p) => toPlotNumber(p.qty) !== 0)
      .map((p) => {
        const v = Math.abs(toPlotNumber(p.notional_usdt));
        const isLong = toPlotNumber(p.qty) > 0;
        if (isLong) longV += v; else shortV += v;
        deltaValue.set(`pfd:${p.inst_id}`, v);
        return {
          key: `pfd:${p.inst_id}`,
          shortLabel: `${coinOf(p.inst_id)} ${isLong ? "Long" : "Short"}`,
          compactLabel: `${coinOf(p.inst_id)} ${isLong ? "多" : "空"}`,
          sub: isLong ? "LONG" : "SHORT",
          amount: null,
          amountStr: fmtUsdt(v) ?? TEXT_NOT_FETCHED,
          pct_share: 0,
          color: isLong ? COLORS.budget : COLORS.short,
          badgeStr: isLong ? "Long" : "Short",
          compactBadge: isLong ? "LONG" : "SHORT",
          isLoss: !isLong,
        };
      });
    const tot = longV + shortV;
    items = items.map((i) => ({ ...i, pct_share: tot ? sharePlot(deltaValue.get(i.key) ?? 0, tot) : 0 }));
    if (!items.length) items = [NA_ITEM(acc ? "Flat · 無永續部位" : "尚無帳戶快照", "FLAT")];
    const longDom = longV >= shortV;
    topRight = tot ? `多 ${fmtUsdt(longV, { digits: 0 })} · 空 ${fmtUsdt(shortV, { digits: 0 })}` : "無永續部位";
    foot = `淨部位 ${fmtUsdt(longV - shortV, { sign: true, digits: 0 }) ?? TEXT_NOT_FETCHED}（不含現貨）`;
    if (tot) {
      hudColor = longDom ? "#10b981" : "#f43f5e";
      if (hudUnit === "money") {
        hudValue = fmtUsdt(longV - shortV, { sign: true, digits: 0 }) ?? TEXT_NOT_FETCHED;
        hudSub = "淨多空價值";
      } else if (hudUnit === "leverage") {
        hudValue = levText;
        hudSub = "有效槓桿";
      } else {
        hudValue = `${Math.round((Math.max(longV, shortV) / tot) * 100)}% ${longDom ? "多" : "空"}`;
        hudSub = "多空方向佔比";
      }
    } else {
      hudValue = acc ? "空倉" : TEXT_NOT_FETCHED;
      hudSub = "無永續部位";
      hudColor = "#a1a1aa";
    }
  } else if (viewMode === "pnl") {
    const upl = fig?.upl ?? null;
    const fees = fig?.fees ?? null;
    const funding = fig?.funding ?? null;
    const parts = [upl, funding, fees].map((v) => (v === null ? 0 : Math.abs(v)));
    const total = parts[0] + parts[1] + parts[2];
    items = [
      { key: "upl", shortLabel: "未實現 PnL", compactLabel: "未實現", sub: "UNREALIZED", amount: null, amountStr: fmtUsdt(upl, { sign: true }) ?? TEXT_NOT_FETCHED, pct_share: sharePlot(parts[0], total), color: upl !== null && upl < 0 ? COLORS.short : COLORS.position, badgeStr: "持倉浮動", compactBadge: "浮動", isLoss: (upl ?? 0) < 0 },
      { key: "funding", shortLabel: "資金費累計", compactLabel: "資金費", sub: "FUNDING", amount: null, amountStr: fmtUsdt(funding, { sign: true }) ?? TEXT_NOT_FETCHED, pct_share: sharePlot(parts[1], total), color: funding !== null && funding < 0 ? COLORS.short : COLORS.budget, badgeStr: "已對帳帳單", compactBadge: "資金費", isLoss: (funding ?? 0) < 0 },
      { key: "fees", shortLabel: "手續費累計", compactLabel: "手續費", sub: "FEE", amount: null, amountStr: fees !== null ? `-${fmtUsdt(fees)}` : TEXT_NOT_FETCHED, pct_share: sharePlot(parts[2], total), color: COLORS.fee, badgeStr: `${fig?.ordersCount ?? "?"} 筆委託`, compactBadge: "成本", isLoss: (fees ?? 0) > 0, isMuted: true },
    ];
    const dayPnl = fig?.dayPnl ?? null;
    hudValue = fmtUsdt(dayPnl, { sign: true }) ?? TEXT_NOT_FETCHED;
    hudColor = dayPnl === null ? "#71717a" : dayPnl > 0 ? "#10b981" : dayPnl < 0 ? "#f43f5e" : "#f8fafc";
    hudSub = dayPnl === null ? "今日基準未建立" : `今日 ${fmtPct(fig?.dayPct ?? null, { sign: true })}`;
    topRight = dayPnl === null ? "今日基準未建立" : `今日 ${fmtUsdt(dayPnl, { sign: true })}`;
    foot = fig?.baseline !== null && fig?.baseline !== undefined ? `今日基準 ${fmtUsdt(fig.baseline)}` : "今日基準未建立";
  } else {
    const usage = fig?.marginUsagePct ?? null;
    const imr = fig?.imr ?? null;
    items = acc
      ? [
          { key: "imr", shortLabel: "已用保證金", compactLabel: "已用", sub: "IMR", amount: null, amountStr: fmtUsdt(imr) ?? TEXT_NOT_FETCHED, pct_share: usage ?? 0, color: COLORS.position, badgeStr: fmtPct(usage) ?? TEXT_NOT_FETCHED, compactBadge: "已用" },
          { key: "free", shortLabel: "可用餘額", compactLabel: "可用", sub: "AVAIL", amount: null, amountStr: fmtUsdt(fig?.availUsdt ?? null) ?? TEXT_NOT_FETCHED, pct_share: usage !== null ? Math.max(0, 100 - usage) : 0, color: COLORS.rem, badgeStr: "USDT", compactBadge: "可用", isMuted: true },
        ]
      : [NA_ITEM("尚無帳戶快照", "保證金")];
    hudValue = usage !== null ? `${usage.toFixed(1)}%` : TEXT_NOT_FETCHED;
    hudSub = "保證金使用率";
    hudColor = usage !== null && usage >= 50 ? "#f59e0b" : "#f8fafc";
    topRight = fig?.mgnRatio !== null && fig?.mgnRatio !== undefined ? `維持保證金率 ${fig.mgnRatio.toFixed(1)}x` : TEXT_NOT_FETCHED;
    foot = `cross 全倉 · 合約槓桿 ${fig?.contractLeverage ?? "?"}x`;
  }

  const kpi =
    viewMode === "pnl"
      ? {
          left: { label: "今日損益", meta: fmtPct(fig?.dayPct ?? null, { sign: true }) ?? TEXT_NOT_FETCHED, value: fmtUsdt(fig?.dayPnl ?? null, { sign: true }) ?? TEXT_NOT_FETCHED, sub: fig?.taipeiDay ? `台北日 ${fig.taipeiDay}` : "基準未建立", valueTone: (fig?.dayPnl ?? 0) > 0 ? "text-emerald-400" : (fig?.dayPnl ?? 0) < 0 ? "text-rose-400" : "text-foreground" },
          right: { label: "未實現 / 資金費", meta: "帳戶合計", value: fmtUsdt(fig?.upl ?? null, { sign: true }) ?? TEXT_NOT_FETCHED, sub: `資金費 ${fmtUsdt(fig?.funding ?? null, { sign: true }) ?? TEXT_NOT_FETCHED}`, valueTone: "text-foreground" },
        }
      : viewMode === "margin"
      ? {
          left: { label: "保證金使用率", meta: "OKX 帳戶", value: fmtPct(fig?.marginUsagePct ?? null) ?? TEXT_NOT_FETCHED, sub: `已用 ${fmtUsdt(fig?.imr ?? null) ?? TEXT_NOT_FETCHED}`, valueTone: "text-foreground" },
          right: { label: "維持保證金", meta: "MMR", value: fmtUsdt(fig?.mmr ?? null) ?? TEXT_NOT_FETCHED, sub: `保證金率 ${fig?.mgnRatio !== null && fig?.mgnRatio !== undefined ? `${fig.mgnRatio.toFixed(1)}x` : TEXT_NOT_FETCHED}`, valueTone: "text-foreground" },
        }
      : {
          left: { label: "帳戶持倉總值", meta: `有效槓桿 ${levText}`, value: fmtUsdt(gross) ?? TEXT_NOT_FETCHED, sub: equity !== null ? `權益 ${fmtUsdt(equity, { digits: 0 })}` : TEXT_NOT_FETCHED, valueTone: "text-foreground" },
          right: { label: "可分配資金", meta: `已分配 ${fig?.allocUsedPct ?? "?"}%`, value: fig?.allocUsedPct !== null && fig?.allocUsedPct !== undefined ? `${Math.max(0, 100 - fig.allocUsedPct)}%` : TEXT_NOT_FETCHED, sub: `單幣上限 ${capPct ?? "?"}% 權益`, valueTone: "text-foreground" },
        };

  return {
    items,
    hudValue,
    hudSub,
    hudColor,
    hudUnavailable: !data || (!acc && viewMode !== "bots"),
    topRight,
    foot,
    chip,
    chipTooltip,
    kpi,
  };
}

/**
 * 曝險額度卡片 (1A 定案 · 比例驅動全形態自適應)
 * - 直式/窄高比例：自動切換為 Y 版經典上下排佈（上居中大圓環、下滿寬明細列）
 * - 超扁橫條：左小圓環＋右側 2 欄緊湊網格（一次看清不捲動）
 * - 標準／寬大橫式：圓環與明細尺寸隨容器實測寬高自由放大縮小，無硬性尺寸死鎖
 */
export function AllocationDonutCard({ className }: { className?: string }) {
  const [viewMode, setViewMode] = useState<DonutViewMode>("bots");
  const [hudUnit, setHudUnit] = useState<HudUnit>("pct");
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const [dimensions, setDimensions] = useState({ width: 580, height: 260 });

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setDimensions({
          width: entry.contentRect.width,
          height: entry.contentRect.height,
        });
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const { width: cardW, height: cardH } = dimensions;
  // 依容器寬高比自動判定三種形態
  const isVertical = (cardW < 450 && cardH >= 285) || (cardH >= 320 && cardH / Math.max(1, cardW) >= 0.78);
  const isFlat = !isVertical && cardH < 195;
  const isNarrow = cardW < 460;
  const isSuperNarrow = cardW < 340;
  const isLarge = !isVertical && !isFlat && cardW >= 740 && cardH >= 280;

  // 圓環動態直徑（方案 B：拿掉上下廢帶，讓圓環吃滿卡片垂直空間）
  const donutSizePx = useMemo(() => {
    if (isVertical) {
      return Math.round(Math.max(118, Math.min(220, cardW * 0.54, (cardH - 110) * 0.46)));
    }
    if (isFlat) {
      return Math.round(Math.max(92, Math.min(138, cardH - 46, cardW * 0.28)));
    }
    const availH = cardH - 76;
    const availW = cardW * 0.34;
    return Math.round(Math.max(120, Math.min(248, availH, availW)));
  }, [isVertical, isFlat, cardW, cardH]);

  const pf = usePortfolioDashboard();
  const risk = useCatStore((s) => s.risk);
  const summary = useCatStore((s) => s.summary);
  const killSwitch = useCatStore((s) => s.killSwitch);
  const bots = useCatStore((s) => s.bots);
  const positions = useCatStore((s) => s.positions);
  const connectionStatus = useCatStore((s) => s.connection.status);

  const modeNotOpen = connectionStatus === "mode_not_open";
  const unavailableSub = modeNotOpen ? "v1 僅提供 local-sim" : "啟動模擬 run 後啟用";

  const derived = risk?.derived ?? null;
  const limits = risk?.limits ?? killSwitch?.default_limits ?? null;
  const notional = derived?.notional ?? null;
  const exposureBudget = derived?.exposure_budget ?? null;
  const symbolBudget = derived?.symbol_budget ?? null;
  const effectiveLeverage = derived?.effective_leverage ?? null;

  const capBudget = symbolBudget ?? exposureBudget;
  const capShare = shareOf(notional, capBudget);

  const posByBot = useMemo(() => {
    const map = new Map<string, PositionDTO>();
    for (const p of positions) map.set(p.bot_id, p);
    return map;
  }, [positions]);

  const leverageLimitText = limits ? `${formatDecimal(limits.leverage, { digits: 1 })}x` : TEXT_UNAVAILABLE;
  const symbolShareText = limits ? formatRatioPct(limits.symbol_share, { sign: false }) : TEXT_UNAVAILABLE;
  const softLossText = limits ? formatRatioPct(limits.soft_loss, { sign: false }) : TEXT_UNAVAILABLE;
  const hardLossText = limits ? formatRatioPct(limits.hard_loss, { sign: false }) : TEXT_UNAVAILABLE;

  const unavailableItems: DonutItem[] = useMemo(() => [
    {
      key: "cfg-lev",
      shortLabel: "帳戶有效槓桿上限",
      compactLabel: "槓桿上限",
      sub: "預設上限",
      amount: null,
      amountStr: leverageLimitText,
      pct_share: 0,
      color: COLORS.position,
      badgeStr: "全帳戶",
      isMuted: true,
      hidePct: true,
    },
    {
      key: "cfg-sym",
      shortLabel: "單一幣種預算占比",
      compactLabel: "單幣上限",
      sub: "集中度限制",
      amount: null,
      amountStr: symbolShareText,
      pct_share: 0,
      color: COLORS.second,
      badgeStr: "單幣上限",
      isMuted: true,
      hidePct: true,
    },
    {
      key: "cfg-loss",
      shortLabel: "日損風控鎖存門檻",
      compactLabel: "日損鎖存",
      sub: "Soft / Hard",
      amount: null,
      amountStr: `${softLossText} / ${hardLossText}`,
      pct_share: 0,
      color: COLORS.rem,
      badgeStr: "人工解除",
      isMuted: true,
      hidePct: true,
    },
  ], [leverageLimitText, symbolShareText, softLossText, hardLossText]);

  const remainingBudget = useMemo(
    () => subtractDecimalNonNegative(capBudget, notional),
    [capBudget, notional],
  );

  const remainingItem: DonutItem = useMemo(() => ({
    key: "remaining",
    shortLabel: "剩餘可用額度",
    compactLabel: "剩餘額度",
    sub: symbolBudget ? "距單幣上限" : "距總預算",
    amount: remainingBudget,
    amountStr: remainingBudget !== null ? formatDecimal(remainingBudget, { prefix: "$" }) : TEXT_UNAVAILABLE,
    pct_share: Math.max(0, 100 - capShare),
    color: COLORS.rem,
    badgeStr: symbolBudget ? "單幣緩衝" : "緩衝",
    compactBadge: "緩衝",
    isMuted: true,
  }), [symbolBudget, capShare, remainingBudget]);

  const botItems: DonutItem[] = useMemo(() => {
    if (!risk) return unavailableItems;
    const rows: DonutItem[] = [];

    bots.forEach((bot, idx) => {
      const pos = posByBot.get(bot.bot_id) ?? null;
      const posSign = signOf(pos?.position ?? bot.position);
      const hasPos = posSign === "positive" || posSign === "negative";
      const isShort = posSign === "negative";
      const botNotional = pos?.notional ?? null;
      const share = shareOf(botNotional, capBudget);
      const sym = (pos?.inst_id ?? bot.inst_id ?? "").replace("-USDT-SWAP", "");
      const posBadge = hasPos && (pos?.position ?? bot.position)
        ? `${sym ? `${sym} ` : ""}${isShort ? "Short" : "Long"}`
        : BOT_STATE_LABEL[bot.state] ?? bot.state;

      const isZero = posSign === "zero";
      rows.push({
        key: `bot:${bot.bot_id}`,
        shortLabel: bot.strategy_name || bot.bot_id,
        compactLabel: bot.bot_id,
        sub: bot.bot_id,
        amount: botNotional,
        amountStr: positionValueUsdt(isZero ? "0" : botNotional),
        pct_share: isZero ? 0 : share,
        color: isZero ? COLORS.rem : BOT_PALETTE[idx % BOT_PALETTE.length],
        badgeStr: isZero ? `${sym ? `${sym} ` : ""}空手` : posBadge,
        compactBadge: isZero ? "空手" : posBadge,
        isMuted: isZero,
      });
    });

    if (rows.length === 0) {
      rows.push({
        key: "no-bots",
        shortLabel: "尚無策略實例",
        compactLabel: "無實例",
        sub: "實例",
        amount: null,
        amountStr: TEXT_UNAVAILABLE,
        pct_share: 0,
        color: COLORS.neutral,
        badgeStr: "未啟用",
        isMuted: true,
        hidePct: true,
      });
    }

    rows.push(remainingItem);
    return rows;
  }, [risk, unavailableItems, bots, posByBot, notional, capBudget, remainingItem]);

  const allocationItems: DonutItem[] = useMemo(() => {
    if (!risk) return unavailableItems;

    const byInst = new Map<string, { botCount: number; openPositions: PositionDTO[] }>();
    for (const bot of bots) {
      const inst = bot.inst_id ?? "未指定合約";
      const entry = byInst.get(inst) ?? { botCount: 0, openPositions: [] };
      entry.botCount += 1;
      byInst.set(inst, entry);
    }
    for (const p of positions) {
      const inst = p.inst_id ?? p.symbol ?? "未指定合約";
      const entry = byInst.get(inst) ?? { botCount: 0, openPositions: [] };
      const s = signOf(p.position);
      if (s === "positive" || s === "negative") entry.openPositions.push(p);
      byInst.set(inst, entry);
    }

    const rows: DonutItem[] = [];
    let colorIdx = 0;

    for (const [inst, info] of byInst.entries()) {
      const openCount = info.openPositions.length;
      let instNotional: DecimalString | null = null;
      let pct = 0;
      if (openCount === 0) {
        instNotional = null;
        pct = 0;
      } else if (openCount === 1) {
        instNotional = info.openPositions[0].notional;
        pct = shareOf(instNotional, capBudget);
      } else {
        const plotSum = info.openPositions.reduce((acc, p) => {
          const n = toPlotNumber(p.notional);
          return acc + (Number.isFinite(n) ? Math.abs(n) : 0);
        }, 0);
        pct = sharePlot(plotSum, toPlotNumber(capBudget));
      }

      const isZero = openCount === 0;
      const color = isZero ? COLORS.rem : BOT_PALETTE[colorIdx++ % BOT_PALETTE.length];
      rows.push({
        key: `inst:${inst}`,
        shortLabel: inst,
        compactLabel: inst.replace("-USDT-SWAP", ""),
        sub: `${info.botCount} 策略`,
        amount: instNotional,
        amountStr: isZero ? "0.00 USDT" : instNotional ? positionValueUsdt(instNotional) : `${openCount} 筆持倉`,
        pct_share: pct,
        color,
        badgeStr: isZero ? `空手 (${info.botCount} 策略)` : openCount > 1 ? `${openCount} 策略疊加` : leverageText(effectiveLeverage),
        compactBadge: isZero ? "空手" : `${openCount} 筆`,
        isMuted: isZero,
        nearLimit: !isZero && pct >= 80,
      });
    }

    rows.push(remainingItem);
    return rows;
  }, [risk, unavailableItems, bots, positions, notional, capBudget, capShare, effectiveLeverage, remainingItem]);

  const deltaItems: DonutItem[] = useMemo(() => {
    if (!risk) return unavailableItems;
    const open = positions.filter((p) => {
      const sign = signOf(p.position);
      return sign === "positive" || sign === "negative";
    });
    if (open.length === 0) {
      return [{
        key: "flat",
        shortLabel: "Flat",
        compactLabel: "空倉",
        sub: "FLAT",
        amount: null,
        amountStr: "$0.00",
        pct_share: 100,
        color: COLORS.rem,
        badgeStr: "無方向",
        isMuted: true,
        hidePct: true,
      }];
    }
    const gross = open.reduce((acc, p) => {
      const n = toPlotNumber(p.notional);
      return acc + (Number.isFinite(n) ? Math.abs(n) : 0);
    }, 0);
    return open.map((p: PositionDTO) => {
      const isLong = signOf(p.position) === "positive";
      const name = p.inst_id ? p.inst_id.replace("-USDT-SWAP", "") : p.bot_id;
      return {
        key: `pos:${p.bot_id}:${p.inst_id ?? ""}`,
        shortLabel: `${p.bot_id} · ${name} ${isLong ? "Long" : "Short"}`,
        compactLabel: `${p.bot_id} ${isLong ? "多" : "空"}`,
        sub: isLong ? "LONG" : "SHORT",
        amount: p.notional,
        amountStr: positionValueUsdt(p.notional),
        pct_share: sharePlot(toPlotNumber(p.notional), gross),
        color: isLong ? COLORS.budget : COLORS.short,
        badgeStr: isLong ? "Long" : "Short",
        compactBadge: isLong ? "LONG" : "SHORT",
        isLoss: !isLong,
      };
    });
  }, [risk, unavailableItems, positions]);

  const pnlItems: DonutItem[] = useMemo(() => {
    if (!summary) return unavailableItems;
    const realized = summary.realized_pnl;
    const unrealized = summary.unrealized_pnl;
    const fees = summary.fees;
    const parts = [unrealized, realized, fees].map((v) => {
      const n = toPlotNumber(v);
      return Number.isFinite(n) ? Math.abs(n) : 0;
    });
    const total = parts[0] + parts[1] + parts[2];
    const toneColor = (v: DecimalString, positiveColor: string) => {
      const s = signOf(v);
      return s === "positive" ? positiveColor : s === "negative" ? COLORS.short : COLORS.neutral;
    };
    const feeSign = signOf(fees);
    const feeFormatted = formatDecimal(fees, { prefix: "$" });
    const feeStr = feeSign === "positive" ? `-${feeFormatted}` : feeFormatted;
    return [
      {
        key: "unrealized",
        shortLabel: "未實現浮盈",
        compactLabel: "未實現",
        sub: "UNREALIZED",
        amount: unrealized,
        amountStr: formatDecimal(unrealized, { sign: true, prefix: "$" }),
        pct_share: sharePlot(parts[0], total),
        color: toneColor(unrealized, COLORS.position),
        badgeStr: "持倉浮動",
        compactBadge: "浮動",
        isLoss: signOf(unrealized) === "negative",
      },
      {
        key: "realized",
        shortLabel: "已實現 PnL",
        compactLabel: "已實現",
        sub: "REALIZED",
        amount: realized,
        amountStr: formatDecimal(realized, { sign: true, prefix: "$" }),
        pct_share: sharePlot(parts[1], total),
        color: toneColor(realized, COLORS.budget),
        badgeStr: "已結算",
        compactBadge: "已結",
        isLoss: signOf(realized) === "negative",
      },
      {
        key: "fees",
        shortLabel: "手續費成本",
        compactLabel: "手續費",
        sub: "FEE",
        amount: fees,
        amountStr: feeStr,
        pct_share: sharePlot(parts[2], total),
        color: COLORS.fee,
        badgeStr: "累計成本",
        compactBadge: "成本",
        isLoss: feeSign !== "zero",
        isMuted: true,
      },
    ];
  }, [summary, unavailableItems]);

  const marginItems: DonutItem[] = useMemo(() => {
    if (!risk) return unavailableItems;
    const marginOk = risk.snapshot?.margin_ok;
    const verdict = marginOk === undefined ? TEXT_UNAVAILABLE : marginOk ? "通過" : "未通過";
    return [{
      key: "margin_ok",
      shortLabel: `保證金檢查：${verdict}`,
      compactLabel: "保證金",
      sub: "margin_ok",
      amount: null,
      amountStr: verdict,
      pct_share: 100,
      color: marginOk === false ? COLORS.short : COLORS.rem,
      badgeStr: "local-sim 無保證金模型",
      compactBadge: verdict,
      isLoss: marginOk === false,
      isMuted: marginOk !== false,
      hidePct: true,
    }];
  }, [risk, unavailableItems]);

  const pfView = useMemo(
    () => (pf ? buildPortfolioDonut(pf.data, viewMode, hudUnit, pf.error) : null),
    [pf, viewMode, hudUnit]
  );

  const currentItems = pfView ? pfView.items : viewMode === "bots"
    ? botItems
    : viewMode === "allocation"
    ? allocationItems
    : viewMode === "delta"
    ? deltaItems
    : viewMode === "pnl"
    ? pnlItems
    : marginItems;

  const activeHoverItem = hoveredIndex !== null ? currentItems[hoveredIndex] ?? null : null;

  const statusChip = pfView ? pfView.chip : risk ? RISK_STATUS_CHIP[risk.derived.status] ?? NO_OBSERVATION_CHIP : NO_OBSERVATION_CHIP;
  const statusTooltip = pfView
    ? pfView.chipTooltip
    : risk
    ? [risk.derived.can_increase ? "可增倉" : "禁增倉", risk.reasons.join(",")].filter(Boolean).join(" · ")
    : unavailableSub;

  const canToggleUnit = viewMode === "bots" || viewMode === "allocation" || viewMode === "delta";

  const topRightSummary = useMemo(() => {
    if (pfView) return pfView.topRight;
    if (viewMode === "pnl") {
      if (!summary) return "尚未啟動";
      return `風控期間 ${formatDecimal(summary.period_pnl, { sign: true, prefix: "$" })}`;
    }
    if (!risk) return `上限 ${leverageLimitText} · 單幣 ${symbolShareText}`;
    if (viewMode === "margin") return "local-sim 無模型";
    if (viewMode === "delta") {
      const dirSign = signOf(risk.snapshot?.position ?? null);
      const dir = dirSign === "positive" ? "淨多" : dirSign === "negative" ? "淨空" : "空倉";
      return `${dir} · ${leverageText(effectiveLeverage)}`;
    }
    const singleCap = limits && risk.derived.exposure_budget && risk.derived.symbol_budget
      ? `${(toPlotNumber(limits.leverage) * toPlotNumber(limits.symbol_share)).toFixed(2)}x`
      : leverageLimitText;
    return `${leverageText(effectiveLeverage)} / ${singleCap}`;
  }, [pfView, viewMode, summary, risk, effectiveLeverage, limits, leverageLimitText, symbolShareText]);

  const renderDonut = () => {
    let accumulatedArc = 0;

    let hudValue = "";
    let hudSub = "";
    let hudValueColor = "#f8fafc";

    const hudUnavailable = pfView ? pfView.hudUnavailable : viewMode === "pnl" ? summary === null : risk === null;
    if (pfView) {
      hudValue = pfView.hudValue;
      hudSub = pfView.hudSub;
      hudValueColor = pfView.hudUnavailable ? "#71717a" : pfView.hudColor;
    } else if (hudUnavailable) {
      hudValue = modeNotOpen ? "未開放" : "0%";
      hudSub = modeNotOpen ? "v1 僅 local-sim" : "尚無風控觀測";
      hudValueColor = "#71717a";
    } else if (viewMode === "bots" || viewMode === "allocation") {
      if (hudUnit === "pct") {
        hudValue = `${Math.round(capShare)}%`;
        hudSub = viewMode === "allocation" ? "單幣集中度" : symbolBudget ? "單幣上限已用" : "總預算已用";
      } else if (hudUnit === "leverage") {
        hudValue = leverageText(effectiveLeverage);
        hudSub = `有效槓桿 · 上限 ${leverageLimitText}`;
      } else {
        hudValue = formatDecimal(notional, { prefix: "$" });
        hudSub = "含掛單最大部位價值";
      }
    } else if (viewMode === "delta") {
      const open = positions.filter((p) => {
        const s = signOf(p.position);
        return s === "positive" || s === "negative";
      });
      if (open.length === 0) {
        hudValue = "空倉";
        hudSub = "無淨部位";
        hudValueColor = "#a1a1aa";
      } else {
        let longPlot = 0;
        let shortPlot = 0;
        for (const p of open) {
          const n = Math.abs(toPlotNumber(p.notional));
          if (!Number.isFinite(n)) continue;
          if (signOf(p.position) === "positive") longPlot += n;
          else shortPlot += n;
        }
        const totalPlot = longPlot + shortPlot;
        const isLongDom = longPlot >= shortPlot;
        const domPct = totalPlot > 0 ? Math.round((Math.max(longPlot, shortPlot) / totalPlot) * 100) : 0;
        hudValueColor = isLongDom ? "#10b981" : "#f43f5e";
        if (hudUnit === "pct") {
          hudValue = `${domPct}% ${isLongDom ? "多" : "空"}`;
          hudSub = "多空方向佔比";
        } else if (hudUnit === "leverage") {
          hudValue = leverageText(effectiveLeverage);
          hudSub = isLongDom ? "偏多有效槓桿" : "偏空有效槓桿";
        } else {
          hudValue = formatDecimal(notional, { prefix: "$" });
          hudSub = "含掛單最大部位價值";
        }
      }
    } else if (viewMode === "pnl") {
      const pnl = summary?.period_pnl ?? null;
      const ratio = summary?.period_pnl_ratio ?? null;
      const s = signOf(pnl);
      hudValue = formatDecimal(pnl, { sign: true, prefix: "$" });
      hudValueColor = s === "positive" ? "#10b981" : s === "negative" ? "#f43f5e" : "#f8fafc";
      hudSub = `風控期間 ${formatRatioPct(ratio)}`;
    } else {
      const marginOk = risk?.snapshot?.margin_ok;
      hudValue = marginOk === undefined ? TEXT_UNAVAILABLE : marginOk ? "通過" : "未通過";
      hudValueColor = marginOk === false ? "#f43f5e" : "#a1a1aa";
      hudSub = "local-sim 無保證金模型";
    }

    const shareCaption = SHARE_CAPTION[viewMode];
    const compactHud = donutSizePx < 120;

    return (
      <div
        onClick={() => {
          if (canToggleUnit && !hudUnavailable) {
            setHudUnit((u) => nextHudUnit(u));
          }
        }}
        title={canToggleUnit && !hudUnavailable ? "點擊圓環循環切換顯示單位（% → x → $）" : undefined}
        style={{ width: donutSizePx, height: donutSizePx }}
        className={cn(
          "flex items-center justify-center relative shrink-0",
          canToggleUnit && !hudUnavailable && "cursor-pointer"
        )}
      >
        <svg viewBox={`0 0 ${VB_SIZE} ${VB_SIZE}`} className="w-full h-full select-none">
          <defs>
            <style>{`
              .hud-mono {
                font-family: var(--font-mono), ui-monospace, SFMono-Regular, Menlo, monospace;
                font-feature-settings: 'tnum';
              }
            `}</style>
          </defs>

          <circle cx={CX} cy={CY} r={R} fill="none" stroke="rgba(255,255,255,0.07)" strokeWidth={STROKE_WIDTH} />

          {currentItems.map((item, idx) => {
            if (item.pct_share <= 0) return null;
            const fullArc = (item.pct_share / 100) * CIRCUMFERENCE;
            const arcLen = Math.max(0, fullArc - SLICE_GAP);
            const dasharray = `${arcLen} ${CIRCUMFERENCE - arcLen}`;
            const dashoffset = -accumulatedArc - SLICE_GAP / 2;
            accumulatedArc += fullArc;

            const isHovered = hoveredIndex === idx;
            const sliceOpacity = hoveredIndex === null ? (item.isMuted ? 0.45 : 0.94) : isHovered ? 1 : 0.22;

            return (
              <circle
                key={item.key}
                cx={CX}
                cy={CY}
                r={R}
                fill="none"
                stroke={item.color}
                strokeWidth={isHovered ? STROKE_WIDTH + 2 : STROKE_WIDTH}
                strokeDasharray={dasharray}
                strokeDashoffset={dashoffset}
                strokeLinecap="butt"
                opacity={sliceOpacity}
                transform={`rotate(-90 ${CX} ${CY})`}
                className="transition-all duration-200"
                onMouseEnter={() => setHoveredIndex(idx)}
                onMouseLeave={() => setHoveredIndex(null)}
              />
            );
          })}

          {activeHoverItem && !activeHoverItem.hidePct ? (
            <g className="pointer-events-none select-none">
              <text
                x={CX}
                y={CY - 12}
                textAnchor="middle"
                fill="#94a3b8"
                fontSize={hudFontSize(activeHoverItem.shortLabel, 10)}
                fontWeight="500"
                className="hud-mono"
              >
                {activeHoverItem.shortLabel}
              </text>
              <text
                x={CX}
                y={CY + 10}
                textAnchor="middle"
                fill="#f8fafc"
                fontSize={hudFontSize(`${Math.round(activeHoverItem.pct_share)}%`, 28)}
                fontWeight="700"
                className="hud-mono"
              >
                {Math.round(activeHoverItem.pct_share)}%
              </text>
              <text
                x={CX}
                y={CY + 27}
                textAnchor="middle"
                fill="#94a3b8"
                fontSize={hudFontSize(activeHoverItem.amountStr, 9.5)}
                className="hud-mono"
              >
                {shareCaption ? activeHoverItem.amountStr : activeHoverItem.badgeStr}
              </text>
            </g>
          ) : (
            <g className="pointer-events-none select-none">
              <text
                x={CX}
                y={compactHud ? CY + 8 : CY + 1}
                textAnchor="middle"
                fill={hudValueColor}
                fontSize={hudFontSize(hudValue, compactHud ? 30 : 33)}
                fontWeight="700"
                className="hud-mono"
              >
                {hudValue}
              </text>
              {!compactHud && (
                <text
                  x={CX}
                  y={CY + 22}
                  textAnchor="middle"
                  fill="#94a3b8"
                  fontSize={hudFontSize(hudSub, 11.5)}
                  fontWeight="500"
                  className="hud-mono"
                >
                  {hudSub}
                </text>
              )}
              {canToggleUnit && !hudUnavailable && !compactHud && (
                <g transform={`translate(${CX}, ${CY + 41})`}>
                  <text x={-18} y={0} textAnchor="middle" fill={hudUnit === "pct" ? "#e8b45e" : "#52525b"} fontSize="10.5" fontWeight={hudUnit === "pct" ? "700" : "500"} className="hud-mono">%</text>
                  <text x={-9} y={0} textAnchor="middle" fill="#3f3f46" fontSize="9.5" className="hud-mono">·</text>
                  <text x={0} y={0} textAnchor="middle" fill={hudUnit === "leverage" ? "#e8b45e" : "#52525b"} fontSize="10.5" fontWeight={hudUnit === "leverage" ? "700" : "500"} className="hud-mono">x</text>
                  <text x={9} y={0} textAnchor="middle" fill="#3f3f46" fontSize="9.5" className="hud-mono">·</text>
                  <text x={18} y={0} textAnchor="middle" fill={hudUnit === "money" ? "#e8b45e" : "#52525b"} fontSize="10.5" fontWeight={hudUnit === "money" ? "700" : "500"} className="hud-mono">$</text>
                </g>
              )}
            </g>
          )}
        </svg>
      </div>
    );
  };

  const riskEquity = risk?.snapshot?.risk_equity ?? risk?.snapshot?.equity ?? summary?.equity ?? null;

  const donutFootCaption = useMemo(() => {
    if (pfView) return pfView.foot;
    if (!risk && viewMode !== "pnl") return `上限 ${leverageLimitText} · 單幣 ${symbolShareText}`;
    if (viewMode === "pnl") {
      return summary?.basis_equity
        ? `基準 ${formatDecimal(summary.basis_equity, { prefix: "$" })}`
        : "尚無風控基準";
    }
    if (viewMode === "margin") return "local-sim 無保證金模型";
    return `上限 ${formatDecimal(capBudget, { prefix: "$" })} · ${topRightSummary}`;
  }, [pfView, risk, viewMode, leverageLimitText, symbolShareText, summary, capBudget, topRightSummary]);

  const kpiPair = useMemo(() => {
    if (pfView) return pfView.kpi;
    if (viewMode === "pnl") {
      const periodPnl = summary?.period_pnl ?? null;
      const periodTone =
        signOf(periodPnl) === "positive"
          ? "text-emerald-400"
          : signOf(periodPnl) === "negative"
          ? "text-rose-400"
          : "text-foreground";
      return {
        left: {
          label: "風控期間損益",
          meta: summary?.period_pnl_ratio ? formatRatioPct(summary.period_pnl_ratio) : TEXT_UNAVAILABLE,
          value: formatDecimal(periodPnl, { sign: true, prefix: "$" }),
          sub: summary?.fees ? `手續費 ${formatDecimal(summary.fees, { prefix: "$" })}` : "尚未啟動",
          valueTone: periodTone,
        },
        right: {
          label: "已實現 / 未實現",
          meta: "帳本累計",
          value: formatDecimal(summary?.realized_pnl, { sign: true, prefix: "$" }),
          sub: `浮動 ${formatDecimal(summary?.unrealized_pnl, { sign: true, prefix: "$" })}`,
          valueTone: "text-foreground",
        },
      };
    }
    if (viewMode === "margin") {
      const marginOk = risk?.snapshot?.margin_ok;
      const verdict = marginOk === undefined ? TEXT_UNAVAILABLE : marginOk ? "通過" : "未通過";
      return {
        left: {
          label: "保證金檢查",
          meta: "margin_ok",
          value: verdict,
          sub: "布林事實檢核",
          valueTone: marginOk === false ? "text-rose-400" : "text-foreground",
        },
        right: {
          label: "帳戶結算模型",
          meta: "v1 規格",
          value: "cross + net",
          sub: `槓桿上限 ${leverageLimitText}`,
          valueTone: "text-foreground",
        },
      };
    }
    const remPct = Math.max(0, Math.round(100 - capShare));
    return {
      left: {
        label: "含掛單最大部位價值",
        meta: topRightSummary,
        value: risk ? formatDecimal(notional, { prefix: "$" }) : TEXT_UNAVAILABLE,
        sub: riskEquity ? `權益 ${formatDecimal(riskEquity, { prefix: "$", digits: 0 })}` : unavailableSub,
        valueTone: "text-foreground",
      },
      right: {
        label: "剩餘緩衝",
        meta: symbolBudget ? `單幣 ${symbolShareText} 上限` : `總上限 ${leverageLimitText}`,
        value: remainingBudget !== null ? formatDecimal(remainingBudget, { prefix: "$" }) : TEXT_UNAVAILABLE,
        sub: risk ? `${remPct}% 可用` : `Soft ${softLossText} / Hard ${hardLossText}`,
        valueTone: "text-foreground",
      },
    };
  }, [
    pfView,
    viewMode,
    summary,
    risk,
    leverageLimitText,
    capShare,
    topRightSummary,
    notional,
    riskEquity,
    unavailableSub,
    symbolBudget,
    symbolShareText,
    remainingBudget,
    softLossText,
    hardLossText,
  ]);

  const showKpiHeader = !isFlat && !isSuperNarrow && (isVertical ? cardH >= 340 : cardH >= 205);
  const compactKpi = cardH < 250;
  const isDenseList = compactKpi || currentItems.length >= 4;

  return (
    <div ref={containerRef} className={cn("flex flex-col h-full w-full select-none overflow-hidden bg-surface relative", className)}>
      {/* 1. 標題列：去硬框狀態霧底膠囊 + Sentrix 分段切換 */}
      <div className="flex flex-wrap items-center justify-between px-4 min-h-10 py-1.5 border-b border-white/[0.06] shrink-0 gap-x-2 gap-y-1">
        <CardHeaderTitle
          cardId="allocation"
          title="資金配置總覽"
          subtext={
            !isSuperNarrow ? (
              <V2Tooltip label={statusTooltip} disabled={!statusTooltip} side="bottom">
                <span
                  className={cn(
                    "px-2 py-0.5 rounded-[4px] text-t1 font-medium leading-none shrink-0 whitespace-nowrap border-0",
                    statusChip.className
                  )}
                >
                  {statusChip.label}
                </span>
              </V2Tooltip>
            ) : undefined
          }
        />

        <CardHeaderTabs
          items={TABS.map((tab) => ({
            id: tab.id,
            label: isSuperNarrow ? tab.shortLabel : tab.label,
          }))}
          value={viewMode}
          onChange={(id) => {
            setViewMode(id);
            setHoveredIndex(null);
          }}
        />
      </div>

      {/* 2. 主內容區：無嵌套方盒、清晰無襯線標籤、僅數值等寬對齊 */}
      <div className={cn("flex-1 min-h-0 flex overflow-hidden font-sans", isFlat ? "px-3.5 py-2" : isDenseList ? "px-4 py-2.5" : "px-4 py-3")}>
        <div
          className={cn(
            "flex-1 min-h-0 flex w-full overflow-hidden",
            isVertical
              ? "flex-col items-center gap-3"
              : isFlat
              ? "flex-row items-center gap-4"
              : "flex-row items-stretch gap-5"
          )}
        >
          {/* 左側圓環＋底部精簡參數 */}
          <div className="flex flex-col items-center justify-center gap-1.5 shrink-0">
            {renderDonut()}
            {!isFlat && (
              <V2Tooltip label={`${VIEW_CAPTION[viewMode]} · ${donutFootCaption}`} side="top">
                <span className="text-t1 font-sans text-muted-foreground text-center leading-tight max-w-[230px] truncate">
                  {donutFootCaption}
                </span>
              </V2Tooltip>
            )}
          </div>

          {/* 右側：極簡無框雙指標頭 ＋ 去框線清透進度清單 */}
          <div
            className={cn(
              "@container flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden",
              isVertical ? "w-full gap-2" : isFlat ? "justify-center" : isDenseList ? "gap-2" : "gap-2.5"
            )}
          >
            {showKpiHeader && (
              <div className="grid grid-cols-1 @[18rem]:grid-cols-2 gap-x-4 gap-y-2 shrink-0 border-b border-white/[0.06] pb-2">
                {[kpiPair.left, kpiPair.right].map((kpi) => (
                  <div
                    key={kpi.label}
                    className="flex flex-col min-w-0 gap-0.5"
                  >
                    <div className="flex items-center justify-between gap-1 text-t1 text-muted-foreground min-w-0">
                      <span className="font-sans min-w-0 break-words">{kpi.label}</span>
                      <span className="font-mono text-primary/90 shrink-0 tabular-nums whitespace-nowrap">{kpi.meta}</span>
                    </div>
                    <div className="flex flex-wrap items-baseline justify-between gap-x-1.5 gap-y-0.5 min-w-0">
                      <span className={cn("font-mono font-semibold tabular-nums leading-tight whitespace-nowrap", compactKpi ? "text-t4" : "text-base", kpi.valueTone)}>
                        {kpi.value}
                      </span>
                      <span className="text-t1 font-mono text-muted-foreground/80 tabular-nums break-words">
                        {kpi.sub}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* 安全置中滾動區：去硬框線，改為清透圓角互動列 */}
            <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain custom-scrollbar pr-0.5 flex flex-col">
              <div
                className={cn(
                  "my-auto",
                  isFlat
                    ? "grid grid-cols-2 gap-x-3 gap-y-1.5"
                    : isDenseList
                    ? "flex flex-col gap-1"
                    : "flex flex-col gap-1.5"
                )}
              >
              {currentItems.map((item, idx) => {
                const isHovered = hoveredIndex === idx;
                const displayLabel = isNarrow || isFlat ? (item.compactLabel || item.shortLabel) : item.shortLabel;
                const displayBadge = isSuperNarrow || isFlat
                  ? undefined
                  : isNarrow
                  ? (item.compactBadge || item.badgeStr)
                  : item.badgeStr;
                const barWidth = Math.max(0, Math.min(100, item.pct_share));

                return (
                  <div
                    key={item.key}
                    onMouseEnter={() => setHoveredIndex(idx)}
                    onMouseLeave={() => setHoveredIndex(null)}
                    className={cn(
                      "flex flex-col rounded-xl transition-colors cursor-pointer shrink-0",
                      isFlat
                        ? "px-2 py-1 gap-1"
                        : isDenseList
                        ? "px-2 py-1.5 gap-1"
                        : isLarge
                        ? "px-2.5 py-2 gap-1.5"
                        : "px-2.5 py-1.5 gap-1.5",
                      isHovered ? "bg-white/[0.06]" : "hover:bg-white/[0.035]"
                    )}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 min-w-0">
                      <div className="flex items-center gap-2 min-w-0 max-w-full">
                        <span className="size-2 rounded-full shrink-0" style={{ backgroundColor: item.color }} />
                        <span
                          className={cn(
                            "min-w-0 break-words font-sans leading-tight",
                            isLarge ? "text-t4" : "text-t3",
                            item.isMuted ? "text-muted-foreground" : "text-foreground font-medium"
                          )}
                        >
                          {displayLabel}
                        </span>
                        {displayBadge && (
                          <span
                            className={cn(
                              "text-t1 font-mono shrink-0 whitespace-nowrap leading-tight",
                              item.nearLimit ? "text-warn font-semibold" : "text-muted-foreground/75"
                            )}
                          >
                            {displayBadge}
                          </span>
                        )}
                      </div>

                      <div className="ml-auto flex items-center gap-2.5 shrink-0 font-mono">
                        <span
                          className={cn(
                            "tabular-nums leading-tight whitespace-nowrap",
                            isLarge ? "text-t4" : isFlat ? "text-t2" : "text-t3",
                            item.isLoss ? "text-down font-semibold" : item.isMuted ? "text-muted-foreground/85" : "text-foreground/90 font-medium"
                          )}
                        >
                          {item.amountStr}
                        </span>
                        {!item.hidePct && (
                          <span
                            className={cn(
                              "tabular-nums min-w-[34px] text-right leading-tight",
                              isLarge ? "text-t4" : isFlat ? "text-t2" : "text-t3",
                              item.nearLimit ? "text-warn font-bold" : item.isMuted ? "text-muted-foreground/85" : "text-foreground font-semibold"
                            )}
                          >
                            {Math.round(item.pct_share)}%
                          </span>
                        )}
                      </div>
                    </div>

                    {!item.hidePct && (
                      <div className="h-1 w-full rounded-full bg-white/[0.07] overflow-hidden">
                        <div
                          className="h-full rounded-full transition-all duration-200"
                          style={{
                            width: `${barWidth}%`,
                            backgroundColor: item.color,
                            opacity: item.isMuted ? 0.45 : 0.92,
                          }}
                        />
                      </div>
                    )}
                  </div>
                );
              })}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
