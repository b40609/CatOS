import { lazy, Suspense, useState } from "react";
import { ArrowUpRight, Layers3 } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { usePortfolioDashboard } from "@/state/dashboardData";
import { useRouter } from "@/lib/router";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";

const PaperDetails = lazy(() => import("./PaperDetails"));
const DemoDetails = lazy(() => import("./DemoDetails"));

export function PortfolioAccess() {
  const mode = useV2WorkspaceStore((s) => s.envMode);
  const portfolio = usePortfolioDashboard();
  const { navigate } = useRouter();
  const [open, setOpen] = useState(false);
  if (mode === "live" || portfolio?.showcase) return null;
  const local = mode === "local";
  return (
    <div className="mx-3 mt-1 flex flex-wrap items-center gap-2 text-t2 text-muted-foreground">
      <Layers3 className="size-3.5" />
      <span>{local ? "下方為單一 Bot · 四策略另計" : "OKX 模擬 · 四策略組合"}</span>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogTrigger className="ml-auto inline-flex items-center gap-1 rounded-md border border-border bg-secondary/60 px-2.5 py-1 font-medium text-foreground hover:bg-secondary">
          {local ? "四策略虛擬帳戶" : "連線與對帳"}<ArrowUpRight className="size-3.5" />
        </DialogTrigger>
        <DialogContent className="max-w-4xl gap-3 p-4 sm:p-6">
          <DialogTitle>{local ? "四策略虛擬帳戶" : "OKX 模擬 · 連線與對帳"}</DialogTitle>
          <DialogDescription>
            {local ? "免金鑰，手動推進。獨立於單一 Bot 和 OKX 模擬帳戶。" : "只限專用模擬帳戶。實盤鎖定。帳本快照不代表已全平。"}
          </DialogDescription>
          <Suspense fallback={<p>讀取中…</p>}>
            {local ? <PaperDetails /> : <DemoDetails />}
          </Suspense>
          <div className="flex flex-wrap gap-4 border-t border-border pt-3 text-t2">
            <button onClick={() => navigate(local ? "/risk" : "/demo-bot")}>
              {local ? "風控中心 · 暫停新增與 Paper 全平" : "帳戶預檢與最小單測試"} ↗
            </button>
            <button onClick={() => navigate("/strategies")}>策略中心 ↗</button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
