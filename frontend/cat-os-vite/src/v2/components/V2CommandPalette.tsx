import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import {
  Bell,
  CalendarDays,
  CandlestickChart,
  History,
  Layers,
  LayoutDashboard,
  LayoutGrid,
  PanelLeft,
  Radar,
  Repeat2,
  Search,
  Settings,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Telescope,
  X,
  type LucideIcon,
} from "lucide-react";
import { useRouter } from "@/lib/router";
import { useV2WorkspaceStore } from "@/v2/store/v2WorkspaceStore";
import { getRouteEnvScope, supportsEnvSwitcher } from "@/v2/lib/env-scope";
import { BUILTIN_PROFILES, useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { usePresence } from "@/v2/hooks/usePresence";

interface CommandItem {
  id: string;
  group: string;
  label: string;
  hint?: string;
  keywords: string;
  shortcut?: string;
  icon: LucideIcon;
  action: () => void;
}

/**
 * V2 原生命令面板（Ctrl+K / Cmd+K / 非輸入狀態按 /）
 * - 點擊窗外空白或按 Esc 立即平滑關閉
 * - 支援上下鍵選擇、Enter 執行、跨頁面導覽、外觀場景與 A/B/C/D 模式切換
 */
export function V2CommandPalette() {
  const open = useV2WorkspaceStore((s) => s.commandPaletteOpen);
  const setOpen = useV2WorkspaceStore((s) => s.setCommandPaletteOpen);
  const setEnvMode = useV2WorkspaceStore((s) => s.setEnvMode);
  const toggleSidebarCollapsed = useV2WorkspaceStore((s) => s.toggleSidebarCollapsed);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const openSettingsModal = useV2WorkspaceStore((s) => s.openSettingsModal);
  const setNotificationsOpen = useV2WorkspaceStore((s) => s.setNotificationsOpen);
  const setEditMode = useV2WorkspaceStore((s) => s.setEditMode);
  const applyProfile = useV2ThemeStore((s) => s.applyProfile);

  const { navigate, path } = useRouter();
  const [query, setQuery] = useState("");
  const [selectedIdx, setSelectedIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const { mounted, state } = usePresence(open, 150);

  useEffect(() => {
    if (open) {
      setQuery("");
      setSelectedIdx(0);
      const t = window.setTimeout(() => inputRef.current?.focus(), 20);
      return () => window.clearTimeout(t);
    }
  }, [open]);

  const items = useMemo<CommandItem[]>(() => {
    const go = (to: string) => () => {
      setOpen(false);
      navigate(to);
    };

    const navItems: CommandItem[] = [
      { id: "nav-home", group: "頁面導覽", label: "帳戶總覽", keywords: "home overview dashboard 首頁 總覽", icon: LayoutDashboard, action: go("/") },
      { id: "nav-perf", group: "頁面導覽", label: "交易績效", keywords: "performance pnl review 績效 損益", icon: CalendarDays, action: go("/performance") },
      { id: "nav-risk", group: "頁面導覽", label: "帳戶風控系統", keywords: "risk kill switch live logs 風控 總開關", icon: ShieldCheck, action: go("/risk") },
      { id: "nav-strat", group: "頁面導覽", label: "策略中心", keywords: "strategies bots demo 策略 模擬盤", icon: Layers, action: go("/strategies") },
      { id: "nav-bt", group: "頁面導覽", label: "歷史回測", keywords: "backtest 回測", icon: History, action: go("/backtest") },
      { id: "nav-opt", group: "頁面導覽", label: "參數優化", keywords: "optimization grid 優化", icon: Settings2, action: go("/optimization") },
      { id: "nav-val", group: "頁面導覽", label: "滾動驗證", keywords: "validation walk forward 驗證", icon: Repeat2, action: go("/validation") },
      { id: "nav-chart", group: "頁面導覽", label: "專業圖表", keywords: "pro chart kline 圖表", icon: CandlestickChart, action: go("/pro-chart") },
      { id: "nav-radar", group: "頁面導覽", label: "行情雷達", keywords: "radar markets 行情 雷達", icon: Radar, action: go("/radar") },
      { id: "nav-intel", group: "頁面導覽", label: "即時市場情報（intel-v2 全市場雷達）", keywords: "intel v2 macro options hyperliquid 情報 雷達 資金費 smf", icon: Telescope, action: go("/intel-hub") },
      { id: "nav-intel-cards", group: "頁面導覽", label: "市場異動卡與勝率證明（/proof）", keywords: "intel v2 cards proof 異動卡 勝率 證明 事後檢討", icon: Radar, action: go("/intel-v2/proof") },
      { id: "nav-intel-options", group: "頁面導覽", label: "期權實驗室（GEX · Greeks 曲面 · 損益試算）", keywords: "options lab gex dvol sabr greeks payoff 期權 曲面", icon: Telescope, action: go("/intel-v2/options") },
      { id: "nav-intel-onchain", group: "頁面導覽", label: "鏈上籌碼與微結構（ETF · 巨鯨 · 六所深度）", keywords: "etf whales hyperliquid depth cvd liq 鏈上 籌碼 深度", icon: Telescope, action: go("/intel-v2/onchain") },
      { id: "nav-settings", group: "頁面導覽", label: "設定中心（獨立頁）", keywords: "settings 設定 系統", icon: Settings, action: go("/settings") },
    ];

    const actionItems: CommandItem[] = [
      {
        id: "act-settings",
        group: "系統操作",
        label: "開啟設定中心（連線 · 風控 · 守護 · MCP · 外觀）",
        shortcut: "Ctrl+,",
        keywords: "settings system connection risk ops mcp 設定 系統 連線 風控 守護",
        icon: Settings,
        action: () => {
          setOpen(false);
          openSettingsModal("connection");
        },
      },
      {
        id: "act-settings-ops",
        group: "系統操作",
        label: "檢視排程與看門狗守護（SoakGuard · 推播）",
        keywords: "ops soak guard guardian watchdog omnikeep 排程 守護 看門狗 推播",
        icon: ShieldCheck,
        action: () => {
          setOpen(false);
          openSettingsModal("ops");
        },
      },
      {
        id: "act-settings-mcp",
        group: "系統操作",
        label: "複製 AI Agent MCP 設定與檢視資料夾策略",
        keywords: "mcp agent claude codex strategies 代理 策略目錄",
        icon: Layers,
        action: () => {
          setOpen(false);
          openSettingsModal("mcp");
        },
      },
      {
        id: "act-appearance",
        group: "系統操作",
        label: "開啟外觀與顯示設定",
        keywords: "appearance theme floating 外觀 個人化 顏色 玻璃 側欄",
        icon: SlidersHorizontal,
        action: () => {
          setOpen(false);
          openSettingsModal("appearance");
        },
      },
      {
        id: "act-appearance-float",
        group: "系統操作",
        label: "開啟外觀浮動預覽窗（即時對照底層畫面）",
        keywords: "appearance floating preview 浮動窗 預覽 外觀",
        icon: Sparkles,
        action: () => {
          setOpen(false);
          setPersonalizationOpen(true);
        },
      },
      {
        id: "act-sidebar",
        group: "系統操作",
        label: "收合 / 展開側邊欄",
        shortcut: "Ctrl+B",
        keywords: "sidebar collapse toggle 側邊欄 收合",
        icon: PanelLeft,
        action: () => {
          setOpen(false);
          toggleSidebarCollapsed();
        },
      },
      {
        id: "act-notif",
        group: "系統操作",
        label: "開啟通知與系統告警",
        keywords: "notifications alerts intel cards 通知 告警 異動卡",
        icon: Bell,
        action: () => {
          setOpen(false);
          setNotificationsOpen(true);
        },
      },
      ...(path === "/"
        ? [
            {
              id: "act-layout",
              group: "系統操作",
              label: "版面與卡片配置",
              shortcut: "Alt+M",
              keywords: "layout widgets cards 版面 卡片",
              icon: LayoutGrid,
              action: () => {
                setOpen(false);
                setEditMode(true);
              },
            },
          ]
        : []),
      {
        id: "env-local",
        group: "切換交易環境",
        label: "切換至「虛擬」模擬環境",
        keywords: "env local sim 虛擬 本機",
        icon: Layers,
        action: () => {
          setOpen(false);
          setEnvMode("local");
          if (!supportsEnvSwitcher(getRouteEnvScope(path))) {
            toast.info("已切換交易環境為「虛擬」，將於總覽／策略／風控頁生效");
          }
        },
      },
      {
        id: "env-demo",
        group: "切換交易環境",
        label: "切換至「OKX 模擬」環境",
        keywords: "env demo okx 模擬盤",
        icon: Layers,
        action: () => {
          setOpen(false);
          setEnvMode("demo");
          if (!supportsEnvSwitcher(getRouteEnvScope(path))) {
            toast.info("已切換交易環境為「OKX 模擬」，將於總覽／策略／風控頁生效");
          }
        },
      },
    ];

    const presetItems: CommandItem[] = BUILTIN_PROFILES.map((p) => ({
      id: `preset-${p.id}`,
      group: "快速切換外觀場景",
      label: `套用場景：${p.name}`,
      hint: p.tag,
      keywords: `theme preset ${p.name} ${p.tag} 外觀 場景 玻璃 純黑`,
      icon: Sparkles,
      action: () => {
        setOpen(false);
        applyProfile(p.id);
        toast.success(`已套用「${p.name}」`);
      },
    }));

    return [...actionItems, ...navItems, ...presetItems];
  }, [
    applyProfile,
    navigate,
    openSettingsModal,
    path,
    setEditMode,
    setEnvMode,
    setNotificationsOpen,
    setOpen,
    setPersonalizationOpen,
    toggleSidebarCollapsed,
  ]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (it) =>
        it.label.toLowerCase().includes(q) ||
        it.group.toLowerCase().includes(q) ||
        it.keywords.toLowerCase().includes(q) ||
        (it.hint?.toLowerCase().includes(q) ?? false)
    );
  }, [items, query]);

  useEffect(() => {
    setSelectedIdx(0);
  }, [query]);

  const grouped = useMemo(() => {
    const map = new Map<string, CommandItem[]>();
    for (const item of filtered) {
      const list = map.get(item.group);
      if (list) list.push(item);
      else map.set(item.group, [item]);
    }
    return Array.from(map.entries());
  }, [filtered]);

  if (!mounted || typeof document === "undefined") return null;

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIdx((i) => (filtered.length ? (i + 1) % filtered.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIdx((i) => (filtered.length ? (i - 1 + filtered.length) % filtered.length : 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const target = filtered[selectedIdx];
      if (target) target.action();
    } else if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
    }
  };

  let flatCursor = -1;

  return createPortal(
    <div
      className="fixed inset-0 z-[110] flex items-start justify-center pt-[12dvh] px-4"
      role="dialog"
      aria-modal="true"
      aria-label="快速指令面板"
      data-testid="v2-command-palette"
    >
      <div
        data-state={state}
        onClick={() => setOpen(false)}
        className="v2-backdrop fixed inset-0 bg-black/58 backdrop-blur-[3px] cursor-pointer"
      />

      <div
        data-state={state}
        onKeyDown={handleKeyDown}
        className="v2-modal-surface relative z-10 flex w-full max-w-[560px] max-h-[68dvh] flex-col overflow-hidden rounded-2xl"
        style={{
          background: "color-mix(in srgb, var(--v2-popover) 97%, transparent)",
          backdropFilter: "blur(26px)",
          WebkitBackdropFilter: "blur(26px)",
          border: "1px solid var(--v2-border-strong)",
          boxShadow: "0 28px 80px rgba(0, 0, 0, 0.85)",
        }}
      >
        <div
          className="flex shrink-0 items-center gap-2.5 px-4 py-3"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
        >
          <Search className="size-4 shrink-0 text-muted-foreground" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜尋頁面、系統操作、外觀場景或視窗模式…"
            className="flex-1 min-w-0 bg-transparent text-base sm:text-t3 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery("")}
              aria-label="清除搜尋"
              className="grid size-6 place-items-center rounded text-muted-foreground hover:text-foreground cursor-pointer"
            >
              <X className="size-3.5" />
            </button>
          )}
          <kbd
            className="v2-num hidden sm:inline rounded px-1.5 py-0.5 text-t1 text-muted-foreground"
            style={{ background: "rgba(255,255,255,0.06)", border: "1px solid rgba(255,255,255,0.1)" }}
          >
            Esc
          </kbd>
        </div>

        <div className="v2-scroll flex-1 min-h-0 overflow-y-auto p-2 space-y-2">
          {filtered.length === 0 ? (
            <div className="py-10 text-center text-t2 text-muted-foreground">
              找不到符合「{query}」的項目
            </div>
          ) : (
            grouped.map(([group, list]) => (
              <div key={group} className="space-y-0.5">
                <div className="px-2.5 py-1 text-t1 font-medium text-muted-foreground/80">
                  {group}
                </div>
                {list.map((item) => {
                  flatCursor += 1;
                  const idx = flatCursor;
                  const active = idx === selectedIdx;
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onMouseEnter={() => setSelectedIdx(idx)}
                      onClick={item.action}
                      className="flex w-full items-center justify-between gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer"
                      style={{
                        background: active ? "var(--v2-accent-soft)" : "transparent",
                        color: active ? "var(--v2-fg)" : "var(--v2-muted)",
                      }}
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        <Icon
                          className="size-4 shrink-0"
                          style={{ color: active ? "var(--v2-accent)" : undefined }}
                        />
                        <div className="min-w-0">
                          <div className="text-t2 font-medium text-foreground truncate">{item.label}</div>
                          {item.hint && (
                            <div className="text-t1 text-muted-foreground truncate">{item.hint}</div>
                          )}
                        </div>
                      </div>
                      {item.shortcut && (
                        <kbd
                          className="v2-num shrink-0 rounded px-1.5 py-0.5 text-t1 text-muted-foreground"
                          style={{
                            background: "rgba(255,255,255,0.06)",
                            border: "1px solid rgba(255,255,255,0.1)",
                          }}
                        >
                          {item.shortcut}
                        </kbd>
                      )}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>
      </div>
    </div>,
    document.body
  );
}
