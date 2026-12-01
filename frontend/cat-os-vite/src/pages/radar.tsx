import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowUpDown,
  CandlestickChart,
  Filter,
  Flame,
  Radar,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import {
  fetchProRadar,
  type ProRadarResponse,
  type ProRadarRow,
} from "@/adapters/pro-analytics-adapter";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/radar")({
  component: RadarPage,
});

type RadarTab = "overview" | "accum" | "crowding" | "custom";
type SortKey = "change_24h_pct" | "change_7d_pct" | "rsi_4h" | "funding_apr_pct" | "atr_pct_4h";

function fmtNum(v: number, digits = 2, signed = false) {
  const s = v.toFixed(digits);
  return signed && v > 0 ? `+${s}` : s;
}

function RadarPage() {
  const [tab, setTab] = useState<RadarTab>("overview");
  const [activeTemplate, setActiveTemplate] = useState("all");
  const [sortKey, setSortKey] = useState<SortKey>("change_24h_pct");
  const [sortDesc, setSortDesc] = useState(true);
  const [data, setData] = useState<ProRadarResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = (tpl = activeTemplate) => {
    setLoading(true);
    setError(null);
    fetchProRadar(tpl)
      .then((res) => setData(res))
      .catch((err: Error) => setError(err.message || "載入雷達資料失敗"))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    load(activeTemplate);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTemplate]);

  const sortedRows = useMemo<ProRadarRow[]>(() => {
    const src = tab === "custom" ? (data?.rows ?? []) : (data?.all_rows ?? []);
    return [...src].sort((a, b) => {
      const diff = a[sortKey] - b[sortKey];
      return sortDesc ? -diff : diff;
    });
  }, [data, tab, sortKey, sortDesc]);

  const crowdingRows = useMemo(() => {
    const src = data?.all_rows ?? [];
    return [...src].sort(
      (a, b) => Math.max(b.crowding_long, b.crowding_short) - Math.max(a.crowding_long, a.crowding_short)
    );
  }, [data]);

  const toggleSort = (k: SortKey) => {
    if (sortKey === k) setSortDesc((v) => !v);
    else {
      setSortKey(k);
      setSortDesc(true);
    }
  };

  const tabs: { id: RadarTab; label: string }[] = [
    { id: "overview", label: "全市場行情與結構" },
    { id: "accum", label: "吸籌與資金費率極值" },
    { id: "crowding", label: "多空擁擠雙向排行" },
    { id: "custom", label: "自訂雷達（11 套專家範本）" },
  ];

  return (
    <AppShell>
      <div className="space-y-4">
        {/* 頂部控制列 */}
        <section className="panel p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold text-foreground flex items-center gap-2">
                <Radar className="size-4.5 text-primary" />
                <span>Sentrix 同級行情雷達與自訂條件選幣</span>
              </h1>
              <p className="mt-0.5 text-t2 text-muted-foreground">
                對本機授權 OKX 10 檔主力永續合約最新切面即時運算動能、RSI、ATR 波動分位、資金費率年化與 11 套專家雷達條件。
              </p>
            </div>
            <button
              type="button"
              onClick={() => load(activeTemplate)}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.04] px-3 text-t2 text-foreground/90 hover:bg-white/[0.08] cursor-pointer"
            >
              <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
              <span>重算切面</span>
            </button>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-white/[0.07] pt-3">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={cn(
                  "h-8 rounded-full px-3.5 text-t2 font-medium transition-colors cursor-pointer",
                  tab === t.id
                    ? "bg-primary/20 text-primary font-semibold"
                    : "bg-white/[0.04] text-muted-foreground hover:text-foreground"
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
        </section>

        {error && (
          <div className="panel border-rose-500/35 bg-rose-500/[0.08] p-4 text-t3 text-rose-300">
            {error}
          </div>
        )}

        {/* Tab 4: 11 套自訂雷達範本選擇器 */}
        {tab === "custom" && data && (
          <section className="panel p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <Filter className="size-4 text-primary" />
                <span>專家自訂雷達範本（點擊即時篩選）</span>
              </div>
              {activeTemplate !== "all" && (
                <button
                  type="button"
                  onClick={() => setActiveTemplate("all")}
                  className="text-t2 text-primary hover:underline cursor-pointer"
                >
                  顯示全部 10 檔
                </button>
              )}
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {data.templates.map((tpl) => {
                const selected = activeTemplate === tpl.id;
                return (
                  <button
                    key={tpl.id}
                    type="button"
                    onClick={() => setActiveTemplate(selected ? "all" : tpl.id)}
                    className={cn(
                      "rounded-xl border p-3 text-left transition-all cursor-pointer",
                      selected
                        ? "border-primary/75 bg-primary/[0.10]"
                        : "border-white/[0.08] bg-white/[0.02] hover:bg-white/[0.05]"
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-t3 font-semibold text-foreground">{tpl.name}</span>
                      <span
                        className={cn(
                          "rounded-full px-2 py-0.5 text-t1 font-semibold num",
                          (tpl.hits ?? 0) > 0
                            ? "bg-primary/18 text-primary"
                            : "bg-white/[0.06] text-muted-foreground"
                        )}
                      >
                        {tpl.hits ?? 0} 檔
                      </span>
                    </div>
                    <p className="mt-1 text-t1 text-muted-foreground leading-relaxed">
                      {tpl.description}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-1">
                      {tpl.conditions.map((c) => (
                        <span
                          key={c}
                          className="rounded bg-white/[0.05] px-1.5 py-0.5 text-t1 text-foreground/80 num"
                        >
                          {c}
                        </span>
                      ))}
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
        )}

        {/* Tab 3: 多空擁擠雙向條形圖（對標 Sentrix /tool/crowding） */}
        {tab === "crowding" && (
          <section className="panel p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-t4 font-semibold text-foreground">
                <Flame className="size-4 text-primary" />
                <span>合約多空擁擠度雙向排行（左：軋空風險 ｜ 右：多殺多風險）</span>
              </div>
              <span className="text-t1 text-muted-foreground">虛線門檻 45 為偏擠警戒線 · 評分不是預測</span>
            </div>

            <div className="divide-y divide-white/[0.06]">
              {crowdingRows.map((row, idx) => (
                <div
                  key={row.symbol}
                  className="grid grid-cols-12 items-center gap-2 py-2.5 text-t2 num"
                >
                  <div className="col-span-3 sm:col-span-2 flex items-center gap-2">
                    <span className="w-4 text-t1 text-muted-foreground">{idx + 1}</span>
                    <span className="font-semibold text-foreground">{row.base}</span>
                  </div>

                  {/* 左：空單擠（軋空風險） */}
                  <div className="col-span-4 flex items-center justify-end gap-2">
                    <span className="w-7 text-right text-emerald-400 font-medium">
                      {row.crowding_short}
                    </span>
                    <div className="relative h-2.5 w-full max-w-[180px] overflow-hidden rounded-full bg-white/[0.06]">
                      <div
                        className="absolute inset-y-0 right-0 rounded-full bg-emerald-400/80"
                        style={{ width: `${row.crowding_short}%` }}
                      />
                    </div>
                  </div>

                  <div className="col-span-1 text-center text-t1 text-muted-foreground">｜</div>

                  {/* 右：多單擠（多殺多風險） */}
                  <div className="col-span-4 sm:col-span-5 flex items-center gap-2">
                    <div className="relative h-2.5 w-full max-w-[180px] overflow-hidden rounded-full bg-white/[0.06]">
                      <div
                        className="absolute inset-y-0 left-0 rounded-full bg-rose-400/80"
                        style={{ width: `${row.crowding_long}%` }}
                      />
                    </div>
                    <span className="w-7 text-rose-400 font-medium">{row.crowding_long}</span>
                    <span className="hidden md:inline text-t1 text-muted-foreground">
                      費率年化 {fmtNum(row.funding_apr_pct, 1, true)}%
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* 主表格（適用於 全市場行情 / 吸籌費率極值 / 自訂雷達結果） */}
        {tab !== "crowding" && (
          <section className="panel overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-t2">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-white/[0.02] text-t1 text-muted-foreground">
                    <th className="px-3.5 py-2.5 font-medium">幣種 / 結構</th>
                    <th className="px-3 py-2.5 font-medium text-right">收盤價</th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("change_24h_pct")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>24H</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("change_7d_pct")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>7D</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("rsi_4h")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>RSI(4H)</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("funding_apr_pct")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>資金費率 / 年化</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium text-right">
                      <button type="button" onClick={() => toggleSort("atr_pct_4h")} className="inline-flex items-center gap-1 hover:text-foreground cursor-pointer">
                        <span>ATR% / 乖離</span>
                        <ArrowUpDown className="size-3" />
                      </button>
                    </th>
                    <th className="px-3 py-2.5 font-medium">風險提醒 / 命中範本</th>
                    <th className="px-3 py-2.5 font-medium text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06] num">
                  {sortedRows.map((row) => (
                    <tr key={row.symbol} className="hover:bg-white/[0.03] transition-colors">
                      <td className="px-3.5 py-2.5">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-foreground">{row.base}</span>
                          <span className="rounded bg-white/[0.06] px-1.5 py-0.5 text-t1 text-muted-foreground">
                            {row.regime}
                          </span>
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-medium text-foreground">
                        {row.price >= 100
                          ? row.price.toLocaleString("en-US", { maximumFractionDigits: 2 })
                          : row.price.toFixed(4)}
                      </td>
                      <td className={cn("px-3 py-2.5 text-right font-semibold", row.change_24h_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtNum(row.change_24h_pct, 2, true)}%
                      </td>
                      <td className={cn("px-3 py-2.5 text-right", row.change_7d_pct >= 0 ? "text-up" : "text-down")}>
                        {fmtNum(row.change_7d_pct, 2, true)}%
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <span
                          className={cn(
                            "font-medium",
                            row.rsi_4h >= 65
                              ? "text-amber-300"
                              : row.rsi_4h <= 35
                              ? "text-emerald-400"
                              : "text-foreground/90"
                          )}
                        >
                          {row.rsi_4h.toFixed(1)}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <div className={row.funding_rate_pct < 0 ? "text-emerald-400 font-semibold" : "text-foreground"}>
                          {fmtNum(row.funding_rate_pct, 4, true)}%
                        </div>
                        <div className="text-t1 text-muted-foreground">
                          年化 {fmtNum(row.funding_apr_pct, 1, true)}% · {row.funding_trend}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <div>{row.atr_pct_4h.toFixed(2)}%</div>
                        <div className="text-t1 text-muted-foreground">
                          {fmtNum(row.extension_atr, 2, true)} ATR
                        </div>
                      </td>
                      <td className="px-3 py-2.5 font-sans">
                        {row.risk_flags.length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {row.risk_flags.map((f) => (
                              <span
                                key={f}
                                className="inline-flex items-center gap-1 rounded bg-amber-500/12 px-1.5 py-0.5 text-t1 text-amber-300"
                              >
                                <AlertTriangle className="size-3" />
                                {f}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-t1 text-muted-foreground">
                            命中 {row.matched_templates.length} 項條件
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <Link
                            to="/pro-chart"
                            title="開專業圖表"
                            className="inline-flex h-7 items-center gap-1 rounded-md border border-white/[0.10] px-2 text-t1 text-foreground/85 hover:bg-white/[0.06]"
                          >
                            <CandlestickChart className="size-3" />
                            <span>看圖</span>
                          </Link>
                          <Link
                            to="/ai-lab"
                            title="開 SMC 與計畫審查"
                            className="inline-flex h-7 items-center gap-1 rounded-md border border-primary/35 bg-primary/10 px-2 text-t1 text-primary hover:bg-primary/20"
                          >
                            <Sparkles className="size-3" />
                            <span>審查</span>
                          </Link>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {!loading && sortedRows.length === 0 && (
                    <tr>
                      <td colSpan={9} className="px-4 py-8 text-center text-t3 text-muted-foreground">
                        目前沒有符合此條件範本的幣種，請切換其他專家範本檢視。
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </div>
    </AppShell>
  );
}
