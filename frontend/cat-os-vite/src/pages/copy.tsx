import { useState } from "react";
import { createFileRoute } from "@tanstack/react-router";
import { Plus, ShieldCheck, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { AppShell } from "@/components/catos/shell";
import { CatModuleHeader, CatSubTabs, PlannedModulePanel } from "@/components/catos/cat-subtabs";
import { V2Tooltip } from "@/v2/components/V2Tooltip";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/copy")({
  head: () => ({ meta: [{ title: "鏈上鏡像 · catOS" }] }),
  component: CopyMirrorPage,
});

type MirrorTab = "rules" | "leaderboard" | "watchlist" | "signals";

interface MirrorRuleDraft {
  id: string;
  label: string;
  address: string;
  chain: "Hyperliquid" | "EVM";
  direction: "follow" | "inverse";
  allocPct: string;
  maxOrderUsdt: string;
  enabled: boolean;
}

const DRAFT_STORAGE_KEY = "catos_mirror_rule_drafts_v1";

function loadDrafts(): MirrorRuleDraft[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(DRAFT_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function CopyMirrorPage() {
  const [tab, setTab] = useState<MirrorTab>("rules");
  const [drafts, setDrafts] = useState<MirrorRuleDraft[]>(loadDrafts);
  const [label, setLabel] = useState("");
  const [address, setAddress] = useState("");
  const [chain, setChain] = useState<"Hyperliquid" | "EVM">("Hyperliquid");
  const [direction, setDirection] = useState<"follow" | "inverse">("follow");
  const [allocPct, setAllocPct] = useState("10");
  const [maxOrderUsdt, setMaxOrderUsdt] = useState("500");

  const persist = (next: MirrorRuleDraft[]) => {
    setDrafts(next);
    try {
      window.localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // 忽略私密模式儲存例外
    }
  };

  const addDraft = () => {
    const cleanAddr = address.trim();
    if (!/^0x[a-fA-F0-9]{10,}$/.test(cleanAddr)) {
      toast.error("請輸入有效的 0x 鏈上錢包地址");
      return;
    }
    const item: MirrorRuleDraft = {
      id: `${Date.now()}`,
      label: label.trim() || `鏡像地址 ${drafts.length + 1}`,
      address: cleanAddr,
      chain,
      direction,
      allocPct: allocPct || "10",
      maxOrderUsdt: maxOrderUsdt || "500",
      enabled: false,
    };
    persist([item, ...drafts]);
    setLabel("");
    setAddress("");
    toast.success("已儲存鏡像規則草稿（二期接通鏈上監聽與執行引擎後啟用）");
  };

  const removeDraft = (id: string) => {
    persist(drafts.filter((d) => d.id !== id));
  };

  return (
    <AppShell>
      <div className="mx-auto w-full max-w-[1640px] space-y-3">
        <CatModuleHeader
          eyebrow="ON-CHAIN MIRROR"
          title="鏈上鏡像"
          desc="追蹤鏈上聰明錢地址與倉位異動，並預留「指定錢包地址自動鏡像下單」規則介面（強制受 CatOS 風控與 Kill-Switch 管轄）。"
          tabs={
            <CatSubTabs
              value={tab}
              onChange={setTab}
              items={[
                { id: "rules", label: "指定地址鏡像規則", count: drafts.length, status: "planned" },
                { id: "leaderboard", label: "鏈上聰明錢排行", status: "planned" },
                { id: "watchlist", label: "地址監控名單", status: "planned" },
                { id: "signals", label: "訊號觀察", status: "planned" },
              ]}
            />
          }
        />

        {tab === "rules" && (
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            {/* 新增指定地址鏡像規則（規格草稿） */}
            <section className="rounded-md border border-border bg-surface xl:col-span-5">
              <header className="flex items-center justify-between border-b border-border/80 px-4 py-2.5">
                <h2 className="text-t4 font-semibold text-foreground">新增指定地址鏡像規則（草稿）</h2>
                <span className="rounded border border-border bg-background/70 px-1.5 py-0.5 font-mono text-t1 text-muted-foreground">
                  二期接通執行引擎
                </span>
              </header>
              <div className="space-y-3 p-4 text-t2">
                <div className="space-y-1">
                  <label className="text-muted-foreground">目標地址名稱（備註）</label>
                  <input
                    value={label}
                    onChange={(e) => setLabel(e.target.value)}
                    placeholder="例如：Hyperliquid 主力趨勢大戶 #1"
                    className="h-9 w-full rounded border border-border bg-background/80 px-2.5 text-base sm:text-t3 text-foreground outline-none focus:border-primary/60"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-muted-foreground">指定監聽錢包地址（0x...）</label>
                  <input
                    value={address}
                    onChange={(e) => setAddress(e.target.value)}
                    placeholder="0x..."
                    className="h-9 w-full rounded border border-border bg-background/80 px-2.5 font-mono text-base sm:text-t3 text-foreground outline-none focus:border-primary/60"
                  />
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="space-y-1">
                    <label className="text-muted-foreground">監聽來源</label>
                    <CatSubTabs
                      value={chain}
                      onChange={setChain}
                      items={[
                        { id: "Hyperliquid", label: "Hyperliquid" },
                        { id: "EVM", label: "EVM 鏈上" },
                      ]}
                      className="w-full"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">鏡像方向</label>
                    <CatSubTabs
                      value={direction}
                      onChange={setDirection}
                      items={[
                        { id: "follow", label: "正向跟單" },
                        { id: "inverse", label: "反向跟單" },
                      ]}
                      className="w-full"
                    />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="space-y-1">
                    <label className="text-muted-foreground">鏡像資金上限（% 權益）</label>
                    <input
                      type="number"
                      min={1}
                      max={50}
                      value={allocPct}
                      onChange={(e) => setAllocPct(e.target.value)}
                      className="h-9 w-full rounded border border-border bg-background/80 px-2.5 font-mono text-base sm:text-t3 text-foreground outline-none focus:border-primary/60"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-muted-foreground">每筆委託金額上限（USDT）</label>
                    <input
                      type="number"
                      min={10}
                      value={maxOrderUsdt}
                      onChange={(e) => setMaxOrderUsdt(e.target.value)}
                      className="h-9 w-full rounded border border-border bg-background/80 px-2.5 font-mono text-base sm:text-t3 text-foreground outline-none focus:border-primary/60"
                    />
                  </div>
                </div>

                {/* CatOS 統一風控強制掛載聲明 */}
                <div className="flex items-start gap-2 rounded-md border border-ok/30 bg-ok/10 px-3 py-2 text-t1 text-foreground/90">
                  <ShieldCheck className="mt-0.5 size-4 shrink-0 text-ok" />
                  <span>
                    鏡像下單二期實作時將強制通過 CatOS 統一風控閘門：單幣曝險上限 50%、日損 Soft 5% / Hard 10% 鎖存與共用 Kill-Switch；且先跑 OKX 模擬盤驗證，絕不繞過實盤硬鎖。
                  </span>
                </div>

                <button
                  type="button"
                  onClick={addDraft}
                  className="inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-md border border-primary/50 bg-primary/15 text-t3 font-semibold text-primary hover:bg-primary/25 transition-colors cursor-pointer"
                >
                  <Plus className="size-4" />
                  <span>儲存鏡像規則草稿（本機）</span>
                </button>
              </div>
            </section>

            {/* 已儲存規則草稿清單 */}
            <section className="rounded-md border border-border bg-surface xl:col-span-7 flex flex-col">
              <header className="flex items-center justify-between border-b border-border/80 px-4 py-2.5">
                <h2 className="text-t4 font-semibold text-foreground">已建檔鏡像規則清單（{drafts.length}）</h2>
                <span className="font-mono text-t1 text-muted-foreground">目前僅存於瀏覽器本機 · 不發送委託</span>
              </header>
              <div className="flex-1 p-4">
                {drafts.length === 0 ? (
                  <div className="flex min-h-48 flex-col items-center justify-center gap-1.5 rounded-md border border-dashed border-border/70 bg-background/40 p-6 text-center">
                    <div className="text-t3 font-medium text-foreground">尚未建立指定地址鏡像規則</div>
                    <p className="max-w-md text-t2 text-muted-foreground">
                      你可以先在左側建立想追蹤與鏡像的錢包地址與風控上限；二期開放後端 Hyperliquid WebSocket 監聽與 OKX 模擬盤鏡像引擎後，即可直接啟用。
                    </p>
                  </div>
                ) : (
                  <div className="space-y-2">
                    {drafts.map((d) => (
                      <div
                        key={d.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border/80 bg-background/60 px-3.5 py-2.5"
                      >
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex items-center gap-2">
                            <span className="text-t3 font-semibold text-foreground">{d.label}</span>
                            <span className="rounded border border-border px-1.5 py-0.5 font-mono text-t1 text-muted-foreground">
                              {d.chain}
                            </span>
                            <span
                              className={cn(
                                "rounded border px-1.5 py-0.5 font-mono text-t1",
                                d.direction === "follow"
                                  ? "border-ok/35 bg-ok/10 text-ok"
                                  : "border-warn/35 bg-warn/10 text-warn",
                              )}
                            >
                              {d.direction === "follow" ? "正向鏡像" : "反向跟單"}
                            </span>
                          </div>
                          <div className="truncate font-mono text-t1 text-muted-foreground">{d.address}</div>
                        </div>
                        <div className="flex items-center gap-3 font-mono text-t2">
                          <span className="text-foreground/85">上限 {d.allocPct}% · 單筆 {d.maxOrderUsdt} U</span>
                          <span className="rounded border border-border px-1.5 py-0.5 text-t1 text-muted-foreground">待接引擎</span>
                          <V2Tooltip label="刪除此規則草稿" side="left">
                            <button
                              type="button"
                              aria-label="刪除此規則草稿"
                              onClick={() => removeDraft(d.id)}
                              className="grid size-7 place-items-center rounded border border-border text-muted-foreground hover:border-bad/50 hover:text-bad cursor-pointer"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          </V2Tooltip>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </div>
        )}

        {tab === "leaderboard" && (
          <PlannedModulePanel
            code="MIRROR / LEADERBOARD"
            title="鏈上聰明錢排行（Hyperliquid 實盤地址）"
            summary="依 30D/90D 實盤報酬、勝率、最大回撤、Sharpe 與持倉週期篩選鏈上永續交易地址，支援一鍵帶入「指定地址鏡像規則」。"
            capabilities={[
              "多維量化篩選（濾除高槓桿賭徒與單筆暴賺，保留長期穩定低回撤地址）",
              "支援正指追蹤與反指觀察雙榜單",
              "點擊任一地址檢視歷史開平倉點位與目前持倉",
            ]}
            dataSources={["Hyperliquid 公開 Clearinghouse / Leaderboard API（待二期授權接入）"]}
          />
        )}

        {tab === "watchlist" && (
          <PlannedModulePanel
            code="MIRROR / WATCHLIST"
            title="鏈上地址倉位監控名單"
            summary="即時追蹤指定地址的開倉、加倉、減倉與清倉異動，並可透過 OmniKeep 推送 Telegram 即時通知。"
            capabilities={[
              "多地址持倉明細與未實現盈虧一覽",
              "開平倉事件即時告警推播（對接 OmniKeep）",
            ]}
            dataSources={["Hyperliquid 公開地址狀態輪詢／訂閱（待授權）"]}
          />
        )}

        {tab === "signals" && (
          <PlannedModulePanel
            code="MIRROR / SIGNALS"
            title="鏈上與 AI 訊號觀察站"
            summary="聚合多位聰明錢地址的同向共振開倉訊號，並先在 CatOS 本機引擎執行歷史統計驗證與模擬盤追蹤，不做無風控喊單。"
            capabilities={[
              "多地址同向開倉共振偵測",
              "訊號事後 24H / 7D 勝率與最大回撤自動覆盤",
            ]}
            dataSources={["鏈上地址訂閱彙整 ＋ CatOS 本機驗證核心（待二期實作）"]}
          />
        )}
      </div>
    </AppShell>
  );
}
