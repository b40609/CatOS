import { useState, useEffect } from "react";
import { useRouter } from "@/lib/router";
import {
  CommandDialog,
  CommandInput,
  CommandList,
  CommandEmpty,
  CommandGroup,
  CommandItem,
  CommandSeparator,
} from "@/components/ui/command";
import {
  Activity,
  AlertOctagon,
  ArrowLeftRight,
  BarChart3,
  Bot,
  Building2,
  FlaskConical,
  Globe,
  LayoutDashboard,
  LayoutGrid,
  Newspaper,
  PanelBottom,
  Radio,
  Route,
  ScanLine,
  ScrollText,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Users,
  Wallet,
} from "lucide-react";
import { useLayoutStore, type LayoutPresetId } from "@/state/layoutStore";
import { usePersonalOs } from "@/state/personalOsStore";
import { useInspectorStore } from "@/state/inspectorStore";
import { useCatStore } from "@/state/catStore";
import { ACTIVE_STATES } from "@/contracts";
import { formatTimeframe } from "@/lib/format";
import { cn } from "@/lib/utils";
import { toast } from "sonner";

export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const { navigate } = useRouter();
  const { applyLayoutPreset } = useLayoutStore();
  const { overviewLayout, showStatusBar, setOverviewLayout, setShowStatusBar } = usePersonalOs();
  const { selectBot } = useInspectorStore();
  const bots = useCatStore((s) => s.bots);

  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if ((e.key === "k" || e.key === "K") && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setOpen((prev) => !prev);
        return;
      }
      if (e.key === "/" && !e.metaKey && !e.ctrlKey && !e.altKey) {
        const target = e.target as HTMLElement | null;
        if (
          target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.tagName === "SELECT" ||
            target.isContentEditable)
        ) {
          return;
        }
        e.preventDefault();
        setOpen(true);
      }
    };
    const openFromTrigger = () => setOpen(true);
    document.addEventListener("keydown", down);
    window.addEventListener("catos-open-command-palette", openFromTrigger);
    return () => {
      document.removeEventListener("keydown", down);
      window.removeEventListener("catos-open-command-palette", openFromTrigger);
    };
  }, []);

  const handleNav = (to: string) => {
    navigate(to);
    setOpen(false);
  };

  const handleApplyPreset = (preset: LayoutPresetId) => {
    applyLayoutPreset(preset);
    setOpen(false);
  };

  const handleSelectBot = (id: string) => {
    selectBot(id);
    navigate("/");
    setOpen(false);
    toast.info(`已聚焦機器人: ${id}`);
  };

  return (
    <CommandDialog open={open} onOpenChange={setOpen}>
      <CommandInput placeholder="輸入指令或快捷搜尋 (例如: 回測, 風控, T-Split, sim-control-sma)..." />
      <CommandList className="text-xs max-h-[380px]">
        <CommandEmpty>找不到符合的指令或目標</CommandEmpty>

        {/* 0. CatOS 作業系統控制 */}
        <CommandGroup heading="CatOS 作業系統個人化">
          <CommandItem
            onSelect={() => {
              setOverviewLayout(overviewLayout === "focus" ? "workspace" : "focus");
              navigate("/");
              setOpen(false);
            }}
            className="cursor-pointer"
          >
            {overviewLayout === "focus" ? <LayoutGrid className="mr-2 size-4 text-primary" /> : <Sparkles className="mr-2 size-4 text-primary" />}
            <span>{overviewLayout === "focus" ? "切換桌面排版：多窗分割工作台" : "切換桌面排版：流式聚焦桌面"}</span>
          </CommandItem>
          <CommandItem
            onSelect={() => {
              setOpen(false);
              window.dispatchEvent(new CustomEvent("catos-open-control-center"));
            }}
            className="cursor-pointer"
          >
            <SlidersHorizontal className="mr-2 size-4 text-primary" />
            <span>開啟 CatOS 控制中心（主題 · 密度 · 頂列釘選）</span>
          </CommandItem>
          <CommandItem
            onSelect={() => {
              setShowStatusBar(!showStatusBar);
              setOpen(false);
            }}
            className="cursor-pointer"
          >
            <PanelBottom className="mr-2 size-4 text-primary" />
            <span>{showStatusBar ? "隱藏底部 OS 狀態列" : "顯示底部 OS 狀態列"}</span>
          </CommandItem>
        </CommandGroup>

        <CommandSeparator />

        {/* 1. 市場與情報導航 */}
        <CommandGroup heading="市場與情報模組">
          <CommandItem onSelect={() => handleNav("/pro-chart")} className="cursor-pointer">
            <Activity className="mr-2 size-4 text-primary" />
            <span>專業圖表（多幣分頁 · KLineChart）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/markets")} className="cursor-pointer">
            <BarChart3 className="mr-2 size-4 text-primary" />
            <span>行情總覽（OKX 即時報價 · 漲跌 · 費率）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/radar")} className="cursor-pointer">
            <Radio className="mr-2 size-4 text-primary" />
            <span>異動雷達與 11 套自訂選幣</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/derivatives")} className="cursor-pointer">
            <Activity className="mr-2 size-4 text-primary" />
            <span>衍生品中心（期權 GEX · Hyperliquid · 費率 · CME）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/flows")} className="cursor-pointer">
            <ArrowLeftRight className="mr-2 size-4 text-primary" />
            <span>資金流中心（ETF · 現貨淨流入 · 穩定幣）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/us-stocks")} className="cursor-pointer">
            <Building2 className="mr-2 size-4 text-primary" />
            <span>美股市場（四大指數 · 11 板塊 RRG · 加密概念股）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/macro")} className="cursor-pointer">
            <Globe className="mr-2 size-4 text-primary" />
            <span>宏觀總經（FRED 淨流動性 · CFTC 持倉）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/news")} className="cursor-pointer">
            <Newspaper className="mr-2 size-4 text-primary" />
            <span>資訊早報（AI 早報對帳 · 財經日曆 · 公告）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/copy")} keywords={["mirror", "跟單", "鏡像"]} className="cursor-pointer">
            <Users className="mr-2 size-4 text-primary" />
            <span>鏈上鏡像（聰明錢排行 · 指定地址鏡像規則）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/account")} className="cursor-pointer">
            <Wallet className="mr-2 size-4 text-primary" />
            <span>帳戶與執行（OKX 模擬盤權益 · 持倉 · 排程）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/bot-studio")} className="cursor-pointer">
            <Bot className="mr-2 size-4 text-primary" />
            <span>機器人工作室（網格 · 定投 · 中性套利）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/ai-lab")} className="cursor-pointer">
            <SlidersHorizontal className="mr-2 size-4 text-primary" />
            <span>AI 結構分析與 8 維交易計畫審查</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/research-lab")} className="cursor-pointer">
            <FlaskConical className="mr-2 size-4 text-primary" />
            <span>研究與計算機（槓桿存活 · 月報熱圖 · 5 合 1 計算機）</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/live")} className="cursor-pointer">
            <ShieldCheck className="mr-2 size-4 text-bad" />
            <span>OKX 實盤閘門與安全硬鎖</span>
          </CommandItem>
        </CommandGroup>

        <CommandSeparator />

        <CommandGroup heading="核心頁面快速跳轉">
          <CommandItem onSelect={() => handleNav("/")} className="cursor-pointer">
            <LayoutDashboard className="mr-2 size-4 text-primary" />
            <span>系統總覽</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/strategies")} className="cursor-pointer">
            <Activity className="mr-2 size-4 text-primary" />
            <span>策略中心</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/backtest")} className="cursor-pointer">
            <FlaskConical className="mr-2 size-4 text-primary" />
            <span>歷史回測</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/optimization")} className="cursor-pointer">
            <SlidersHorizontal className="mr-2 size-4 text-primary" />
            <span>參數優化</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/validation")} className="cursor-pointer">
            <Route className="mr-2 size-4 text-primary" />
            <span>滾動驗證</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/review")} className="cursor-pointer">
            <ScanLine className="mr-2 size-4 text-primary" />
            <span>策略覆盤</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/bots")} className="cursor-pointer">
            <Bot className="mr-2 size-4 text-primary" />
            <span>實例監控</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/demo-bot")} className="cursor-pointer">
            <Radio className="mr-2 size-4 text-primary" />
            <span>模擬盤 Bot（OKX Demo）</span>
          </CommandItem>
          {/* 搜尋 kill-switch 等字時優先導到風控中心（Kill-Switch 總開關與鎖存狀態） */}
          <CommandItem
            onSelect={() => handleNav("/risk")}
            keywords={["kill-switch", "re-arm", "熔斷", "鎖存"]}
            className="cursor-pointer"
          >
            <ShieldCheck className="mr-2 size-4 text-primary" />
            <span>風控中心</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/logs")} className="cursor-pointer">
            <ScrollText className="mr-2 size-4 text-primary" />
            <span>系統日誌</span>
          </CommandItem>
          <CommandItem onSelect={() => handleNav("/settings")} className="cursor-pointer">
            <Settings2 className="mr-2 size-4 text-primary" />
            <span>系統設定</span>
          </CommandItem>
        </CommandGroup>

        <CommandSeparator />

        {/* 2. 戰情工作台排版 */}
        <CommandGroup heading="工作台排版預設 (Layout Presets)">
          <CommandItem onSelect={() => handleApplyPreset("tsplit")} className="cursor-pointer">
            <LayoutGrid className="mr-2 size-4 text-primary" />
            <span>T-Split 5卡標準戰情 (上下解耦定案版)</span>
          </CommandItem>
          <CommandItem onSelect={() => handleApplyPreset("quad")} className="cursor-pointer">
            <LayoutGrid className="mr-2 size-4 text-primary" />
            <span>4卡象限盯盤 (雙欄對稱 50:50)</span>
          </CommandItem>
          <CommandItem onSelect={() => handleApplyPreset("full9")} className="cursor-pointer">
            <LayoutGrid className="mr-2 size-4 text-primary" />
            <span>9卡全景對照 (全卡片並開)</span>
          </CommandItem>
          <CommandItem onSelect={() => handleApplyPreset("empty")} className="cursor-pointer">
            <LayoutGrid className="mr-2 size-4 text-muted-foreground" />
            <span>一鍵清空主畫面卡片 (自由自訂)</span>
          </CommandItem>
        </CommandGroup>

        <CommandSeparator />

        {/* 4. 機器人聚焦 */}
        <CommandGroup heading="策略機器人目標聚焦 (Bots)">
          {bots.length === 0 && (
            <CommandItem disabled className="text-muted-foreground">
              <Bot className="mr-2 size-4 text-muted-foreground" />
              <span>尚未取得模擬服務的 Bot 清單</span>
            </CommandItem>
          )}
          {bots.map((bot) => (
            <CommandItem key={bot.bot_id} onSelect={() => handleSelectBot(bot.bot_id)} className="cursor-pointer">
              <Bot className={cn("mr-2 size-4", ACTIVE_STATES.has(bot.state) ? "text-emerald-400" : "text-muted-foreground")} />
              <span>{bot.bot_id} ({bot.inst_id ?? "不適用"} · {formatTimeframe(bot.timeframe_ms)} · {bot.state})</span>
            </CommandItem>
          ))}
        </CommandGroup>

        <CommandSeparator />

        {/* 5. 風控處置 */}
        <CommandGroup heading="風控與應急處置 (Risk & Safety)">
          <CommandItem onSelect={() => handleNav("/risk")} keywords={["kill", "緊急停止"]} className="cursor-pointer">
            <AlertOctagon className="mr-2 size-4 text-bad" />
            <span>Emergency Kill-Switch · 前往風控中心</span>
          </CommandItem>
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  );
}
