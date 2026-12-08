import { useEffect, useState } from "react";
import { ArrowUpRight, Lock, ShieldAlert, ShieldCheck } from "lucide-react";
import { useRouter } from "@/lib/router";
import { useCatStore } from "@/state/catStore";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { fetchLiveOkxMarket, type LiveOkxTickerRow } from "@/adapters/pro-analytics-adapter";
import { fmtPct, portfolioFigures } from "@/lib/portfolio-dashboard";

/** 可選卡片：行情脈動與資金費率（預設隱藏，進「編輯看板」即可新增） */
export function V2MarketPulseCard() {
  const { navigate } = useRouter();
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
    <div className="flex h-full min-h-0 flex-col">
      <div
        className="flex shrink-0 items-center justify-between px-4 py-2.5"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <h3 className="text-t4 font-semibold text-foreground">行情脈動與費率</h3>
        <button
          type="button"
          onClick={() => navigate("/radar")}
          className="inline-flex items-center gap-1 text-t1 text-muted-foreground hover:text-foreground cursor-pointer"
        >
          <span>完整雷達</span>
          <ArrowUpRight className="size-3.5" />
        </button>
      </div>
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto divide-y" style={{ borderColor: "var(--v2-border)" }}>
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
                className="flex items-center justify-between px-4 py-2 text-t2"
                style={{ borderColor: "var(--v2-border)" }}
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
                <div className="flex items-center gap-3 v2-num">
                  <span className="text-foreground">
                    ${r.last.toLocaleString("en-US", { maximumFractionDigits: r.last < 10 ? 4 : 2 })}
                  </span>
                  <span
                    className="w-16 text-right font-semibold"
                    style={{ color: up ? "var(--v2-up)" : "var(--v2-down)" }}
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

/** 可選卡片：風控護欄與總開關（預設隱藏，進「編輯看板」即可新增） */
export function V2RiskGuardCard() {
  const { navigate } = useRouter();
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;
  const fig = pfData ? portfolioFigures(pfData) : null;
  const killSwitch = useCatStore((s) => s.killSwitch);

  const killed = pf ? Boolean(pfData?.kill_switch_engaged) : Boolean(killSwitch?.engaged);
  const latched = Boolean(pfData?.disaster_latched);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div
        className="flex shrink-0 items-center justify-between px-4 py-2.5"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <h3 className="text-t4 font-semibold text-foreground">風控護欄與總開關</h3>
        <button
          type="button"
          onClick={() => navigate("/risk")}
          className="inline-flex items-center gap-1 text-t1 text-muted-foreground hover:text-foreground cursor-pointer"
        >
          <span>風控管理</span>
          <ArrowUpRight className="size-3.5" />
        </button>
      </div>
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto p-4 space-y-2.5 text-t2">
        <div
          className="flex items-center justify-between rounded-md px-3 py-2.5"
          style={{
            border: killed ? "1px solid rgba(217,83,96,0.45)" : "1px solid var(--v2-border)",
            background: killed ? "var(--v2-down-soft)" : "var(--v2-bg)",
          }}
        >
          <div className="flex items-center gap-2">
            {killed ? (
              <ShieldAlert className="size-4" style={{ color: "var(--v2-down)" }} />
            ) : (
              <ShieldCheck className="size-4" style={{ color: "var(--v2-up)" }} />
            )}
            <span className="font-medium text-foreground">共用 Kill-Switch</span>
          </div>
          <span className="v2-num font-semibold" style={{ color: killed ? "var(--v2-down)" : "var(--v2-up)" }}>
            {killed ? "已觸發鎖定" : "正常待命"}
          </span>
        </div>

        <div className="space-y-2 pt-1">
          <div className="flex justify-between">
            <span className="text-muted-foreground">災難日損門檻</span>
            <span className="v2-num text-foreground">
              {latched ? "已鎖定" : `-${fmtPct(fig?.disasterPct ?? 10, { digits: 0 })}`}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-muted-foreground">單幣方向曝險上限</span>
            <span className="v2-num text-foreground">{fig?.singleCoinCapPct ? `${fig.singleCoinCapPct}%` : "50%"}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-muted-foreground">合約槓桿倍數</span>
            <span className="v2-num text-foreground">{fig?.contractLeverage ? `${fig.contractLeverage}x` : "—"}</span>
          </div>
          <div className="flex justify-between items-center">
            <span className="text-muted-foreground">OKX 實盤執行通道</span>
            <span className="inline-flex items-center gap-1 v2-num" style={{ color: "var(--v2-down)" }}>
              <Lock className="size-3" /> 程式層硬鎖
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
