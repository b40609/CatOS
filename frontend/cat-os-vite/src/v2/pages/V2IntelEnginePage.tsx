import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  Award,
  BarChart3,
  Coins,
  Globe,
  Radar,
  RefreshCw,
  TrendingUp,
} from "lucide-react";
import {
  fetchIntelV2Radar,
  fetchIntelV2StatusData,
  getCachedIntelV2Radar,
  getCachedIntelV2Status,
  isNoSnapshot,
  type IntelV2RadarPayload,
  type IntelV2StatusDto,
} from "@/adapters/intel-v2-adapter";
import { IntelRadarSection } from "@/v2/components/intel/IntelRadarSection";
import { fmtAgeSec } from "@/v2/components/intel/intel-format";
import { V2IconButton } from "@/v2/components/V2Tooltip";

const LazyIntelCardsProofSection = lazy(() =>
  import("@/v2/components/intel/IntelCardsProofSection").then((m) => ({
    default: m.IntelCardsProofSection,
  })),
);
const LazyIntelOptionsLabSection = lazy(() =>
  import("@/v2/components/intel/IntelOptionsLabSection").then((m) => ({
    default: m.IntelOptionsLabSection,
  })),
);
const LazyIntelOnchainMicroSection = lazy(() =>
  import("@/v2/components/intel/IntelOnchainMicroSection").then((m) => ({
    default: m.IntelOnchainMicroSection,
  })),
);
const LazyExternalMacroSection = lazy(() =>
  import("@/v2/components/intel/IntelExternalLegacyTabs").then((m) => ({
    default: m.IntelExternalMacroTab,
  })),
);
const LazyExternalUsStocksSection = lazy(() =>
  import("@/v2/components/intel/IntelExternalLegacyTabs").then((m) => ({
    default: m.IntelExternalUsStocksTab,
  })),
);

export type IntelEngineTab = "radar" | "cards" | "options" | "onchain" | "macro" | "us-stocks";

const TABS: Array<{ id: IntelEngineTab; label: string; icon: typeof Radar }> = [
  { id: "radar", label: "全市場雷達", icon: Radar },
  { id: "cards", label: "異動卡與證明", icon: Award },
  { id: "options", label: "期權實驗室", icon: BarChart3 },
  { id: "onchain", label: "鏈上籌碼與微結構", icon: Coins },
  { id: "macro", label: "總經流動性", icon: Globe },
  { id: "us-stocks", label: "美股板塊輪動", icon: TrendingUp },
];

export function V2IntelEnginePage({
  initialTab = "radar",
  focusProof = false,
}: {
  initialTab?: IntelEngineTab;
  focusProof?: boolean;
} = {}) {
  const [tab, setTab] = useState<IntelEngineTab>(initialTab);
  const tabBtnRefs = useRef<Partial<Record<IntelEngineTab, HTMLButtonElement | null>>>({});
  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);
  useEffect(() => {
    const el = tabBtnRefs.current[tab];
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "auto", inline: "center", block: "nearest" });
    }
  }, [tab]);

  const [status, setStatus] = useState<IntelV2StatusDto | null>(() => getCachedIntelV2Status() ?? null);
  const [radar, setRadar] = useState<IntelV2RadarPayload | null>(() => {
    const c = getCachedIntelV2Radar();
    return c && !isNoSnapshot(c) ? c : null;
  });
  const [noSnapHint, setNoSnapHint] = useState<string | null>(null);
  const [loading, setLoading] = useState(() => !getCachedIntelV2Radar());
  const [error, setError] = useState<string | null>(null);

  const loadCore = useCallback((force = false) => {
    setLoading(true);
    setError(null);
    setNoSnapHint(null);
    void Promise.allSettled([fetchIntelV2StatusData(force), fetchIntelV2Radar(force)]).then(
      ([stRes, rdRes]) => {
        if (stRes.status === "fulfilled") setStatus(stRes.value);
        if (rdRes.status === "fulfilled") {
          if (isNoSnapshot(rdRes.value)) {
            setRadar(null);
            setNoSnapHint(rdRes.value.hint);
          } else {
            setRadar(rdRes.value);
          }
        } else {
          setError(rdRes.reason instanceof Error ? rdRes.reason.message : "無法連線情報引擎 /api/intel-v2");
        }
        setLoading(false);
      },
    );
  }, []);

  useEffect(() => {
    loadCore(false);
  }, [loadCore]);

  const lastScan = status?.last_scan;

  return (
    <div data-testid="v2-intel-engine-page" className="mx-auto w-full max-w-[1860px] space-y-4">
      {/* 頂部情報引擎標頭與 6 大分頁導覽 */}
      <section
        className="rounded-xl p-3.5 sm:p-4 space-y-2.5 sm:space-y-3"
        style={{ background: "var(--v2-leaf-bg)", border: "1px solid var(--v2-leaf-border)" }}
      >
        <div className="flex items-start justify-between gap-2.5">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Activity className="size-4.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
              <h1 className="text-base font-semibold text-foreground">即時市場情報與掃描引擎</h1>
              <span
                className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-t1 text-muted-foreground v2-num"
                style={{ background: "rgba(255,255,255,0.04)", border: "1px solid var(--v2-border)" }}
              >
                <span
                  className="size-1.5 rounded-full shrink-0"
                  style={{
                    background: lastScan
                      ? (lastScan.age_s ?? 0) > 900
                        ? "var(--v2-warn)"
                        : "var(--v2-up)"
                      : "var(--v2-muted)",
                  }}
                />
                {lastScan
                  ? `${lastScan.universe_n.toLocaleString()} 檔宇宙 · 深度 ${lastScan.deep_n} 檔 · ${fmtAgeSec(lastScan.age_s)} · ${(lastScan.latency_ms / 1000).toFixed(1)}s`
                  : loading
                  ? "連線情報引擎中…"
                  : "尚無掃描快照"}
              </span>
            </div>
            <p className="hidden sm:block text-t2 text-muted-foreground">
              獨立 SQLite 5 分鐘常駐掃描（零金鑰公開唯讀端點、不碰帳本與下單）：全市場資金費光譜、SMF 矩陣、5m→4h 異動卡與不倖存者偏差勝率證明、Black-76 期權實驗室及鏈上籌碼。
            </p>
            <p className="sm:hidden text-t1 text-muted-foreground">
              獨立 SQLite 5 分鐘常駐掃描 · 零金鑰公開唯讀端點
            </p>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <V2IconButton
              tooltip="重新整理情報引擎快照"
              onClick={() => loadCore(true)}
              className="v2-icon-hover"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
            </V2IconButton>
          </div>
        </div>

        {/* 6 大分頁切換列 */}
        <div
          className="flex items-center gap-1.5 overflow-x-auto pt-2.5 sm:pt-3 pb-0.5 md:flex-wrap md:overflow-visible"
          style={{ borderTop: "1px solid var(--v2-border)", scrollbarWidth: "none" }}
          role="tablist"
          aria-label="情報引擎分頁"
        >
          {TABS.map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                key={t.id}
                ref={(el) => {
                  tabBtnRefs.current[t.id] = el;
                }}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTab(t.id)}
                className="inline-flex h-9 md:h-8 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-[9px] px-3 text-t2 font-medium transition-colors cursor-pointer"
                style={{
                  background: active ? "rgba(255, 255, 255, 0.095)" : "rgba(255, 255, 255, 0.025)",
                  border: active ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                  color: active ? "var(--v2-accent)" : "var(--v2-muted)",
                }}
              >
                <Icon className="size-3.5 shrink-0" />
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>
      </section>

      {error && (
        <div
          className="rounded-xl p-4 text-t2 text-down"
          style={{ background: "rgba(240,90,103,0.08)", border: "1px solid rgba(240,90,103,0.3)" }}
        >
          {error}
        </div>
      )}

      {tab === "radar" && (
        <>
          {noSnapHint ? (
            <div
              className="rounded-xl p-8 text-center space-y-2"
              style={{ background: "var(--v2-leaf-bg)", border: "1px solid var(--v2-leaf-border)" }}
            >
              <div className="text-t3 font-semibold text-foreground">尚無情報掃描器快照</div>
              <p className="text-t2 text-muted-foreground">
                請確認排程 <code className="v2-num">CatOS-IntelRadar-Scan-5m</code> 運行中，或手動執行{" "}
                <code className="v2-num">{noSnapHint}</code>。
              </p>
            </div>
          ) : radar ? (
            <IntelRadarSection radar={radar} />
          ) : (
            <div
              className="rounded-xl p-10 text-center text-t2 text-muted-foreground"
              style={{ background: "var(--v2-leaf-bg)", border: "1px solid var(--v2-leaf-border)" }}
            >
              正在讀取全市場 1,000+ 檔掃描快照…
            </div>
          )}
        </>
      )}

      {tab === "cards" && (
        <Suspense
          fallback={
            <div className="rounded-xl p-10 text-center text-t2 text-muted-foreground" style={{ background: "var(--v2-leaf-bg)", border: "1px solid var(--v2-leaf-border)" }}>
              載入異動卡與勝率證明模組中…
            </div>
          }
        >
          <LazyIntelCardsProofSection focusProof={focusProof} />
        </Suspense>
      )}

      {tab === "options" && (
        <Suspense
          fallback={
            <div className="rounded-xl p-10 text-center text-t2 text-muted-foreground" style={{ background: "var(--v2-leaf-bg)", border: "1px solid var(--v2-leaf-border)" }}>
              載入期權實驗室模組中…
            </div>
          }
        >
          <LazyIntelOptionsLabSection />
        </Suspense>
      )}

      {tab === "onchain" && (
        <Suspense
          fallback={
            <div className="rounded-xl p-10 text-center text-t2 text-muted-foreground" style={{ background: "var(--v2-leaf-bg)", border: "1px solid var(--v2-leaf-border)" }}>
              載入鏈上籌碼與微結構模組中…
            </div>
          }
        >
          <LazyIntelOnchainMicroSection />
        </Suspense>
      )}

      {tab === "macro" && (
        <Suspense
          fallback={
            <div className="rounded-xl p-10 text-center text-t2 text-muted-foreground" style={{ background: "var(--v2-leaf-bg)", border: "1px solid var(--v2-leaf-border)" }}>
              載入總經流動性與 CFTC COT 中…
            </div>
          }
        >
          <LazyExternalMacroSection />
        </Suspense>
      )}

      {tab === "us-stocks" && (
        <Suspense
          fallback={
            <div className="rounded-xl p-10 text-center text-t2 text-muted-foreground" style={{ background: "var(--v2-leaf-bg)", border: "1px solid var(--v2-leaf-border)" }}>
              載入美股大盤與板塊輪動中…
            </div>
          }
        >
          <LazyExternalUsStocksSection />
        </Suspense>
      )}
    </div>
  );
}

export default V2IntelEnginePage;
