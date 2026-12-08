import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { ShieldCheck, Database, Terminal, Server, RefreshCw, SlidersHorizontal } from "lucide-react";
import { AppShell, PageHead, Panel } from "@/components/catos/shell";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { Button } from "@/components/ui/button";
import { researchApi, type ResearchVersion } from "@/adapters/research-api-adapter";
import { useCatStore } from "@/state/catStore";
import { formatDecimal, formatRatioPct } from "@/lib/format";
import { backendSyncText } from "@/lib/status-truth";

export const Route = createFileRoute("/settings")({
  head: () => ({
    meta: [
      { title: "系統設定 — catOS" },
      { name: "description", content: "catOS 系統設定：本機服務連線、帳戶交易規則、預設風控門檻與外觀顯示。" },
    ],
  }),
  component: SettingsPage,
});

interface WorkspaceVersion {
  contract: string;
  build_id: string;
  current_build_id: string;
  restart_required: boolean;
  ui: string;
  observed_at: string;
}

function SettingsPage() {
  const defaultLimits = useCatStore((s) => s.killSwitch?.default_limits ?? null);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const [researchVer, setResearchVer] = useState<ResearchVersion | null>(null);
  const [workspaceVer, setWorkspaceVer] = useState<WorkspaceVersion | null>(null);
  const [checking, setChecking] = useState(false);
  const [online, setOnline] = useState(false);

  // notify：使用者按「檢測」時用 toast 回報結果；進頁面的自動檢測不跳通知
  const checkBackend = async (notify = false) => {
    setChecking(true);
    try {
      const ver = await researchApi.getVersion();
      setResearchVer(ver);
      setOnline(true);
      if (notify) toast.success("8770 連線正常");
      try {
        const wsRes = await fetch("/api/workspace/version");
        if (wsRes.ok) {
          const wsData = await wsRes.json();
          setWorkspaceVer(wsData);
        } else {
          setWorkspaceVer(null);
        }
      } catch {
        setWorkspaceVer(null);
      }
    } catch {
      if (notify) toast.error("連不到 8770 後端");
      setOnline(false);
      setResearchVer(null);
      setWorkspaceVer(null);
    } finally {
      setChecking(false);
    }
  };

  useEffect(() => {
    checkBackend();
  }, []);

  return (
    <AppShell>
      <PageHead
        code="SYSTEM // SETTINGS"
        title="系統設定"
        desc="本機服務連線與版本 · 帳戶交易規則 · 預設風控門檻 · 外觀顯示"
        right={
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={checking}
              onClick={() => checkBackend(true)}
              className="h-6 text-t2 font-mono border-border bg-surface hover:bg-surface-raised"
            >
              <RefreshCw className={checking ? "size-3 mr-1 animate-spin" : "size-3 mr-1"} /> 檢測 8770 連線
            </Button>
          </div>
        }
      />

      <div className="space-y-4">
        {/* ==================== 0. 外觀個人化入口（與系統設定分工） ==================== */}
        <Panel
          title={
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="size-3.5 text-primary" />
              <span>外觀個人化</span>
            </div>
          }
          meta={<span className="text-t1 font-mono text-muted-foreground">右側即時預覽抽屜</span>}
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-muted-foreground leading-relaxed">
              主題強調色、漲跌配色、卡片材質與圓角、介面語言、全域字級與外觀場景皆集中於右側「外觀個人化」抽屜，調整時可在左側即時預覽。
            </p>
            <button
              type="button"
              onClick={() => setPersonalizationOpen(true)}
              className="inline-flex min-h-[36px] shrink-0 items-center gap-1.5 rounded-lg border border-primary/50 bg-primary/14 px-3.5 text-xs font-semibold text-primary transition-colors hover:bg-primary/22 cursor-pointer"
            >
              <SlidersHorizontal className="size-3.5" />
              <span>開啟外觀個人化</span>
            </button>
          </div>
        </Panel>

        {/* ==================== 1. 即時後端服務與契約連線狀態 ==================== */}
        <Panel
          title={
            <div className="flex items-center gap-2">
              <Server className="size-3.5 text-primary" />
              <span>本機服務</span>
            </div>
          }
          meta={
            online ? (
              <span className="flex items-center gap-1.5 text-t2 font-mono text-up bg-up/10 border border-up/25 px-2 py-0.5 rounded">
                <span className="size-2 rounded-full bg-up" />
                <span>已連線</span>
              </span>
            ) : (
              <span className="flex items-center gap-1.5 text-t2 font-mono text-down bg-down/10 border border-down/25 px-2 py-0.5 rounded">
                <span className="size-2 rounded-full bg-down" />
                <span>未連線</span>
              </span>
            )
          }
        >
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 font-mono text-xs">
            <div className="rounded-lg border border-border/60 bg-background/40 p-2.5 space-y-1">
              <span className="text-t2 text-muted-foreground block">研究核心模式</span>
              <span className="text-xs font-bold text-foreground block">
                {online && researchVer ? researchVer.mode : "未連線（不適用）"}
              </span>
              <span className="text-t1 text-muted-foreground">單合約 · Decimal 核心</span>
            </div>

            <div className="rounded-lg border border-border/60 bg-background/40 p-2.5 space-y-1">
              <span className="text-t2 text-muted-foreground block">目前執行 Build ID</span>
              <span className="text-xs font-bold text-primary block truncate" title={online ? researchVer?.build_id : undefined}>
                {online && researchVer?.build_id ? `${researchVer.build_id.slice(0, 16)}...` : "不適用"}
              </span>
              <span className={researchVer?.restart_required || workspaceVer?.restart_required ? "text-t1 text-amber-400 font-semibold" : "text-t1 text-muted-foreground"}>
                {backendSyncText(online, researchVer, workspaceVer)}
              </span>
            </div>

            <div className="rounded-lg border border-border/60 bg-background/40 p-2.5 space-y-1">
              <span className="text-t2 text-muted-foreground block">工作區介面版本</span>
              <span className="text-xs font-bold text-foreground block">
                {online && workspaceVer ? workspaceVer.contract : "未連線（不適用）"}
              </span>
              <span className="text-t1 text-muted-foreground">僅限本機連線</span>
            </div>
          </div>
        </Panel>

        {/* ==================== 2. 帳戶交易規則 ==================== */}
        <Panel
          title="帳戶交易規則"
          meta={<span className="rounded bg-primary/10 border border-primary/20 px-2 py-0.5 text-t2 font-mono text-primary">執行保護</span>}
        >
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="rounded-lg border border-border/60 bg-background/40 p-3.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-foreground">保證金與持倉模式</span>
                <span className="rounded bg-secondary border border-border px-2 py-0.5 text-t2 font-mono text-muted-foreground">
                  USDT 永續合約
                </span>
              </div>
              <p className="font-mono text-sm font-bold text-foreground">
                全倉 (cross) · 單向淨持倉 (net_mode)
              </p>
              <p className="text-t3 text-muted-foreground leading-relaxed">
                所有金額、價格、部位與保證金一律採用高精度 Decimal 與 SQLite 帳本儲存，避免浮點數誤差。
              </p>
            </div>

            <div className="rounded-lg border border-border/60 bg-background/40 p-3.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-foreground">憑證隔離與委託保護</span>
                <span className="rounded bg-secondary border border-border px-2 py-0.5 text-t2 font-mono text-muted-foreground">
                  後端層管控
                </span>
              </div>
              <p className="font-mono text-sm font-bold text-foreground">
                前端零金鑰 · 實盤程式層硬鎖
              </p>
              <p className="text-t3 text-muted-foreground leading-relaxed">
                OKX 委託標記與風控閘門由後端 Supervisor 統一管控，前端不接觸 API 金鑰，實盤下單維持關閉。
              </p>
            </div>
          </div>
        </Panel>

        {/* ==================== 3. 系統環境與預設風控 ==================== */}
        <Panel
          title="系統環境與預設風控"
          meta={<span className="text-t2 font-mono text-muted-foreground">127.0.0.1:8770</span>}
        >
          <div className="space-y-3 text-xs">
            <div className="flex items-center justify-between border-b border-border/50 pb-2">
              <div className="flex items-center gap-2">
                <Terminal className="size-4 text-primary" />
                <span className="font-medium text-foreground">本機輕量架構</span>
              </div>
              <span className="font-mono text-muted-foreground">Python 3.11+ · SQLite (WAL) · 單機免外部資料庫</span>
            </div>

            <div className="flex items-center justify-between border-b border-border/50 pb-2">
              <div className="flex items-center gap-2">
                <Database className="size-4 text-primary" />
                <span className="font-medium text-foreground">本機服務位址</span>
              </div>
              <span className="font-mono text-muted-foreground">僅監聽 127.0.0.1（不對外網公開）</span>
            </div>

            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <ShieldCheck className="size-4 text-amber-400" />
                <span className="font-medium text-foreground">預設風控門檻</span>
              </div>
              <span className="font-mono text-muted-foreground">
                {defaultLimits
                  ? `有效槓桿上限 ${formatDecimal(defaultLimits.leverage, { digits: 1, suffix: "x" })} · 單幣占比 ${formatRatioPct(defaultLimits.symbol_share, { sign: false })} · Soft ${formatRatioPct(defaultLimits.soft_loss, { sign: false })} / Hard ${formatRatioPct(defaultLimits.hard_loss, { sign: false })}`
                  : "未連線（連線後讀取預設風控設定）"}
              </span>
            </div>
          </div>
        </Panel>
      </div>
    </AppShell>
  );
}
