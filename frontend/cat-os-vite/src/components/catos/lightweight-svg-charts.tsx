/**
 * 零 Recharts 輕量 SVG 互動圖表（供策略中心、帳戶、組合實例卡片共用）：
 * - 零 404KB Recharts 依賴、零 ResponsiveContainer ResizeObserver 同步重排。
 * - 靜態圖層由 useMemo 保護；滑鼠懸停快取一次 getBoundingClientRect，移動過程 0 Layout Reflow。
 */
import { memo, useId, useMemo, useRef, useState } from "react";

export interface SimpleAreaDatum {
  xLabel: string;
  value: number;
  displayValue?: string;
}

export interface SimpleMultiLineSeries {
  key: string;
  label: string;
  color: string;
}

export interface SimpleMultiLineRow {
  t: number;
  xLabel: string;
  values: Record<string, number | undefined>;
}

function niceTicks(min: number, max: number, count = 4): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0];
  if (Math.abs(max - min) < 1e-9) {
    const pad = Math.abs(min) * 0.02 || 1;
    min -= pad;
    max += pad;
  }
  const out: number[] = [];
  for (let i = 0; i < count; i++) {
    out.push(min + ((max - min) * i) / (count - 1));
  }
  return out;
}

export const LightweightAreaChart = memo(function LightweightAreaChart({
  data,
  height = 220,
  color = "var(--primary)",
  valueLabel = "權益",
  showAxes = true,
  formatY,
  formatTooltipValue,
}: {
  data: SimpleAreaDatum[];
  height?: number;
  color?: string;
  valueLabel?: string;
  showAxes?: boolean;
  formatY?: (v: number) => string;
  formatTooltipValue?: (d: SimpleAreaDatum) => string;
}) {
  const gradId = useId().replace(/:/g, "");
  const containerRef = useRef<HTMLDivElement>(null);
  const rectRef = useRef<DOMRect | null>(null);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const vw = 640;
  const vh = Math.max(120, height);
  const padL = showAxes ? 56 : 4;
  const padR = 8;
  const padT = 10;
  const padB = showAxes ? 22 : 4;
  const plotW = vw - padL - padR;
  const plotH = vh - padT - padB;

  const geo = useMemo(() => {
    if (data.length < 2) return null;
    let min = Infinity;
    let max = -Infinity;
    for (const d of data) {
      if (d.value < min) min = d.value;
      if (d.value > max) max = d.value;
    }
    const rawSpan = max - min;
    const pad = rawSpan > 0 ? rawSpan * 0.08 : Math.abs(min) * 0.02 || 1;
    const yMin = min - pad;
    const yMax = max + pad;
    const span = yMax - yMin || 1;
    const pts = data.map((d, i) => ({
      x: padL + (i / (data.length - 1)) * plotW,
      y: padT + (1 - (d.value - yMin) / span) * plotH,
    }));
    const linePath = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    const baseY = padT + plotH;
    const areaPath = `${linePath} L${pts[pts.length - 1].x.toFixed(1)},${baseY.toFixed(1)} L${pts[0].x.toFixed(1)},${baseY.toFixed(1)} Z`;
    const yTicks = niceTicks(yMin, yMax, 4).map((val) => ({
      val,
      y: padT + (1 - (val - yMin) / span) * plotH,
    }));
    const xTickIndices = [0, Math.floor((data.length - 1) / 2), data.length - 1].filter(
      (idx, pos, arr) => arr.indexOf(idx) === pos,
    );
    return { pts, linePath, areaPath, yTicks, xTickIndices };
  }, [data, padL, padT, plotW, plotH]);

  if (!geo) {
    return (
      <div style={{ height }} className="flex items-center justify-center text-t3 text-muted-foreground">
        還在累積資料
      </div>
    );
  }

  const hovered = hoverIdx !== null ? data[hoverIdx] : null;
  const hoveredPt = hoverIdx !== null ? geo.pts[hoverIdx] : null;
  const xRatio = hoveredPt ? (hoveredPt.x - padL) / plotW : 0;

  return (
    <div
      ref={containerRef}
      style={{ height }}
      className="relative w-full select-none [contain:layout_style]"
      onPointerEnter={(e) => {
        rectRef.current = e.currentTarget.getBoundingClientRect();
      }}
      onPointerMove={(e) => {
        const rect = rectRef.current ?? e.currentTarget.getBoundingClientRect();
        rectRef.current = rect;
        if (rect.width <= 0) return;
        const svgX = ((e.clientX - rect.left) / rect.width) * vw;
        const frac = Math.min(1, Math.max(0, (svgX - padL) / plotW));
        const idx = Math.round(frac * (data.length - 1));
        setHoverIdx((prev) => (prev === idx ? prev : idx));
      }}
      onPointerLeave={() => {
        rectRef.current = null;
        setHoverIdx(null);
      }}
    >
      <svg viewBox={`0 0 ${vw} ${vh}`} preserveAspectRatio="none" className="h-full w-full overflow-visible">
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity={0.28} />
            <stop offset="100%" stopColor={color} stopOpacity={0} />
          </linearGradient>
        </defs>
        {showAxes &&
          geo.yTicks.map((t, idx) => (
            <line
              key={idx}
              x1={padL}
              x2={vw - padR}
              y1={t.y}
              y2={t.y}
              stroke="rgba(255,255,255,0.05)"
              strokeWidth={1}
              vectorEffect="non-scaling-stroke"
            />
          ))}
        <path d={geo.areaPath} fill={`url(#${gradId})`} />
        <path
          d={geo.linePath}
          fill="none"
          stroke={color}
          strokeWidth={1.8}
          strokeLinejoin="round"
          vectorEffect="non-scaling-stroke"
        />
        {hoveredPt && (
          <>
            <line
              x1={hoveredPt.x}
              x2={hoveredPt.x}
              y1={padT}
              y2={padT + plotH}
              stroke="rgba(255,255,255,0.22)"
              strokeDasharray="3 3"
              strokeWidth={1}
              vectorEffect="non-scaling-stroke"
            />
            <circle cx={hoveredPt.x} cy={hoveredPt.y} r={3.5} fill={color} stroke="var(--background)" strokeWidth={1.5} />
          </>
        )}
      </svg>

      {showAxes && (
        <div className="pointer-events-none absolute inset-0">
          {geo.yTicks.map((t, idx) => (
            <span
              key={idx}
              style={{ top: `${(t.y / vh) * 100}%` }}
              className="absolute left-0 -translate-y-1/2 font-mono text-t1 tabular-nums text-muted-foreground"
            >
              {formatY ? formatY(t.val) : t.val.toFixed(0)}
            </span>
          ))}
          <div className="absolute bottom-0 left-[56px] right-2 flex items-center justify-between font-mono text-t1 text-muted-foreground">
            {geo.xTickIndices.map((idx) => (
              <span key={idx} className="truncate">
                {data[idx].xLabel}
              </span>
            ))}
          </div>
        </div>
      )}

      {hovered && hoveredPt && (
        <div
          style={{
            left: `${Math.min(78, Math.max(10, (hoveredPt.x / vw) * 100))}%`,
            transform: xRatio > 0.65 ? "translate3d(-100%, 0, 0)" : "translate3d(0, 0, 0)",
          }}
          className="pointer-events-none absolute top-2 z-10 rounded-lg border border-white/[0.12] bg-popover px-2.5 py-1.5 font-mono text-t2 shadow-md whitespace-nowrap"
        >
          <div className="text-t1 text-muted-foreground">{hovered.xLabel}</div>
          <div className="font-semibold text-foreground">
            {valueLabel ? `${valueLabel} ` : ""}
            {formatTooltipValue ? formatTooltipValue(hovered) : hovered.displayValue ?? hovered.value.toFixed(2)}
          </div>
        </div>
      )}
    </div>
  );
});

export const LightweightMultiLineChart = memo(function LightweightMultiLineChart({
  rows,
  series,
  height = 220,
  formatY,
  formatValue,
}: {
  rows: SimpleMultiLineRow[];
  series: SimpleMultiLineSeries[];
  height?: number;
  formatY?: (v: number) => string;
  formatValue?: (v: number) => string;
}) {
  const rectRef = useRef<DOMRect | null>(null);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const vw = 640;
  const vh = Math.max(120, height);
  const padL = 52;
  const padR = 8;
  const padT = 10;
  const padB = 22;
  const plotW = vw - padL - padR;
  const plotH = vh - padT - padB;

  const geo = useMemo(() => {
    if (rows.length < 2 || series.length === 0) return null;
    let min = Infinity;
    let max = -Infinity;
    for (const r of rows) {
      for (const s of series) {
        const v = r.values[s.key];
        if (v !== undefined && Number.isFinite(v)) {
          if (v < min) min = v;
          if (v > max) max = v;
        }
      }
    }
    if (!Number.isFinite(min) || !Number.isFinite(max)) return null;
    const rawSpan = max - min;
    const pad = rawSpan > 0 ? rawSpan * 0.08 : 1;
    const yMin = min - pad;
    const yMax = max + pad;
    const span = yMax - yMin || 1;
    const xAt = (i: number) => padL + (i / (rows.length - 1)) * plotW;
    const yAt = (v: number) => padT + (1 - (v - yMin) / span) * plotH;

    const paths = series.map((s) => {
      let d = "";
      let penDown = false;
      rows.forEach((r, i) => {
        const v = r.values[s.key];
        if (v === undefined || !Number.isFinite(v)) return;
        d += `${penDown ? "L" : "M"}${xAt(i).toFixed(1)},${yAt(v).toFixed(1)} `;
        penDown = true;
      });
      return { ...s, d: d.trim() };
    });

    const yTicks = niceTicks(yMin, yMax, 4).map((val) => ({ val, y: yAt(val) }));
    const xTickIndices = [0, Math.floor((rows.length - 1) / 2), rows.length - 1].filter(
      (idx, pos, arr) => arr.indexOf(idx) === pos,
    );
    return { paths, yTicks, xTickIndices, xAt, yAt };
  }, [rows, series, padL, padT, plotW, plotH]);

  if (!geo) {
    return (
      <div style={{ height }} className="flex items-center justify-center text-t3 text-muted-foreground">
        策略啟用後每 5 分鐘記一點損益
      </div>
    );
  }

  const hoveredRow = hoverIdx !== null ? rows[hoverIdx] : null;
  const hx = hoverIdx !== null ? geo.xAt(hoverIdx) : 0;

  return (
    <div
      style={{ height }}
      className="relative w-full select-none [contain:layout_style]"
      onPointerEnter={(e) => {
        rectRef.current = e.currentTarget.getBoundingClientRect();
      }}
      onPointerMove={(e) => {
        const rect = rectRef.current ?? e.currentTarget.getBoundingClientRect();
        rectRef.current = rect;
        if (rect.width <= 0) return;
        const svgX = ((e.clientX - rect.left) / rect.width) * vw;
        const frac = Math.min(1, Math.max(0, (svgX - padL) / plotW));
        const idx = Math.round(frac * (rows.length - 1));
        setHoverIdx((prev) => (prev === idx ? prev : idx));
      }}
      onPointerLeave={() => {
        rectRef.current = null;
        setHoverIdx(null);
      }}
    >
      <svg viewBox={`0 0 ${vw} ${vh}`} preserveAspectRatio="none" className="h-full w-full overflow-visible">
        {geo.yTicks.map((t, idx) => (
          <line
            key={idx}
            x1={padL}
            x2={vw - padR}
            y1={t.y}
            y2={t.y}
            stroke="rgba(255,255,255,0.05)"
            strokeWidth={1}
            vectorEffect="non-scaling-stroke"
          />
        ))}
        {geo.paths.map((p) =>
          p.d ? (
            <path
              key={p.key}
              d={p.d}
              fill="none"
              stroke={p.color}
              strokeWidth={1.8}
              strokeLinejoin="round"
              vectorEffect="non-scaling-stroke"
            />
          ) : null,
        )}
        {hoveredRow && (
          <line
            x1={hx}
            x2={hx}
            y1={padT}
            y2={padT + plotH}
            stroke="rgba(255,255,255,0.22)"
            strokeDasharray="3 3"
            strokeWidth={1}
            vectorEffect="non-scaling-stroke"
          />
        )}
      </svg>

      <div className="pointer-events-none absolute inset-0">
        {geo.yTicks.map((t, idx) => (
          <span
            key={idx}
            style={{ top: `${(t.y / vh) * 100}%` }}
            className="absolute left-0 -translate-y-1/2 font-mono text-t1 tabular-nums text-muted-foreground"
          >
            {formatY ? formatY(t.val) : t.val.toFixed(0)}
          </span>
        ))}
        <div className="absolute bottom-0 left-[52px] right-2 flex items-center justify-between font-mono text-t1 text-muted-foreground">
          {geo.xTickIndices.map((idx) => (
            <span key={idx} className="truncate">
              {rows[idx].xLabel}
            </span>
          ))}
        </div>
      </div>

      {hoveredRow && (
        <div
          style={{
            left: `${Math.min(78, Math.max(12, (hx / vw) * 100))}%`,
            transform: (hx - padL) / plotW > 0.65 ? "translate3d(-100%, 0, 0)" : "translate3d(0, 0, 0)",
          }}
          className="pointer-events-none absolute top-2 z-10 rounded-lg border border-white/[0.12] bg-popover px-2.5 py-1.5 font-mono text-t2 shadow-md space-y-0.5 whitespace-nowrap"
        >
          <div className="text-t1 text-muted-foreground">{hoveredRow.xLabel}</div>
          {series.map((s) => {
            const v = hoveredRow.values[s.key];
            if (v === undefined || !Number.isFinite(v)) return null;
            return (
              <div key={s.key} className="flex items-center justify-between gap-3">
                <span className="flex items-center gap-1.5 text-foreground/85">
                  <span className="size-2 rounded-full" style={{ background: s.color }} />
                  {s.label}
                </span>
                <span className="font-semibold text-foreground">{formatValue ? formatValue(v) : v.toFixed(2)}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
});
