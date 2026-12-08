import { useState, useEffect, useMemo } from "react";
import { createPortal } from "react-dom";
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
  AlertOctagon,
  Bot,
  CalendarDays,
  CandlestickChart,
  Cpu,
  History,
  Layers,
  LayoutDashboard,
  LayoutGrid,
  PanelBottom,
  Radar,
  Radio,
  Repeat2,
  ScrollText,
  Search,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Telescope,
  Wallet,
  X,
  type LucideIcon,
} from "lucide-react";
import { useLayoutStore, type LayoutPresetId } from "@/state/layoutStore";
import { usePersonalOs } from "@/state/personalOsStore";
import { useInspectorStore } from "@/state/inspectorStore";
import { useCatStore } from "@/state/catStore";
import { ACTIVE_STATES } from "@/contracts";
import { formatTimeframe } from "@/lib/format";
import { useIsMobile } from "@/hooks/use-mobile";
import { ROUTE_TO_GO_CHORD } from "@/lib/keyboard-shortcuts";
import { cn } from "@/lib/utils";
import { toast } from "sonner";

interface PageEntry {
  to: string;
  label: string;
  hint?: string;
  icon: LucideIcon;
  keywords?: string[];
}

/** 全站頁面目錄：手機搜尋頁的「全部功能」格狀入口與桌機指令面板共用同一份 */
const PAGE_GROUPS: { title: string; items: PageEntry[] }[] = [
  {
    title: "交易執行",
    items: [
      { to: "/", label: "帳戶總覽", icon: LayoutDashboard, keywords: ["home", "首頁", "overview"] },
      { to: "/performance", label: "交易績效", hint: "損益日曆 · 月報 · 勝率", icon: CalendarDays, keywords: ["performance", "review", "績效", "覆盤", "日曆"] },
      { to: "/risk", label: "帳戶風控系統", hint: "Kill-Switch · 鎖存", icon: ShieldCheck, keywords: ["kill-switch", "kill", "re-arm", "熔斷", "鎖存", "緊急停止", "風控"] },
      { to: "/live", label: "實盤檢核", hint: "安全檢核與硬鎖", icon: ShieldCheck, keywords: ["live", "實盤", "檢核"] },
      { to: "/logs", label: "事件日誌", hint: "系統事件流", icon: ScrollText, keywords: ["logs", "日誌", "事件"] },
      { to: "/account", label: "帳戶", hint: "權益 · 持倉 · 排程", icon: Wallet, keywords: ["account", "權益"] },
    ],
  },
  {
    title: "策略研發",
    items: [
      { to: "/strategies", label: "策略中心", hint: "策略庫 · 模擬盤", icon: Layers, keywords: ["strategies", "策略"] },
      { to: "/demo-bot", label: "OKX 模擬盤", hint: "OKX Demo", icon: Radio, keywords: ["demo", "bot", "模擬"] },
      { to: "/bots", label: "本機模擬盤", icon: Cpu, keywords: ["bots", "local", "本機"] },
      { to: "/backtest", label: "歷史回測", icon: History, keywords: ["backtest", "回測"] },
      { to: "/optimization", label: "參數優化", icon: Settings2, keywords: ["optimization", "優化"] },
      { to: "/validation", label: "滾動驗證", icon: Repeat2, keywords: ["walk-forward", "驗證"] },
    ],
  },
  {
    title: "行情看盤",
    items: [
      { to: "/pro-chart", label: "專業圖表", hint: "多幣分頁 K 線", icon: CandlestickChart, keywords: ["chart", "kline", "K線", "圖表"] },
      { to: "/radar", label: "行情雷達", hint: "異動與自訂選幣", icon: Radar, keywords: ["radar", "markets", "選幣", "異動", "行情"] },
      { to: "/intel-hub", label: "即時市場情報", hint: "總經 · 期權 · 套利 · 美股", icon: Telescope, keywords: ["intel", "macro", "GEX", "Hyperliquid", "美股", "情報"] },
    ],
  },
  {
    title: "系統管理",
    items: [
      { to: "/settings", label: "系統設定", icon: Settings2, keywords: ["settings", "設定"] },
    ],
  },
];

const QUICK_LINKS: { label: string; to: string }[] = [
  { label: "帳戶總覽", to: "/" },
  { label: "交易績效", to: "/performance" },
  { label: "帳戶風控系統", to: "/risk" },
  { label: "策略中心", to: "/strategies" },
  { label: "歷史回測", to: "/backtest" },
  { label: "專業圖表", to: "/pro-chart" },
  { label: "行情雷達", to: "/radar" },
  { label: "即時市場情報", to: "/intel-hub" },
];

const matches = (entry: PageEntry, q: string) =>
  [entry.label, entry.hint ?? "", entry.to, ...(entry.keywords ?? [])].some((s) => s.toLowerCase().includes(q));

/** 手機版：全螢幕搜尋頁（輸入框＋取消、常用標籤、分組格狀功能入口；有字才列結果） */
function MobileSearch({ onClose, onNavigate }: { onClose: () => void; onNavigate: (to: string) => void }) {
  const [query, setQuery] = useState("");
  const bots = useCatStore((s) => s.bots);
  const q = query.trim().toLowerCase();

  const results = useMemo(() => {
    if (!q) return [];
    return PAGE_GROUPS.flatMap((g) => g.items).filter((e) => matches(e, q));
  }, [q]);
  const botResults = useMemo(
    () => (q ? bots.filter((b) => `${b.bot_id} ${b.inst_id ?? ""}`.toLowerCase().includes(q)) : []),
    [q, bots]
  );

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="搜尋"
      className="fixed inset-0 z-50 flex flex-col bg-background pt-[var(--safe-top)] animate-in fade-in duration-150"
    >
      <form
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          if (results[0]) onNavigate(results[0].to);
        }}
        className="flex shrink-0 items-center gap-3 border-b border-white/[0.06] px-4 py-3"
      >
        <label className="flex h-11 min-w-0 flex-1 items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.05] px-3.5 focus-within:border-primary/60">
          <Search className="size-4 shrink-0 text-muted-foreground" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜尋頁面或功能"
            enterKeyHint="search"
            aria-label="搜尋頁面或功能"
            className="h-full min-w-0 flex-1 bg-transparent text-base text-foreground placeholder:text-muted-foreground focus:outline-none [&::-webkit-search-cancel-button]:hidden"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery("")}
              aria-label="清除"
              className="grid size-6 shrink-0 place-items-center rounded-full bg-white/[0.12] text-foreground/80 cursor-pointer"
            >
              <X className="size-3.5" />
            </button>
          )}
        </label>
        <button
          type="button"
          onClick={onClose}
          className="shrink-0 whitespace-nowrap px-1 text-base font-medium text-foreground cursor-pointer"
        >
          取消
        </button>
      </form>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-[max(1.5rem,var(--safe-bottom))]">
        {!q ? (
          <>
            <section className="pt-4">
              <h2 className="text-sm text-muted-foreground">常用</h2>
              <div className="mt-2.5 flex flex-wrap gap-2">
                {QUICK_LINKS.map((l) => (
                  <button
                    key={l.label}
                    type="button"
                    onClick={() => onNavigate(l.to)}
                    className="h-9 whitespace-nowrap rounded-full border border-white/[0.07] bg-white/[0.05] px-4 text-sm font-medium text-foreground/90 cursor-pointer active:bg-white/[0.1]"
                  >
                    {l.label}
                  </button>
                ))}
              </div>
            </section>

            <h2 className="mt-7 text-lg font-semibold text-foreground">全部功能</h2>
            {PAGE_GROUPS.map((group) => (
              <section key={group.title} className="mt-4">
                <h3 className="text-sm text-muted-foreground">{group.title}</h3>
                <div className="mt-3 grid grid-cols-4 gap-x-2 gap-y-4">
                  {group.items.map((item) => {
                    const Icon = item.icon;
                    return (
                      <button
                        key={item.to}
                        type="button"
                        onClick={() => onNavigate(item.to)}
                        className="flex min-w-0 flex-col items-center gap-2 cursor-pointer"
                      >
                        <span className="grid size-12 place-items-center rounded-[6px] border border-white/[0.07] bg-surface text-foreground/90 active:bg-white/[0.08]">
                          <Icon className="size-[22px]" strokeWidth={1.7} />
                        </span>
                        <span className="w-full text-center text-t3 leading-tight text-foreground/85">{item.label}</span>
                      </button>
                    );
                  })}
                </div>
              </section>
            ))}
          </>
        ) : results.length === 0 && botResults.length === 0 ? (
          <p className="pt-16 text-center text-sm text-muted-foreground">找不到「{query.trim()}」相關的頁面</p>
        ) : (
          <div className="pt-4 space-y-4">
            {results.length > 0 && (
              <div className="overflow-hidden rounded-[6px] border border-white/[0.07] bg-surface divide-y divide-white/[0.06]">
                {results.map((item) => {
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.to}
                      type="button"
                      onClick={() => onNavigate(item.to)}
                      className="flex min-h-14 w-full items-center gap-3 px-4 py-2.5 text-left cursor-pointer active:bg-white/[0.05]"
                    >
                      <Icon className="size-5 shrink-0 text-primary" strokeWidth={1.8} />
                      <span className="min-w-0 flex-1">
                        <span className="block text-base text-foreground">{item.label}</span>
                        {item.hint && <span className="block text-t3 text-muted-foreground">{item.hint}</span>}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
            {botResults.length > 0 && (
              <section>
                <h3 className="mb-2 text-sm text-muted-foreground">策略機器人</h3>
                <div className="overflow-hidden rounded-[6px] border border-white/[0.07] bg-surface divide-y divide-white/[0.06]">
                  {botResults.map((bot) => (
                    <button
                      key={bot.bot_id}
                      type="button"
                      onClick={() => onNavigate("/bots")}
                      className="flex min-h-14 w-full items-center gap-3 px-4 py-2.5 text-left cursor-pointer active:bg-white/[0.05]"
                    >
                      <Bot className={cn("size-5 shrink-0", ACTIVE_STATES.has(bot.state) ? "text-up" : "text-muted-foreground")} />
                      <span className="min-w-0 flex-1">
                        <span className="block break-all font-mono text-sm text-foreground">{bot.bot_id}</span>
                        <span className="block text-t3 text-muted-foreground">
                          {bot.inst_id ?? "—"} · {formatTimeframe(bot.timeframe_ms)} · {bot.state}
                        </span>
                      </span>
                    </button>
                  ))}
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export function CommandPalette({
  open: controlledOpen,
  onOpenChange,
}: {
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
} = {}) {
  const [internalOpen, setInternalOpen] = useState(false);
  const open = controlledOpen ?? internalOpen;
  const setOpen = (next: boolean | ((prev: boolean) => boolean)) => {
    const resolved = typeof next === "function" ? next(open) : next;
    if (onOpenChange) onOpenChange(resolved);
    else setInternalOpen(resolved);
  };
  const isMobile = useIsMobile();
  const { navigate } = useRouter();
  const applyLayoutPreset = useLayoutStore((s) => s.applyLayoutPreset);
  const overviewLayout = usePersonalOs((s) => s.overviewLayout);
  const showStatusBar = usePersonalOs((s) => s.showStatusBar);
  const setOverviewLayout = usePersonalOs((s) => s.setOverviewLayout);
  const setShowStatusBar = usePersonalOs((s) => s.setShowStatusBar);
  const selectBot = useInspectorStore((s) => s.selectBot);
  const bots = useCatStore((s) => s.bots);

  useEffect(() => {
    if (controlledOpen !== undefined) return;
    const down = (e: KeyboardEvent) => {
      if ((e.key === "k" || e.key === "K") && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setInternalOpen((prev) => !prev);
        return;
      }
      if (e.key === "Escape") {
        setInternalOpen(false);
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
        setInternalOpen(true);
      }
    };
    const openFromTrigger = () => setInternalOpen(true);
    document.addEventListener("keydown", down);
    window.addEventListener("catos-open-command-palette", openFromTrigger);
    return () => {
      document.removeEventListener("keydown", down);
      window.removeEventListener("catos-open-command-palette", openFromTrigger);
    };
  }, [controlledOpen]);

  if (!open) return null;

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

  if (isMobile) {
    return open && typeof document !== "undefined"
      ? createPortal(<MobileSearch onClose={() => setOpen(false)} onNavigate={handleNav} />, document.body)
      : null;
  }

  return (
    <CommandDialog open={open} onOpenChange={setOpen}>
      <CommandInput placeholder="搜尋頁面或指令…" />
      <CommandList className="text-xs max-h-[420px]">
        <CommandEmpty>找不到符合的頁面或指令</CommandEmpty>

        {PAGE_GROUPS.map((group) => (
          <CommandGroup key={group.title} heading={group.title}>
            {group.items.map((item) => {
              const Icon = item.icon;
              const chord = ROUTE_TO_GO_CHORD[item.to];
              return (
                <CommandItem
                  key={item.to}
                  value={`${item.label} ${item.hint ?? ""} ${item.to} ${chord ? chord.join(" ") : ""}`}
                  keywords={item.keywords}
                  onSelect={() => handleNav(item.to)}
                  className="cursor-pointer"
                >
                  <Icon className={cn("mr-2 size-4", item.to === "/live" ? "text-bad" : "text-primary")} />
                  <span>{item.label}</span>
                  {(item.hint || chord) && (
                    <span className="ml-auto flex items-center gap-2 pl-3 text-t2 text-muted-foreground">
                      {item.hint && <span className="truncate">{item.hint}</span>}
                      {chord && (
                        <span className="inline-flex items-center gap-0.5 shrink-0" aria-label={`快捷鍵 ${chord[0]} ${chord[1]}`}>
                          <kbd className="rounded border border-white/[0.1] bg-white/[0.06] px-1.5 py-0.5 font-mono text-t1 text-foreground/80">
                            {chord[0]}
                          </kbd>
                          <kbd className="rounded border border-white/[0.1] bg-white/[0.06] px-1.5 py-0.5 font-mono text-t1 text-foreground/80">
                            {chord[1]}
                          </kbd>
                        </span>
                      )}
                    </span>
                  )}
                </CommandItem>
              );
            })}
          </CommandGroup>
        ))}

        <CommandSeparator />

        <CommandGroup heading="工作台">
          <CommandItem
            onSelect={() => {
              setOverviewLayout(overviewLayout === "focus" ? "workspace" : "focus");
              navigate("/");
              setOpen(false);
            }}
            className="cursor-pointer"
          >
            {overviewLayout === "focus" ? <LayoutGrid className="mr-2 size-4 text-primary" /> : <Sparkles className="mr-2 size-4 text-primary" />}
            <span>{overviewLayout === "focus" ? "切換為多窗工作台" : "切換為聚焦桌面"}</span>
          </CommandItem>
          <CommandItem
            onSelect={() => {
              setOpen(false);
              window.dispatchEvent(new CustomEvent("catos-open-control-center"));
            }}
            className="cursor-pointer"
          >
            <SlidersHorizontal className="mr-2 size-4 text-primary" />
            <span>控制中心</span>
            <span className="ml-auto pl-3 text-t2 text-muted-foreground">主題 · 密度 · 釘選</span>
          </CommandItem>
          <CommandItem
            onSelect={() => {
              setShowStatusBar(!showStatusBar);
              setOpen(false);
            }}
            className="cursor-pointer"
          >
            <PanelBottom className="mr-2 size-4 text-primary" />
            <span>{showStatusBar ? "隱藏底部狀態列" : "顯示底部狀態列"}</span>
          </CommandItem>
          <CommandItem onSelect={() => handleApplyPreset("tsplit")} className="cursor-pointer">
            <LayoutGrid className="mr-2 size-4 text-primary" />
            <span>T-Split 5 卡</span>
          </CommandItem>
          <CommandItem onSelect={() => handleApplyPreset("quad")} className="cursor-pointer">
            <LayoutGrid className="mr-2 size-4 text-primary" />
            <span>4 卡象限</span>
          </CommandItem>
          <CommandItem onSelect={() => handleApplyPreset("full9")} className="cursor-pointer">
            <LayoutGrid className="mr-2 size-4 text-primary" />
            <span>9 卡全景</span>
          </CommandItem>
          <CommandItem onSelect={() => handleApplyPreset("empty")} className="cursor-pointer">
            <LayoutGrid className="mr-2 size-4 text-muted-foreground" />
            <span>清空主畫面卡片</span>
          </CommandItem>
        </CommandGroup>

        <CommandSeparator />

        <CommandGroup heading="策略機器人">
          {bots.length === 0 && (
            <CommandItem disabled className="text-muted-foreground">
              <Bot className="mr-2 size-4 text-muted-foreground" />
              <span>尚未取得 Bot 清單</span>
            </CommandItem>
          )}
          {bots.map((bot) => (
            <CommandItem key={bot.bot_id} onSelect={() => handleSelectBot(bot.bot_id)} className="cursor-pointer">
              <Bot className={cn("mr-2 size-4", ACTIVE_STATES.has(bot.state) ? "text-emerald-400" : "text-muted-foreground")} />
              <span>{bot.bot_id}</span>
              <span className="ml-auto pl-3 text-t2 text-muted-foreground">
                {bot.inst_id ?? "不適用"} · {formatTimeframe(bot.timeframe_ms)} · {bot.state}
              </span>
            </CommandItem>
          ))}
        </CommandGroup>

        <CommandSeparator />

        <CommandGroup heading="應急">
          <CommandItem onSelect={() => handleNav("/risk")} keywords={["kill", "緊急停止"]} className="cursor-pointer">
            <AlertOctagon className="mr-2 size-4 text-bad" />
            <span>Kill-Switch 緊急停止</span>
            <span className="ml-auto pl-3 text-t2 text-muted-foreground">前往帳戶風控系統</span>
          </CommandItem>
        </CommandGroup>
      </CommandList>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.07] bg-surface/60 px-3 py-2 text-t1 text-muted-foreground">
        <span>雙鍵直達：按 <kbd className="rounded bg-white/[0.08] px-1 py-0.5 font-mono text-foreground/85">G</kbd> 後 0.9 秒內接 <kbd className="rounded bg-white/[0.08] px-1 py-0.5 font-mono text-foreground/85">O</kbd> 總覽 · <kbd className="rounded bg-white/[0.08] px-1 py-0.5 font-mono text-foreground/85">S</kbd> 策略 · <kbd className="rounded bg-white/[0.08] px-1 py-0.5 font-mono text-foreground/85">C</kbd> 圖表 · <kbd className="rounded bg-white/[0.08] px-1 py-0.5 font-mono text-foreground/85">R</kbd> 雷達 · <kbd className="rounded bg-white/[0.08] px-1 py-0.5 font-mono text-foreground/85">B</kbd> 回測 · <kbd className="rounded bg-white/[0.08] px-1 py-0.5 font-mono text-foreground/85">K</kbd> 風控</span>
        <span className="font-mono">Ctrl+B 側欄</span>
      </div>
    </CommandDialog>
  );
}
