import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Lock, ShieldAlert, ShieldCheck } from "lucide-react";
import { useRouter } from "@/lib/router";
import { useCatStore } from "@/state/catStore";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { fetchLiveOkxMarket, type LiveOkxTickerRow } from "@/adapters/pro-analytics-adapter";
import { fmtPct, portfolioFigures } from "@/lib/portfolio-dashboard";
import { useV2LayoutLabStore } from "@/v2/store/v2LayoutLabStore";

function useCardHeight() {
  const ref = useRef<HTMLDivElement>(null);
  const [h, setH] = useState(320);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const e of entries) {
        const next = Math.floor(e.contentRect.height);
        setH((prev) => (prev === next ? prev : next));
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return { ref, h };
}

/** 可選卡片：合約行情費率（預設隱藏，進「版面與卡片」即可新增） */
export function V2MarketPulseCard() {
  const { navigate } = useRouter();
  const scaleAxis = useV2LayoutLabStore((s) => s.scaleAxis);
  const { ref, h } = useCardHeight();
  const isCompactH = scaleAxis === "2A" && h < 235;
  const [rows, setRows] = useState<LiveOkxTickerRow[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    void fetchLiveOkxMarket(false)
      .then((res) => {
        const list = res?.core_rows?.length ? res.core_rows : res?.top_volume_rows ?? [];
        if (alive && list.length) setRows(list.slice(0, 10));
      })
      .catch(() => {})
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div ref={ref} className="flex h-full min-h-0 flex-col">
      <div
        className={`flex shrink-0 items-center justify-between cursor-grab active:cursor-grabbing select-none ${
          isCompactH ? "px-4 pt-2 pb-1" : "px-5 pt-3.5 pb-1.5"
        }`}
      >
        <h3 className="text-sm font-semibold text-foreground tracking-tight">合約行情費率</h3>
        <button
          type="button"
          data-no-drag
          onClick={() => navigate("/radar")}
          className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-t1 text-muted-foreground hover:text-foreground hover:bg-white/[0.05] transition-colors cursor-pointer"
        >
          <span>完整雷達</span>
          <ArrowUpRight className="size-3.5" />
        </button>
      </div>
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-3.5 pb-3 pt-1 space-y-1">
        {loading ? (
          <div className="p-6 text-center text-t2 text-muted-foreground">讀取 OKX 公開行情…</div>
        ) : rows.length === 0 ? (
          <div className="p-6 text-center text-t2 text-muted-foreground">暫無公開行情快照</div>
        ) : (
          rows.map((r) => {
            const up = r.change_24h_pct >= 0;
            return (
              <div
                key={r.symbol}
                className={`flex items-center justify-between rounded-xl text-t2 hover:bg-white/[0.045] transition-colors ${
                  isCompactH ? "px-2.5 py-1.5" : "px-3 py-2"
                }`}
                style={{ background: "rgba(255, 255, 255, 0.022)" }}
              >
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-foreground">{r.base}</span>
                  <span className="v2-num text-t1 text-muted-foreground">
                    費率{" "}
                    {r.funding_apr_pct !== null
                      ? `${r.funding_apr_pct >= 0 ? "+" : ""}${r.funding_apr_pct.toFixed(1)}%`
                      : "—"}
                  </span>
                </div>
                <div className="flex items-center gap-2.5 v2-num">
                  <span className="text-foreground font-medium">
                    ${r.last.toLocaleString("en-US", { maximumFractionDigits: r.last < 10 ? 4 : 2 })}
                  </span>
                  <span
                    className="w-16 rounded-md px-1.5 py-0.5 text-center text-t1 font-semibold"
                    style={{
                      background: up ? "var(--v2-up-soft)" : "var(--v2-down-soft)",
                      color: up ? "var(--v2-up)" : "var(--v2-down)",
                    }}
                  >
                    {up ? "+" : ""}
                    {r.change_24h_pct.toFixed(2)}%
                  </span>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

/** 可選卡片：帳戶風控系統（預設隱藏，進「版面與卡片」即可新增） */
export function V2RiskGuardCard() {
  const { navigate } = useRouter();
  const scaleAxis = useV2LayoutLabStore((s) => s.scaleAxis);
  const { ref, h } = useCardHeight();
  const isCompactH = scaleAxis === "2A" && h < 240;
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = pfData ? portfolioFigures(pfData) : null;
  const killSwitch = useCatStore((s) => s.killSwitch);

  const killed = pf ? Boolean(pfData?.kill_switch_engaged) : Boolean(killSwitch?.engaged);
  const latched = Boolean(pfData?.disaster_latched);

  return (
    <div ref={ref} className="flex h-full min-h-0 flex-col">
      <div
        className={`flex shrink-0 items-center justify-between cursor-grab active:cursor-grabbing select-none ${
          isCompactH ? "px-4 pt-2 pb-1" : "px-5 pt-3.5 pb-1.5"
        }`}
      >
        <h3 className="text-sm font-semibold text-foreground tracking-tight">帳戶風控系統</h3>
        <button
          type="button"
          data-no-drag
          onClick={() => navigate("/risk")}
          className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-t1 text-muted-foreground hover:text-foreground hover:bg-white/[0.05] transition-colors cursor-pointer"
        >
          <span>風控管理</span>
          <ArrowUpRight className="size-3.5" />
        </button>
      </div>
      <div
        className={`v2-scroll flex-1 min-h-0 overflow-y-auto text-t2 ${
          isCompactH ? "px-3.5 pb-3 pt-1 space-y-2" : "px-4 pb-4 pt-1.5 space-y-3"
        }`}
      >
        <div
          className={`v2-ambient-tile flex items-center justify-between ${
            isCompactH ? "px-3 py-2" : "px-4 py-3"
          }`}
          data-tone={killed ? "down" : "up"}
        >
          <div className="flex items-center gap-2.5">
            {killed ? (
              <ShieldAlert className="size-4.5" style={{ color: "var(--v2-down)" }} />
            ) : (
              <ShieldCheck className="size-4.5" style={{ color: "var(--v2-up)" }} />
            )}
            <span className="font-semibold text-foreground">共用 Kill-Switch</span>
          </div>
          <span
            className="v2-num rounded-md px-2 py-0.5 text-t1 font-semibold"
            style={{
              background: killed ? "var(--v2-down-soft)" : "var(--v2-up-soft)",
              color: killed ? "var(--v2-down)" : "var(--v2-up)",
            }}
          >
            {killed ? "已觸發鎖定" : "正常待命"}
          </span>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-xl px-3 py-2" style={{ background: "rgba(255, 255, 255, 0.025)" }}>
            <div className="text-t1 text-muted-foreground">災難日損門檻</div>
            <div className="v2-num mt-0.5 text-t3 font-semibold text-foreground">
              {latched ? "已鎖定" : `-${fmtPct(fig?.disasterPct ?? 10, { digits: 0 })}`}
            </div>
          </div>
          <div className="rounded-xl px-3 py-2" style={{ background: "rgba(255, 255, 255, 0.025)" }}>
            <div className="text-t1 text-muted-foreground">單幣方向曝險</div>
            <div className="v2-num mt-0.5 text-t3 font-semibold text-foreground">
              {fig?.singleCoinCapPct ? `${fig.singleCoinCapPct}%` : "50%"}
            </div>
          </div>
          <div className="rounded-xl px-3 py-2" style={{ background: "rgba(255, 255, 255, 0.025)" }}>
            <div className="text-t1 text-muted-foreground">合約槓桿倍數</div>
            <div className="v2-num mt-0.5 text-t3 font-semibold text-foreground">
              {fig?.contractLeverage ? `${fig.contractLeverage}x` : "—"}
            </div>
          </div>
          <div className="rounded-xl px-3 py-2" style={{ background: "rgba(255, 255, 255, 0.025)" }}>
            <div className="text-t1 text-muted-foreground">OKX 實盤通道</div>
            <div
              className="mt-0.5 inline-flex items-center gap-1 v2-num text-t3 font-semibold"
              style={{ color: "var(--v2-down)" }}
            >
              <Lock className="size-3" /> 程式層硬鎖
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
