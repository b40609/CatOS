import { useMemo, useState } from "react";
import { ArrowUpRight, ChevronDown, ChevronRight, Crosshair } from "lucide-react";
import { useRouter } from "@/lib/router";
import { useCatStore } from "@/state/catStore";
import { usePortfolioDashboard } from "@/state/dashboardData";
import {
  STRATEGY_SHORT_NAME,
  coinOf,
  fmtUsdt,
  heldRows,
  strategyLegs,
  strategyNotional,
} from "@/lib/portfolio-dashboard";
import { STRATEGY_COLOR, instanceStatus } from "@/adapters/strategy-instances-adapter";
import { formatDateTime, toPlotNumber } from "@/lib/format";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";

type SubTab = "strategies" | "positions" | "orders";

/**
 * 需求 7：策略與持倉卡片
 * - 策略實例（狀態、資金占比、倍率、累計收益、展開腿明細、與權益卡聯動聚焦）
 * - 持倉明細（跨策略拆帳、多空方向、槓桿、開倉均價/標記價/強平價、未實現盈虧）
 * - 委託單
 */
export function V2StrategiesCard() {
  const { navigate } = useRouter();
  const pf = usePortfolioDashboard();
  const pfData = pf?.data ?? null;

  const bots = useCatStore((s) => s.bots);
  const positions = useCatStore((s) => s.positions);

  const focusedStrategyId = useV2WorkspaceStore((s) => s.focusedStrategyId);
  const setFocusedStrategyId = useV2WorkspaceStore((s) => s.setFocusedStrategyId);
  const lang = useV2ThemeStore((s) => s.config.language);
  const isZh = lang !== "en";

  const [subTab, setSubTab] = useState<SubTab>("strategies");
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const held = useMemo(() => (pfData ? heldRows(pfData) : []), [pfData]);
  const pendingOrders = pfData?.account?.pending_orders ?? [];
  const runningCount = pf
    ? pfData?.instances.filter((i) => i.state === "running").length ?? 0
    : bots.filter((b) => b.state === "running").length;

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 卡片標頭（拖曳空白標題列可即時換位／分裂） */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-4 py-2.5 cursor-grab active:cursor-grabbing select-none"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <h3 className="text-t4 font-semibold text-foreground truncate">
            {isZh ? "策略與持倉" : "Strategies & Positions"}
          </h3>
          <span className="v2-num text-t1 text-muted-foreground">
            {runningCount} 運行
          </span>
        </div>

        <div className="flex items-center gap-1" role="tablist">
          {(
            [
              { id: "strategies", label: `策略 (${pf ? pfData?.instances.length ?? 0 : bots.length})` },
              { id: "positions", label: `持倉 (${pf ? held.length : positions.length})` },
              { id: "orders", label: `委託 (${pendingOrders.length})` },
            ] as const
          ).map((t) => {
            const on = subTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={on}
                onClick={() => setSubTab(t.id)}
                className="relative px-2 py-1 text-t1 font-medium transition-colors cursor-pointer"
                style={{ color: on ? "var(--v2-fg)" : "var(--v2-muted)" }}
              >
                {t.label}
                {on && (
                  <span
                    className="absolute right-1.5 bottom-0 left-1.5 h-[1.5px] rounded-full"
                    style={{ background: "var(--v2-accent)" }}
                  />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* 內容區 */}
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto divide-y" style={{ borderColor: "var(--v2-border)" }}>
        {subTab === "strategies" && pf && (
          <>
            {!pfData ? (
              <div className="p-6 text-center text-t2 text-muted-foreground">
                {pf.loading ? "正在載入策略實例…" : pf.error ?? "尚無策略資料"}
              </div>
            ) : (
              pfData.instances.map((inst) => {
                const sid = inst.strategy_id;
                const st = instanceStatus(inst);
                const pnl = toPlotNumber(inst.pnl_usdt);
                const notional = strategyNotional(inst, pfData.account?.marks);
                const legs = strategyLegs(inst, pfData.account?.marks);
                const color = STRATEGY_COLOR[sid] ?? "var(--v2-accent)";
                const expanded = expandedId === sid;
                const focused = focusedStrategyId === sid;

                return (
                  <div
                    key={sid}
                    style={{
                      borderColor: "var(--v2-border)",
                      background: focused ? `${color}0F` : "transparent",
                    }}
                  >
                    <div className="flex items-center gap-2.5 px-4 py-2.5 hover:bg-white/[0.025] transition-colors">
                      <button
                        type="button"
                        onClick={() => setExpandedId(expanded ? null : sid)}
                        aria-expanded={expanded}
                        className="flex flex-1 min-w-0 items-center gap-2.5 text-left cursor-pointer"
                      >
                        {expanded ? (
                          <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
                        ) : (
                          <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />
                        )}
                        <span className="size-2 rounded-full shrink-0" style={{ background: color }} />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-t3 font-semibold text-foreground truncate">
                              {STRATEGY_SHORT_NAME[sid] ?? inst.label}
                            </span>
                            <span
                              className="rounded px-1.5 py-0.5 text-t1 font-medium shrink-0"
                              style={{
                                background:
                                  st.tone === "ok"
                                    ? "var(--v2-up-soft)"
                                    : st.tone === "bad"
                                    ? "var(--v2-down-soft)"
                                    : "rgba(244,236,220,0.08)",
                                color:
                                  st.tone === "ok"
                                    ? "var(--v2-up)"
                                    : st.tone === "bad"
                                    ? "var(--v2-down)"
                                    : "var(--v2-muted)",
                              }}
                            >
                              {st.label}
                            </span>
                          </div>
                          <div className="v2-num mt-0.5 text-t1 text-muted-foreground truncate">
                            配比 {inst.alloc_pct}% · 倍率 {inst.multiplier}x · 名目 {fmtUsdt(notional) ?? "$0"} · {legs.length} 腿持倉
                          </div>
                        </div>
                      </button>

                      <div className="flex items-center gap-2 shrink-0">
                        <div className="text-right">
                          <div
                            className="v2-num text-t3 font-semibold"
                            style={{
                              color: pnl > 0 ? "var(--v2-up)" : pnl < 0 ? "var(--v2-down)" : "var(--v2-fg)",
                            }}
                          >
                            {fmtUsdt(pnl, { sign: true }) ?? "$0.00"}
                          </div>
                          <div className="text-t1 text-muted-foreground">累計損益</div>
                        </div>

                        <button
                          type="button"
                          onClick={() => setFocusedStrategyId(focused ? null : sid)}
                          title={focused ? "取消聚焦" : "於權益圖聚焦此策略"}
                          className="grid size-7 place-items-center rounded transition-colors cursor-pointer"
                          style={{
                            border: focused ? `1px solid ${color}` : "1px solid var(--v2-border)",
                            color: focused ? color : "var(--v2-muted)",
                          }}
                        >
                          <Crosshair className="size-3.5" />
                        </button>

                        <button
                          type="button"
                          onClick={() => navigate(`/strategy/${sid}`)}
                          title="開啟策略詳情頁"
                          className="grid size-7 place-items-center rounded text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                          style={{ border: "1px solid var(--v2-border)" }}
                        >
                          <ArrowUpRight className="size-3.5" />
                        </button>
                      </div>
                    </div>

                    {expanded && (
                      <div
                        className="px-4 pb-3 pt-2 space-y-2"
                        style={{ background: "rgba(244,236,220,0.02)", borderTop: "1px solid var(--v2-border)" }}
                      >
                        {inst.meta?.summary && (
                          <p className="text-t1 text-muted-foreground leading-relaxed">{inst.meta.summary}</p>
                        )}
                        {legs.length > 0 ? (
                          <div className="flex flex-wrap gap-1.5">
                            {legs.map((leg) => (
                              <span
                                key={leg.instId}
                                className="v2-num inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-t1"
                                style={{
                                  border: "1px solid var(--v2-border)",
                                  background: "var(--v2-bg)",
                                }}
                              >
                                <span
                                  style={{ color: leg.side === "long" ? "var(--v2-up)" : "var(--v2-down)" }}
                                >
                                  {leg.side === "long" ? "多" : "空"}
                                </span>
                                <span className="text-foreground font-medium">{leg.coin}</span>
                                <span className="text-muted-foreground">{fmtUsdt(leg.notional) ?? "—"}</span>
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-t1 text-muted-foreground">目前空倉等待下次調倉</span>
                        )}
                        {inst.last_run && (
                          <div className="v2-num text-t1 text-muted-foreground">
                            最近調倉：{formatDateTime(Date.parse(inst.last_run.ts))} · {inst.last_run.ok ? "正常" : inst.last_run.error ?? "異常"}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </>
        )}

        {subTab === "strategies" && !pf && (
          <>
            {bots.length === 0 ? (
              <div className="p-6 text-center text-t2 text-muted-foreground">本機虛擬模擬目前尚無運行中實例</div>
            ) : (
              bots.map((b) => (
                <div key={b.bot_id} className="flex items-center justify-between gap-2 px-4 py-2.5">
                  <div className="min-w-0">
                    <div className="text-t3 font-semibold text-foreground truncate">{b.strategy_id} · {b.symbol}</div>
                    <div className="v2-num text-t1 text-muted-foreground">狀態 {b.state} · 持倉 {b.position}</div>
                  </div>
                  <button
                    type="button"
                    onClick={() => navigate("/bots")}
                    className="inline-flex items-center gap-1 text-t1 cursor-pointer"
                    style={{ color: "var(--v2-accent)" }}
                  >
                    <span>管理</span>
                    <ArrowUpRight className="size-3.5" />
                  </button>
                </div>
              ))
            )}
          </>
        )}

        {subTab === "positions" && pf && (
          <>
            {held.length === 0 ? (
              <div className="p-6 text-center text-t2 text-muted-foreground">OKX 模擬盤目前無持倉</div>
            ) : (
              held.map((row) => {
                const pos = row.position!;
                const qty = toPlotNumber(row.qty);
                const isLong = qty >= 0;
                const upl = toPlotNumber(pos.upl_usdt);
                const ratio = toPlotNumber(pos.upl_ratio) * 100;
                return (
                  <div key={row.inst_id} className="px-4 py-2.5 space-y-1.5 hover:bg-white/[0.02]">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="text-t3 font-semibold text-foreground">{coinOf(row.inst_id)}</span>
                        <span
                          className="v2-num rounded px-1.5 py-0.5 text-t1 font-semibold"
                          style={{
                            background: isLong ? "var(--v2-up-soft)" : "var(--v2-down-soft)",
                            color: isLong ? "var(--v2-up)" : "var(--v2-down)",
                          }}
                        >
                          {isLong ? "多" : "空"} {pos.lever}x
                        </span>
                        <span className="v2-num text-t1 text-muted-foreground">
                          名目 {fmtUsdt(Math.abs(toPlotNumber(pos.notional_usdt))) ?? "—"}
                        </span>
                      </div>

                      <div className="text-right v2-num shrink-0">
                        <span
                          className="text-t3 font-semibold"
                          style={{ color: upl >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                        >
                          {fmtUsdt(upl, { sign: true }) ?? "$0"}
                        </span>
                        <span className="ml-1.5 text-t1 text-muted-foreground">
                          ({ratio >= 0 ? "+" : ""}
                          {ratio.toFixed(2)}%)
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-t1 text-muted-foreground v2-num">
                      <span>
                        均價 {pos.avg_px} · 標記 {pos.mark_px} · 強平 {pos.liq_px || "—"}
                      </span>
                      {/* 跨策略拆帳標記 */}
                      {row.shares.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1">
                          {row.shares.map((sh) => (
                            <span
                              key={sh.strategy_id}
                              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5"
                              style={{ background: "rgba(244,236,220,0.06)" }}
                            >
                              <span
                                className="size-1.5 rounded-full"
                                style={{ background: STRATEGY_COLOR[sh.strategy_id] ?? "var(--v2-accent)" }}
                              />
                              <span>{STRATEGY_SHORT_NAME[sh.strategy_id] ?? sh.strategy_id}</span>
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </>
        )}

        {subTab === "positions" && !pf && (
          <>
            {positions.length === 0 ? (
              <div className="p-6 text-center text-t2 text-muted-foreground">本機模擬目前無持倉</div>
            ) : (
              positions.map((p) => (
                <div key={p.bot_id} className="flex items-center justify-between px-4 py-2.5 text-t2">
                  <div>
                    <div className="font-semibold text-foreground">{p.symbol ?? p.inst_id ?? p.bot_id}</div>
                    <div className="v2-num text-t1 text-muted-foreground">數量 {p.position} · 均價 {p.average_entry ?? "—"}</div>
                  </div>
                  <span className="v2-num text-foreground">{p.unrealized_pnl ?? "—"}</span>
                </div>
              ))
            )}
          </>
        )}

        {subTab === "orders" && (
          <>
            {pendingOrders.length === 0 ? (
              <div className="p-6 text-center text-t2 text-muted-foreground">目前沒有掛單委託</div>
            ) : (
              pendingOrders.map((ord) => (
                <div key={ord.cl_ord_id} className="flex items-center justify-between px-4 py-2.5 text-t2 v2-num">
                  <div>
                    <span className="font-semibold text-foreground">{coinOf(ord.inst_id)}</span>
                    <span className="ml-2 text-t1 text-muted-foreground">{ord.side} · {ord.ord_type}</span>
                  </div>
                  <div className="text-right">
                    <div>{ord.sz} @ {ord.px}</div>
                    <div className="text-t1 text-muted-foreground">已成交 {ord.filled}</div>
                  </div>
                </div>
              ))
            )}
          </>
        )}
      </div>
    </div>
  );
}
