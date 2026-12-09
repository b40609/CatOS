import { useEffect, useMemo, useState } from "react";
import { Award, CheckCircle2, Radar, Search } from "lucide-react";
import {
  fetchIntelV2CardsData,
  fetchIntelV2Proof,
  type IntelV2CardsPayload,
  type IntelV2ProofPayload,
  type IntelV2SignalCard,
} from "@/adapters/intel-v2-adapter";
import {
  CLOSE_REASON_ZH,
  fmtIntelPct,
  fmtIntelPrice,
  fmtShortTime,
  GRADE_STYLE,
} from "./intel-format";

function cardLivePnlPct(card: IntelV2SignalCard): number | null {
  const px = card.close_price ?? card.last_price;
  if (px === null || px === undefined || !card.open_price || card.open_price <= 0) return null;
  const raw = ((px - card.open_price) / card.open_price) * 100;
  return card.direction < 0 ? -raw : raw;
}

export function IntelCardsProofSection({ focusProof = false }: { focusProof?: boolean }) {
  const [proofDays, setProofDays] = useState<30 | 90 | 180>(90);
  const [proofMovePct, setProofMovePct] = useState<10 | 20 | 30>(20);
  const [proof, setProof] = useState<IntelV2ProofPayload | null>(null);
  const [proofLoading, setProofLoading] = useState(true);
  const [proofErr, setProofErr] = useState<string | null>(null);

  const [cardState, setCardState] = useState<"open" | "closed">("open");
  const [dirFilter, setDirFilter] = useState<"all" | "long" | "short">("all");
  const [stageFilter, setStageFilter] = useState<string>("all");
  const [query, setQuery] = useState("");
  const [cardsData, setCardsData] = useState<IntelV2CardsPayload | null>(null);
  const [cardsLoading, setCardsLoading] = useState(true);
  const [cardsErr, setCardsErr] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setProofLoading(true);
    setProofErr(null);
    void fetchIntelV2Proof(proofDays, proofMovePct)
      .then((res) => {
        if (alive) setProof(res);
      })
      .catch((e: Error) => {
        if (alive) setProofErr(e.message || "讀取 /proof 失敗");
      })
      .finally(() => {
        if (alive) setProofLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [proofDays, proofMovePct]);

  useEffect(() => {
    let alive = true;
    setCardsLoading(true);
    setCardsErr(null);
    void fetchIntelV2CardsData(cardState, 120)
      .then((res) => {
        if (alive) setCardsData(res);
      })
      .catch((e: Error) => {
        if (alive) setCardsErr(e.message || "讀取異動卡失敗");
      })
      .finally(() => {
        if (alive) setCardsLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [cardState]);

  const filteredCards = useMemo(() => {
    const q = query.trim().toUpperCase();
    return (cardsData?.items ?? []).filter((c) => {
      if (dirFilter === "long" && c.direction <= 0) return false;
      if (dirFilter === "short" && c.direction >= 0) return false;
      if (stageFilter !== "all" && c.stage !== stageFilter) return false;
      if (q && !c.symbol.toUpperCase().includes(q)) return false;
      return true;
    });
  }, [cardsData, dirFilter, stageFilter, query]);

  const cardStyle = {
    background: "var(--v2-leaf-bg)",
    border: "1px solid var(--v2-leaf-border)",
  };

  const proofBlock = (
    <section
      data-testid="intel-v2-proof-section"
      className="rounded-xl p-4 space-y-3"
      style={cardStyle}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Award className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
          <h2 className="text-t3 font-semibold text-foreground">
            不倖存者偏差勝率證明（/proof）
          </h2>
          {proof && (
            <span className="v2-num text-t1 text-muted-foreground">
              回看 {proof.lookback_days} 天 · 達標門檻 ±{proof.move_pct}%
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center rounded-[9px] p-0.5" style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}>
            {([30, 90, 180] as const).map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setProofDays(d)}
                className="rounded-[7px] px-2 py-0.5 text-t1 font-medium cursor-pointer"
                style={{
                  background: proofDays === d ? "rgba(255,255,255,0.10)" : "transparent",
                  color: proofDays === d ? "var(--v2-fg)" : "var(--v2-muted)",
                }}
              >
                {d}D
              </button>
            ))}
          </div>

          <div className="inline-flex items-center rounded-[9px] p-0.5" style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}>
            {([10, 20, 30] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setProofMovePct(m)}
                className="rounded-[7px] px-2 py-0.5 text-t1 font-medium cursor-pointer"
                style={{
                  background: proofMovePct === m ? "rgba(255,255,255,0.10)" : "transparent",
                  color: proofMovePct === m ? "var(--v2-fg)" : "var(--v2-muted)",
                }}
              >
                ±{m}%
              </button>
            ))}
          </div>
        </div>
      </div>

      {proofErr ? (
        <div className="rounded-lg p-3 text-t2 text-down" style={{ background: "rgba(240,90,103,0.08)", border: "1px solid rgba(240,90,103,0.3)" }}>
          {proofErr}
        </div>
      ) : proofLoading && !proof ? (
        <div className="py-6 text-center text-t2 text-muted-foreground">正在計算 24h 凍結證明樣本…</div>
      ) : proof ? (
        <>
          <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
            <div className="rounded-lg p-3" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
              <div className="text-t1 text-muted-foreground">總樣本 / 已凍結</div>
              <div className="v2-num mt-1 text-t4 font-semibold text-foreground">
                {proof.cards_total} / {proof.resolved}
              </div>
              <div className="v2-num mt-0.5 text-t1 text-muted-foreground">
                缺價不剔除 {proof.unresolved_no_price} · 待凍結 {proof.pending}
              </div>
            </div>

            <div className="rounded-lg p-3" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
              <div className="text-t1 text-muted-foreground">上漲 ≥{proof.move_pct}% 勝率</div>
              <div className="v2-num mt-1 text-t4 font-semibold" style={{ color: "var(--v2-up)" }}>
                {fmtIntelPct(proof.up_rate_pct, 2, false)}
              </div>
              <div className="v2-num mt-0.5 text-t1 text-muted-foreground">
                同波動基準 {fmtIntelPct(proof.baseline_up_pct, 2, false)}
                {proof.up_multiple !== null ? ` · ${proof.up_multiple.toFixed(2)}x` : ""}
              </div>
            </div>

            <div className="rounded-lg p-3" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
              <div className="text-t1 text-muted-foreground">下跌 ≥{proof.move_pct}% 比率</div>
              <div className="v2-num mt-1 text-t4 font-semibold" style={{ color: "var(--v2-down)" }}>
                {fmtIntelPct(proof.down_rate_pct, 2, false)}
              </div>
              <div className="v2-num mt-0.5 text-t1 text-muted-foreground">
                同波動基準 {fmtIntelPct(proof.baseline_down_pct, 2, false)}
                {proof.down_multiple !== null ? ` · ${proof.down_multiple.toFixed(2)}x` : ""}
              </div>
            </div>

            <div className="rounded-lg p-3" style={{ background: "rgba(255,255,255,0.025)", border: "1px solid var(--v2-border)" }}>
              <div className="text-t1 text-muted-foreground">超額勝率（vs 同波動鄰居）</div>
              <div className="v2-num mt-1 text-t4 font-semibold text-foreground">
                <span style={{ color: (proof.up_pp_vs_vol_matched ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>
                  多 {proof.up_pp_vs_vol_matched !== null ? `${proof.up_pp_vs_vol_matched >= 0 ? "+" : ""}${proof.up_pp_vs_vol_matched.toFixed(2)}pp` : "—"}
                </span>
              </div>
              <div className="v2-num mt-0.5 text-t1 text-muted-foreground">
                空 {proof.down_pp_vs_vol_matched !== null ? `${proof.down_pp_vs_vol_matched >= 0 ? "+" : ""}${proof.down_pp_vs_vol_matched.toFixed(2)}pp` : "—"}
              </div>
            </div>
          </div>

          {proof.daily.length > 0 && (
            <div className="overflow-x-auto rounded-lg" style={{ border: "1px solid var(--v2-border)" }}>
              <table className="w-full text-left text-t2">
                <thead>
                  <tr className="border-b border-white/[0.07] bg-white/[0.02] text-t1 text-muted-foreground whitespace-nowrap">
                    <th className="px-3 py-2 font-medium">日期</th>
                    <th className="px-3 py-2 font-medium text-right">開卡數</th>
                    <th className="px-3 py-2 font-medium text-right">已凍結</th>
                    <th className="px-3 py-2 font-medium text-right">實際達標 (漲 / 跌)</th>
                    <th className="px-3 py-2 font-medium text-right">基準期望 (漲 / 跌)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05] v2-num">
                  {[...proof.daily].reverse().slice(0, 14).map((d) => (
                    <tr key={d.day} className="hover:bg-white/[0.02] whitespace-nowrap">
                      <td className="px-3 py-2 text-foreground whitespace-nowrap">{d.day}</td>
                      <td className="px-3 py-2 text-right">{d.cards}</td>
                      <td className="px-3 py-2 text-right">{d.resolved}</td>
                      <td className="px-3 py-2 text-right">
                        <span style={{ color: "var(--v2-up)" }}>{d.up}</span>
                        <span className="mx-1 text-muted-foreground">/</span>
                        <span style={{ color: "var(--v2-down)" }}>{d.down}</span>
                      </td>
                      <td className="px-3 py-2 text-right text-muted-foreground">
                        {d.exp_up.toFixed(2)} / {d.exp_dn.toFixed(2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <p className="text-t1 text-muted-foreground leading-relaxed flex items-start gap-1.5">
            <CheckCircle2 className="size-3.5 shrink-0 mt-0.5" style={{ color: "var(--v2-accent)" }} />
            <span>{proof.method}</span>
          </p>
        </>
      ) : null}
    </section>
  );

  const cardsBlock = (
    <section className="rounded-xl overflow-hidden" style={cardStyle}>
      <div
        className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Radar className="size-4 shrink-0" style={{ color: "var(--v2-accent)" }} />
          <h2 className="text-t3 font-semibold text-foreground">5m → 4h 異動卡與事後檢討</h2>
          <div className="inline-flex items-center rounded-[9px] p-0.5" style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}>
            {(
              [
                { id: "open" as const, label: "開啟中" },
                { id: "closed" as const, label: "已結案" },
              ] as const
            ).map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => setCardState(s.id)}
                className="rounded-[7px] px-2.5 py-0.5 text-t1 font-medium cursor-pointer"
                style={{
                  background: cardState === s.id ? "rgba(255,255,255,0.10)" : "transparent",
                  color: cardState === s.id ? "var(--v2-fg)" : "var(--v2-muted)",
                }}
              >
                {s.label}
              </button>
            ))}
          </div>
          <span className="v2-num text-t1 text-muted-foreground">{filteredCards.length} 張</span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center gap-1">
            {(
              [
                { id: "all" as const, label: "全方向" },
                { id: "long" as const, label: "偏多" },
                { id: "short" as const, label: "偏空" },
              ] as const
            ).map((d) => (
              <button
                key={d.id}
                type="button"
                onClick={() => setDirFilter(d.id)}
                className="h-7 rounded-[7px] px-2 text-t1 font-medium cursor-pointer"
                style={{
                  background: dirFilter === d.id ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.03)",
                  color: dirFilter === d.id ? "var(--v2-accent)" : "var(--v2-muted)",
                  border: "1px solid var(--v2-border)",
                }}
              >
                {d.label}
              </button>
            ))}
          </div>

          <div className="inline-flex items-center gap-1">
            {["all", "5m", "15m", "1h", "4h"].map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => setStageFilter(st)}
                className="h-7 rounded-[7px] px-2 text-t1 font-medium cursor-pointer v2-num"
                style={{
                  background: stageFilter === st ? "rgba(255,255,255,0.10)" : "rgba(255,255,255,0.03)",
                  color: stageFilter === st ? "var(--v2-fg)" : "var(--v2-muted)",
                  border: "1px solid var(--v2-border)",
                }}
              >
                {st === "all" ? "全階" : st}
              </button>
            ))}
          </div>

          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜尋代號…"
              aria-label="搜尋異動卡代號"
              className="h-8 w-32 sm:w-40 rounded-[8px] pl-8 pr-2.5 text-base sm:text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
              style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}
            />
          </div>
        </div>
      </div>

      {cardsErr ? (
        <div className="p-4 text-t2 text-down">{cardsErr}</div>
      ) : cardsLoading && !cardsData ? (
        <div className="py-10 text-center text-t2 text-muted-foreground">正在讀取掃描異動卡…</div>
      ) : filteredCards.length === 0 ? (
        <div className="py-10 text-center text-t2 text-muted-foreground">目前篩選條件下無異動卡。</div>
      ) : (
        <>
          {/* 手機卡片清單 */}
          <div className="divide-y divide-white/[0.06] md:hidden">
            {filteredCards.map((c) => {
              const pnl = cardLivePnlPct(c);
              const isLong = c.direction >= 0;
              return (
                <div key={c.card_id} className="space-y-2 px-3.5 py-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span className="text-t3 font-semibold text-foreground">{c.symbol}</span>
                      <span
                        className="rounded px-1.5 py-0.5 text-t1 font-semibold"
                        style={{
                          background: isLong ? "var(--v2-up-soft)" : "var(--v2-down-soft)",
                          color: isLong ? "var(--v2-up)" : "var(--v2-down)",
                        }}
                      >
                        {isLong ? "偏多" : "偏空"}
                      </span>
                      <span className="v2-num rounded px-1.5 py-0.5 text-t1 text-muted-foreground" style={{ background: "rgba(255,255,255,0.06)" }}>
                        {c.stage}
                      </span>
                    </div>
                    <span
                      className="v2-num text-t3 font-semibold"
                      style={{ color: (pnl ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                    >
                      {fmtIntelPct(pnl)}
                    </span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 text-t1 v2-num">
                    <div>
                      <div className="text-muted-foreground">開卡 → 最新</div>
                      <div className="text-foreground">{fmtIntelPrice(c.open_price)} → {fmtIntelPrice(c.close_price ?? c.last_price)}</div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">MFE / MAE</div>
                      <div>
                        <span style={{ color: "var(--v2-up)" }}>{fmtIntelPct(c.mfe_pct, 1)}</span>
                        <span className="mx-1 text-muted-foreground">/</span>
                        <span style={{ color: "var(--v2-down)" }}>{fmtIntelPct(c.mae_pct, 1)}</span>
                      </div>
                    </div>
                    <div className="text-right">
                      <div className="text-muted-foreground">1h / 4h</div>
                      <div>{fmtIntelPct(c.ret_1h, 1)} / {fmtIntelPct(c.ret_4h, 1)}</div>
                    </div>
                  </div>
                  <div className="flex items-center justify-between text-t1 text-muted-foreground">
                    <span>{fmtShortTime(c.opened_ms)}</span>
                    <span>{c.close_reason ? CLOSE_REASON_ZH[c.close_reason] ?? c.close_reason : `ATR ${c.atr_pct?.toFixed(1) ?? "—"}%`}</span>
                  </div>
                </div>
              );
            })}
          </div>

          {/* 桌機完整表格 */}
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full text-left text-t2">
              <thead>
                <tr className="border-b border-white/[0.07] bg-white/[0.02] text-t1 text-muted-foreground whitespace-nowrap">
                  <th className="px-3.5 py-2.5 font-medium">幣種 / 方向 / 階</th>
                  <th className="px-3 py-2.5 font-medium">開卡時間</th>
                  <th className="px-3 py-2.5 font-medium text-right">開卡價 → 最新價</th>
                  <th className="px-3 py-2.5 font-medium text-right">方向報酬</th>
                  <th className="px-3 py-2.5 font-medium text-right">MFE / MAE</th>
                  <th className="px-3 py-2.5 font-medium text-right">1h / 4h / 24h</th>
                  <th className="px-3 py-2.5 font-medium text-right">日 ATR%</th>
                  <th className="px-3.5 py-2.5 font-medium text-right">狀態 / 退場原因</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05] v2-num">
                {filteredCards.map((c) => {
                  const pnl = cardLivePnlPct(c);
                  const isLong = c.direction >= 0;
                  const grade = c.signals?.grade;
                  const gs = grade ? GRADE_STYLE[grade] : null;
                  return (
                    <tr key={c.card_id} className="hover:bg-white/[0.025] transition-colors">
                      <td className="px-3.5 py-2.5 font-sans whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className="font-semibold text-foreground">{c.symbol}</span>
                          <span
                            className="rounded px-1.5 py-0.5 text-t1 font-semibold"
                            style={{
                              background: isLong ? "var(--v2-up-soft)" : "var(--v2-down-soft)",
                              color: isLong ? "var(--v2-up)" : "var(--v2-down)",
                            }}
                          >
                            {isLong ? "偏多" : "偏空"}
                          </span>
                          <span className="v2-num rounded px-1.5 py-0.5 text-t1 text-muted-foreground" style={{ background: "rgba(255,255,255,0.06)" }}>
                            {c.stage}
                          </span>
                          {grade && gs && (
                            <span className="v2-num rounded px-1.5 py-0.5 text-t1 font-semibold" style={{ background: gs.bg, color: gs.fg }}>
                              {grade}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-t1 text-muted-foreground whitespace-nowrap">
                        {fmtShortTime(c.opened_ms)}
                      </td>
                      <td className="px-3 py-2.5 text-right whitespace-nowrap text-foreground">
                        {fmtIntelPrice(c.open_price)} <span className="text-muted-foreground">→</span>{" "}
                        {fmtIntelPrice(c.close_price ?? c.last_price)}
                      </td>
                      <td
                        className="px-3 py-2.5 text-right font-semibold"
                        style={{ color: (pnl ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}
                      >
                        {fmtIntelPct(pnl)}
                      </td>
                      <td className="px-3 py-2.5 text-right whitespace-nowrap">
                        <span style={{ color: "var(--v2-up)" }}>{fmtIntelPct(c.mfe_pct, 1)}</span>
                        <span className="mx-1 text-muted-foreground">/</span>
                        <span style={{ color: "var(--v2-down)" }}>{fmtIntelPct(c.mae_pct, 1)}</span>
                      </td>
                      <td className="px-3 py-2.5 text-right whitespace-nowrap text-t1">
                        <span style={{ color: (c.ret_1h ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>{fmtIntelPct(c.ret_1h, 1)}</span>
                        <span className="mx-1 text-muted-foreground">/</span>
                        <span style={{ color: (c.ret_4h ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>{fmtIntelPct(c.ret_4h, 1)}</span>
                        <span className="mx-1 text-muted-foreground">/</span>
                        <span style={{ color: (c.ret_24h ?? 0) >= 0 ? "var(--v2-up)" : "var(--v2-down)" }}>{fmtIntelPct(c.ret_24h, 1)}</span>
                      </td>
                      <td className="px-3 py-2.5 text-right text-muted-foreground">
                        {c.atr_pct !== null ? `${c.atr_pct.toFixed(1)}%` : "—"}
                      </td>
                      <td className="px-3.5 py-2.5 text-right font-sans text-t1 text-muted-foreground whitespace-nowrap">
                        {c.close_reason ? CLOSE_REASON_ZH[c.close_reason] ?? c.close_reason : "追蹤中"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );

  return (
    <div className="space-y-4">
      {focusProof ? (
        <>
          {proofBlock}
          {cardsBlock}
        </>
      ) : (
        <>
          {cardsBlock}
          {proofBlock}
        </>
      )}
    </div>
  );
}
