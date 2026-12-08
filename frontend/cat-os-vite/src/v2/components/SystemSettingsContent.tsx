import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Database, RefreshCw, Server, ShieldCheck, Terminal } from "lucide-react";
import { researchApi, type ResearchVersion } from "@/adapters/research-api-adapter";
import { useCatStore } from "@/state/catStore";
import { formatDecimal, formatRatioPct } from "@/lib/format";
import { backendSyncText } from "@/lib/status-truth";
import { V2Tooltip } from "./V2Tooltip";

interface WorkspaceVersion {
  contract: string;
  build_id: string;
  current_build_id: string;
  restart_required: boolean;
  ui: string;
  observed_at: string;
}

/**
 * 系統連線、交易保護與預設風控（置中設定窗與 /settings 全頁共用）
 */
export function SystemSettingsContent() {
  const defaultLimits = useCatStore((s) => s.killSwitch?.default_limits ?? null);
  const [researchVer, setResearchVer] = useState<ResearchVersion | null>(null);
  const [workspaceVer, setWorkspaceVer] = useState<WorkspaceVersion | null>(null);
  const [checking, setChecking] = useState(false);
  const [online, setOnline] = useState(false);

  const checkBackend = async (notify = false) => {
    setChecking(true);
    try {
      const ver = await researchApi.getVersion();
      setResearchVer(ver);
      setOnline(true);
      if (notify) toast.success("本機服務連線正常");
      try {
        const wsRes = await fetch("/api/workspace/version");
        if (wsRes.ok) {
          setWorkspaceVer(await wsRes.json());
        } else {
          setWorkspaceVer(null);
        }
      } catch {
        setWorkspaceVer(null);
      }
    } catch {
      if (notify) toast.error("連不到本機後端服務");
      setOnline(false);
      setResearchVer(null);
      setWorkspaceVer(null);
    } finally {
      setChecking(false);
    }
  };

  useEffect(() => {
    void checkBackend(false);
  }, []);

  return (
    <div className="space-y-4">
      {/* 1. 本機服務狀態 */}
      <section
        className="rounded-xl p-4 space-y-3"
        style={{ background: "var(--v2-surface)", border: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Server className="size-4" style={{ color: "var(--v2-accent)" }} />
            <h3 className="text-t3 font-semibold text-foreground">本機服務</h3>
            <span
              className="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-t1 v2-num"
              style={{
                background: online ? "var(--v2-up-soft)" : "var(--v2-down-soft)",
                color: online ? "var(--v2-up)" : "var(--v2-down)",
              }}
            >
              <span
                className="size-1.5 rounded-full"
                style={{ background: online ? "var(--v2-up)" : "var(--v2-down)" }}
              />
              {online ? "已連線" : "未連線"}
            </span>
          </div>

          <V2Tooltip label="重新檢測本機服務連線" side="left">
            <button
              type="button"
              disabled={checking}
              onClick={() => void checkBackend(true)}
              aria-label="重新檢測連線"
              className="grid size-7 place-items-center rounded-md text-muted-foreground v2-icon-hover transition-colors cursor-pointer disabled:opacity-45"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              <RefreshCw className={`size-3.5 ${checking ? "animate-spin" : ""}`} />
            </button>
          </V2Tooltip>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-t2">
          <div
            className="rounded-lg p-2.5 space-y-1"
            style={{ background: "rgba(255,255,255,0.02)", border: "1px solid var(--v2-border)" }}
          >
            <div className="text-t1 text-muted-foreground">研究核心</div>
            <div className="v2-num font-semibold text-foreground truncate">
              {online && researchVer ? researchVer.mode : "未連線"}
            </div>
            <div className="text-t1 text-muted-foreground">單合約 · Decimal</div>
          </div>

          <div
            className="rounded-lg p-2.5 space-y-1"
            style={{ background: "rgba(255,255,255,0.02)", border: "1px solid var(--v2-border)" }}
          >
            <div className="text-t1 text-muted-foreground">Build ID</div>
            <div className="v2-num font-semibold truncate" style={{ color: "var(--v2-accent)" }}>
              {online && researchVer?.build_id ? researchVer.build_id.slice(0, 14) : "—"}
            </div>
            <div className="text-t1 text-muted-foreground truncate">
              {backendSyncText(online, researchVer, workspaceVer)}
            </div>
          </div>

          <div
            className="rounded-lg p-2.5 space-y-1"
            style={{ background: "rgba(255,255,255,0.02)", border: "1px solid var(--v2-border)" }}
          >
            <div className="text-t1 text-muted-foreground">介面契約</div>
            <div className="v2-num font-semibold text-foreground truncate">
              {online && workspaceVer ? workspaceVer.contract : "—"}
            </div>
            <div className="text-t1 text-muted-foreground">127.0.0.1 本機專用</div>
          </div>
        </div>
      </section>

      {/* 2. 帳戶交易規則 */}
      <section
        className="rounded-xl p-4 space-y-3"
        style={{ background: "var(--v2-surface)", border: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center gap-2">
          <ShieldCheck className="size-4" style={{ color: "var(--v2-accent)" }} />
          <h3 className="text-t3 font-semibold text-foreground">執行保護與帳戶規則</h3>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          <div
            className="rounded-lg p-3 space-y-1"
            style={{ background: "rgba(255,255,255,0.02)", border: "1px solid var(--v2-border)" }}
          >
            <div className="text-t1 text-muted-foreground">保證金與持倉</div>
            <div className="v2-num text-t3 font-semibold text-foreground">
              全倉 (cross) · 單向淨持倉
            </div>
            <p className="text-t1 text-muted-foreground leading-relaxed">
              金額、價格與保證金全由 Decimal 與 SQLite WAL 帳本記錄。
            </p>
          </div>

          <div
            className="rounded-lg p-3 space-y-1"
            style={{ background: "rgba(255,255,255,0.02)", border: "1px solid var(--v2-border)" }}
          >
            <div className="text-t1 text-muted-foreground">金鑰隔離與實盤保護</div>
            <div className="v2-num text-t3 font-semibold text-foreground">
              前端零金鑰 · 實盤程式層硬鎖
            </div>
            <p className="text-t1 text-muted-foreground leading-relaxed">
              委託與風控閘門由後端 Supervisor 管控，實盤下單維持關閉。
            </p>
          </div>
        </div>
      </section>

      {/* 3. 環境與預設風控門檻 */}
      <section
        className="rounded-xl p-4 space-y-2.5 text-t2"
        style={{ background: "var(--v2-surface)", border: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center justify-between gap-2 py-1" style={{ borderBottom: "1px solid var(--v2-border)" }}>
          <span className="inline-flex items-center gap-2 text-foreground/90">
            <Terminal className="size-3.5 text-muted-foreground" />
            架構
          </span>
          <span className="v2-num text-muted-foreground">Python 3.11+ · SQLite WAL</span>
        </div>

        <div className="flex items-center justify-between gap-2 py-1" style={{ borderBottom: "1px solid var(--v2-border)" }}>
          <span className="inline-flex items-center gap-2 text-foreground/90">
            <Database className="size-3.5 text-muted-foreground" />
            監聽位址
          </span>
          <span className="v2-num text-muted-foreground">127.0.0.1（僅限本機）</span>
        </div>

        <div className="flex items-center justify-between gap-2 py-1">
          <span className="inline-flex items-center gap-2 text-foreground/90">
            <ShieldCheck className="size-3.5" style={{ color: "var(--v2-warn)" }} />
            預設風控
          </span>
          <span className="v2-num text-muted-foreground text-right">
            {defaultLimits
              ? `${formatDecimal(defaultLimits.leverage, { digits: 1, suffix: "x" })} 槓桿 · 單幣 ${formatRatioPct(defaultLimits.symbol_share, { sign: false })} · Soft ${formatRatioPct(defaultLimits.soft_loss, { sign: false })} / Hard ${formatRatioPct(defaultLimits.hard_loss, { sign: false })}`
              : "未連線"}
          </span>
        </div>
      </section>
    </div>
  );
}
