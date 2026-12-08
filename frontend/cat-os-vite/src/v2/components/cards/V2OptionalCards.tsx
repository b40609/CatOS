import { memo, useEffect, useRef, useState } from "react";
import { Lock, ShieldAlert, ShieldCheck } from "lucide-react";
import { useCatStore } from "@/state/catStore";
import { usePortfolioDashboard } from "@/state/dashboardData";
import {
  fetchLiveOkxMarket,
  getCachedLiveOkxMarket,
  type LiveOkxTickerRow,
} from "@/adapters/pro-analytics-adapter";
import { useStableSize } from "@/lib/sidebar-motion";
import { toPlotNumber } from "@/lib/format";
import { fmtPct, portfolioFigures } from "@/lib/portfolio-dashboard";

function useCompactCardHeight(enterThreshold = 232, leaveThreshold = 248) {
  const ref = useRef<HTMLDivElement>(null);
  const stableSize = useStableSize(ref, { width: 420, height: 280 }, 2);
  const [isCompactH, setIsCompactH] = useState(false);
  useEffect(() => {
    const h = stableSize.height;
    if (h <= 0) return;
    setIsCompactH((prev) => (prev ? h < leaveThreshold : h < enterThreshold));
  }, [stableSize.height, enterThreshold, leaveThreshold]);
  return { ref, isCompactH };
}

/** 可選卡片：合約行情費率（預設隱藏，進「版面與卡片」即可新增） */
export const V2MarketPulseCard = memo(function V2MarketPulseCard() {
  const { ref, isCompactH } = useCompactCardHeight(230, 246);
  const [rows, setRows] = useState<LiveOkxTickerRow[]>(() => {
    const cached = getCachedLiveOkxMarket();
    const list = cached?.core_rows?.length ? cached.core_rows : cached?.top_volume_rows ?? [];
    return list.slice(0, 10);
  });
  const [loading, setLoading] = useState(() => !getCachedLiveOkxMarket());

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
        data-card-header-solo="true"
        className={`flex shrink-0 items-center justify-between cursor-grab active:cursor-grabbing select-none ${
          isCompactH ? "px-4 pt-2 pb-1" : "px-5 pt-3.5 pb-1.5"
        }`}
      >
        <h3 className="text-sm font-semibold text-foreground tracking-tight">合約行情費率</h3>
      </div>
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-3 pb-3 pt-0.5 space-y-0.5">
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
                className={`flex items-center justify-between rounded-lg text-t2 hover:bg-white/[0.04] transition-colors ${
                  isCompactH ? "px-2.5 py-1.5" : "px-3 py-2"
                }`}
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
});

/** 可選卡片：帳戶風控系統（預設隱藏，進「版面與卡片」即可新增） */
export const V2RiskGuardCard = memo(function V2RiskGuardCard() {
  const { ref, isCompactH } = useCompactCardHeight(234, 250);
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = pfData ? portfolioFigures(pfData) : null;
  const risk = useCatStore((s) => s.risk);
  const killSwitch = useCatStore((s) => s.killSwitch);

  const killed = pf ? Boolean(pfData?.kill_switch_engaged) : Boolean(killSwitch?.engaged);
  const latched = Boolean(pfData?.disaster_latched);
  const localHardRaw = (risk?.limits ?? killSwitch?.default_limits)?.hard_loss;
  const localHardNum = localHardRaw ? toPlotNumber(localHardRaw) : NaN;
  const localHardPct =
    Number.isFinite(localHardNum) && localHardNum > 0
      ? localHardNum <= 1
        ? localHardNum * 100
        : localHardNum
      : null;
  const effectiveDisasterPct = pf
    ? fig?.disasterPct && fig.disasterPct > 0
      ? fig.disasterPct
      : null
    : localHardPct;

  return (
    <div ref={ref} className="flex h-full min-h-0 flex-col">
      <div
        data-card-header-solo="true"
        className={`flex shrink-0 items-center justify-between cursor-grab active:cursor-grabbing select-none ${
          isCompactH ? "px-4 pt-2 pb-1" : "px-5 pt-3.5 pb-1.5"
        }`}
      >
        <h3 className="text-sm font-semibold text-foreground tracking-tight">帳戶風控系統</h3>
      </div>
      <div
        className={`v2-scroll flex-1 min-h-0 overflow-y-auto text-t2 ${
          isCompactH ? "px-4 pb-3 pt-1 space-y-2.5" : "px-5 pb-4 pt-2 space-y-3.5"
        }`}
      >
        {/* 共用 Kill-Switch 狀態列（無套娃盒，極淡底線區隔） */}
        <div className="flex items-center justify-between pb-2.5 border-b border-white/[0.06]">
          <div className="flex items-center gap-2.5">
            {killed ? (
              <ShieldAlert className="size-4" style={{ color: "var(--v2-down)" }} />
            ) : (
              <ShieldCheck className="size-4" style={{ color: "var(--v2-up)" }} />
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

        {/* 2×2 無盒純文字對齊指標 */}
        <div className="grid grid-cols-2 gap-x-4 gap-y-3">
          <div className="min-w-0">
            <div className="text-t1 text-muted-foreground">災難日損門檻</div>
            <div className="v2-num mt-0.5 text-t3 font-semibold text-foreground">
              {latched
                ? "已鎖定"
                : effectiveDisasterPct !== null
                ? `-${fmtPct(effectiveDisasterPct, { digits: 0 })}`
                : "門檻未知"}
            </div>
          </div>
          <div className="min-w-0">
            <div className="text-t1 text-muted-foreground">單幣方向曝險</div>
            <div className="v2-num mt-0.5 text-t3 font-semibold text-foreground">
              {fig?.singleCoinCapPct ? `${fig.singleCoinCapPct}%` : "未取得"}
            </div>
          </div>
          <div className="min-w-0">
            <div className="text-t1 text-muted-foreground">合約槓桿倍數</div>
            <div className="v2-num mt-0.5 text-t3 font-semibold text-foreground">
              {fig?.contractLeverage ? `${fig.contractLeverage}x` : "—"}
            </div>
          </div>
          <div className="min-w-0">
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
});
