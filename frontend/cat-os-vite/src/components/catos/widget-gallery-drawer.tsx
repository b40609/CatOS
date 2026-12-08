import { useState, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import {
  X,
  Sparkles,
  Timer,
  Clock,
  TrendingUp,
  FolderKanban,
  LayoutGrid,
  Check,
  Plus,
  Trash2,
  RotateCcw,
} from "lucide-react";
import { useLayoutStore, type CardId, type LayoutPresetId } from "@/state/layoutStore";
import {
  useHeaderWidgetStore,
  POPULAR_SWAP_SYMBOLS,
  type BarTimeframe,
} from "@/state/microWidgetStore";
import { getAllCardIds } from "@/lib/layout-tree/tree-ops";
import { useIsMobile } from "@/hooks/use-mobile";
import { usePresence } from "@/v2/hooks/usePresence";
import { V2IconButton, V2Tooltip } from "@/v2/components/V2Tooltip";
import { ALL_CARDS } from "./card-registry";

interface WidgetGalleryDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  /** v2 多卡排版策略：3A 分頁疊合 / 3C 展開捲動 */
  multiCardMode?: "3A" | "3C";
  onChangeMultiCardMode?: (mode: "3A" | "3C") => void;
  onApplyQuickScene?: (scene: "4cards" | "7cards") => void;
}

const SYSTEM_PRESETS: {
  id: LayoutPresetId;
  name: string;
  cardsCount: number;
  desc: string;
}[] = [
  { id: "tsplit", name: "標準總覽", cardsCount: 5, desc: "權益＋配置 / 策略持倉＋事件日誌" },
  { id: "full9", name: "全景監控", cardsCount: 5, desc: "五卡同步展開" },
  { id: "quad", name: "對稱四象限", cardsCount: 4, desc: "左右平衡雙欄" },
  { id: "focus_positions", name: "持倉專注", cardsCount: 1, desc: "滿版檢視 Bot 與持倉" },
];

/**
 * 總覽版面與卡片配置浮層（統一 V2 瑞士私行設計系統）
 * - 桌機：右上無暗幕懸浮面板，點空白或 Esc 秒收合，左側卡片 100% 原亮度即時重排
 * - 移除舊版亮綠開關、emoji 與 3A/3C 內部開發代號
 */
export function WidgetGalleryDrawer({
  isOpen,
  onClose,
  multiCardMode,
  onChangeMultiCardMode,
  onApplyQuickScene,
}: WidgetGalleryDrawerProps) {
  const [activeTab, setActiveTab] = useState<"profiles" | "workspace" | "header">("profiles");
  const [customSymbolInput, setCustomSymbolInput] = useState("");
  const [isSavingNew, setIsSavingNew] = useState(false);
  const [newProfileName, setNewProfileName] = useState("");
  const panelRef = useRef<HTMLDivElement>(null);
  const isMobile = useIsMobile();
  const { mounted, state } = usePresence(isOpen, 170);

  const {
    rootNode,
    toggleCardStable,
    applyLayoutPreset,
    profiles,
    currentProfileId,
    applyProfile,
    saveNewProfile,
    deleteProfile,
  } = useLayoutStore();

  const activeProfile = profiles.find((p) => p.id === currentProfileId) || profiles[0];
  const customProfiles = profiles.filter((p) => !p.isSystem);
  const activeCardIds = getAllCardIds(rootNode);

  const {
    klineClockMounted,
    setKlineClockMounted,
    klineTimeframe,
    setKlineTimeframe,
    fundingClockMounted,
    setFundingClockMounted,
    marketTapeMounted,
    setMarketTapeMounted,
    marketTapeMode,
    setMarketTapeMode,
    addCustomSymbol,
    removeCustomSymbol,
    getActiveSymbols,
  } = useHeaderWidgetStore();

  const mountedHeaderCount =
    (klineClockMounted ? 1 : 0) + (fundingClockMounted ? 1 : 0) + (marketTapeMounted ? 1 : 0);

  // 桌機無暗幕點外部空白秒關（排除頂欄觸發鈕與 Toast）
  useEffect(() => {
    if (!isOpen || isMobile) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (target instanceof Element) {
        if (target.closest("[data-layout-trigger]")) return;
        if (target.closest("[data-sonner-toaster]")) return;
      }
      if (panelRef.current && !panelRef.current.contains(target)) {
        onClose();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [isOpen, isMobile, onClose]);

  const handleToggleCard = (cardId: CardId) => {
    toggleCardStable(cardId);
  };

  const handleAddCustomSymbol = () => {
    if (!customSymbolInput.trim()) return;
    addCustomSymbol(customSymbolInput);
    setCustomSymbolInput("");
  };

  const handleSaveSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProfileName.trim()) return;
    const name = newProfileName.trim();
    saveNewProfile(name);
    setNewProfileName("");
    setIsSavingNew(false);
    toast.success(`已儲存版面「${name}」`);
  };

  if (!mounted || typeof document === "undefined") return null;

  const panel = (
    <div
      ref={panelRef}
      role="dialog"
      aria-label="版面與卡片配置"
      data-state={state}
      data-testid="v2-layout-panel"
      className={
        isMobile
          ? "v2-sheet-surface relative z-10 flex w-full max-h-[82dvh] flex-col overflow-hidden rounded-t-2xl select-none"
          : "v2-popover-surface fixed right-4 top-[58px] z-[92] flex w-[392px] max-w-[calc(100vw-24px)] h-[min(78dvh,640px)] flex-col overflow-hidden rounded-xl select-none"
      }
      style={{
        background: "color-mix(in srgb, var(--v2-popover) 96%, transparent)",
        backdropFilter: "blur(24px)",
        WebkitBackdropFilter: "blur(24px)",
        border: isMobile ? undefined : "1px solid var(--v2-border-strong)",
        borderTop: isMobile ? "1px solid var(--v2-border-strong)" : undefined,
        boxShadow: "0 20px 56px rgba(0, 0, 0, 0.80)",
        paddingBottom: isMobile ? "var(--safe-bottom)" : undefined,
      }}
    >
      {isMobile && <div className="mx-auto mt-2 mb-0.5 h-1 w-9 rounded-full bg-white/20" aria-hidden="true" />}

      {/* 頂部精簡標頭 */}
      <div
        className="flex shrink-0 items-center justify-between gap-2 px-4 py-2.5"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <LayoutGrid className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
          <span className="text-t3 font-semibold text-foreground truncate">版面與卡片</span>
          <span
            className="v2-num rounded px-1.5 py-0.5 text-t1 text-muted-foreground shrink-0"
            style={{ background: "rgba(255,255,255,0.06)" }}
          >
            {activeCardIds.length}/{ALL_CARDS.length}
          </span>
        </div>

        <div className="flex items-center gap-0.5 shrink-0">
          <V2IconButton
            size="sm"
            tooltip="重設為標準 4 卡版面"
            onClick={() => {
              if (onApplyQuickScene) onApplyQuickScene("4cards");
              else applyLayoutPreset("tsplit");
              toast.success("已重設為標準版面");
            }}
            className="v2-icon-hover"
          >
            <RotateCcw className="size-3.5" />
          </V2IconButton>
          <V2IconButton
            size="sm"
            tooltip="關閉"
            shortcut="Esc"
            onClick={onClose}
            className="v2-icon-hover"
          >
            <X className="size-4" />
          </V2IconButton>
        </div>
      </div>

      {/* 3 分頁 */}
      <div
        className="grid shrink-0 grid-cols-3 px-2 pt-1"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
        role="tablist"
      >
        {(
          [
            { id: "profiles", label: "工作區", icon: FolderKanban, count: `${profiles.length}` },
            { id: "workspace", label: "卡片開關", icon: LayoutGrid, count: `${activeCardIds.length}` },
            { id: "header", label: "狀態微件", icon: Timer, count: `${mountedHeaderCount}/3` },
          ] as const
        ).map((t) => {
          const Icon = t.icon;
          const on = activeTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={on}
              onClick={() => setActiveTab(t.id)}
              className="relative flex items-center justify-center gap-1.5 py-2 text-t1 font-medium transition-colors cursor-pointer"
              style={{ color: on ? "var(--v2-fg)" : "var(--v2-muted)" }}
            >
              <Icon className="size-3.5 shrink-0" style={{ color: on ? "var(--v2-accent)" : undefined }} />
              <span>{t.label}</span>
              <span className="v2-num text-t1 text-muted-foreground">{t.count}</span>
              {on && (
                <span
                  className="absolute left-2 right-2 bottom-0 h-[2px] rounded-full"
                  style={{ background: "var(--v2-accent)" }}
                />
              )}
            </button>
          );
        })}
      </div>

      {/* 內容捲動區 */}
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-3 space-y-3">
        {/* 多卡行為切換（拿掉 3A / 3C 內部工程代號，改白話） */}
        {multiCardMode && onChangeMultiCardMode && activeTab !== "header" && (
          <div
            data-testid="drawer-multicard-section"
            className="rounded-lg p-3 space-y-2.5"
            style={{ background: "var(--v2-surface)", border: "1px solid var(--v2-border)" }}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-t2 font-semibold text-foreground">多卡排版方式</span>
              {onApplyQuickScene && (
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    data-testid="drawer-scene-4cards"
                    onClick={() => onApplyQuickScene("4cards")}
                    className="rounded-md px-2 py-0.5 text-t1 text-muted-foreground hover:text-foreground hover:bg-white/[0.06] transition-colors cursor-pointer"
                    style={{ border: "1px solid var(--v2-border)" }}
                  >
                    標準 4 卡
                  </button>
                  <button
                    type="button"
                    data-testid="drawer-scene-7cards"
                    onClick={() => onApplyQuickScene("7cards")}
                    className="rounded-md px-2 py-0.5 text-t1 text-muted-foreground hover:text-foreground hover:bg-white/[0.06] transition-colors cursor-pointer"
                    style={{ border: "1px solid var(--v2-border)" }}
                  >
                    全開 7 卡
                  </button>
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 gap-1.5">
              {(
                [
                  { id: "3A" as const, title: "分頁疊合", desc: "單屏零捲動，多卡疊頁籤" },
                  { id: "3C" as const, title: "展開捲動", desc: "全部平鋪展開，垂直捲動" },
                ] as const
              ).map((opt) => {
                const active = multiCardMode === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    data-testid={`drawer-multi-${opt.id}`}
                    aria-pressed={active}
                    onClick={() => onChangeMultiCardMode(opt.id)}
                    className="rounded-lg p-2 text-left transition-colors cursor-pointer"
                    style={{
                      background: active ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.02)",
                      border: active ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                    }}
                  >
                    <div
                      className="text-t2 font-semibold"
                      style={{ color: active ? "var(--v2-accent)" : "var(--v2-fg)" }}
                    >
                      {opt.title}
                    </div>
                    <div className="text-t1 text-muted-foreground mt-0.5 leading-snug">{opt.desc}</div>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* TAB 1: 工作區設定 */}
        {activeTab === "profiles" && (
          <div className="space-y-3">
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="text-t2 font-semibold text-foreground">自訂工作區</span>
                {!isSavingNew && (
                  <button
                    type="button"
                    onClick={() => setIsSavingNew(true)}
                    className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-t1 font-medium cursor-pointer transition-colors hover:bg-white/[0.06]"
                    style={{ color: "var(--v2-accent)", border: "1px solid var(--v2-accent-ring)" }}
                  >
                    <Plus className="size-3" />
                    <span>另存目前版面</span>
                  </button>
                )}
              </div>

              {isSavingNew && (
                <form
                  onSubmit={handleSaveSubmit}
                  className="rounded-lg p-2.5 space-y-2"
                  style={{ background: "var(--v2-surface)", border: "1px solid var(--v2-accent-ring)" }}
                >
                  <input
                    type="text"
                    autoFocus
                    value={newProfileName}
                    onChange={(e) => setNewProfileName(e.target.value)}
                    placeholder="輸入工作區名稱…"
                    className="w-full rounded-md px-2.5 py-1.5 text-base sm:text-t2 text-foreground focus:outline-none"
                    style={{ background: "var(--v2-bg)", border: "1px solid var(--v2-border-strong)" }}
                  />
                  <div className="flex items-center justify-end gap-1.5">
                    <button
                      type="button"
                      onClick={() => setIsSavingNew(false)}
                      className="rounded-md px-2.5 py-1 text-t1 text-muted-foreground hover:text-foreground cursor-pointer"
                    >
                      取消
                    </button>
                    <button
                      type="submit"
                      disabled={!newProfileName.trim()}
                      className="rounded-md px-3 py-1 text-t1 font-semibold cursor-pointer disabled:opacity-45"
                      style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
                    >
                      儲存
                    </button>
                  </div>
                </form>
              )}

              {customProfiles.length > 0 && (
                <div className="space-y-1">
                  {customProfiles.map((p) => {
                    const isCurrent = p.id === currentProfileId;
                    return (
                      <div
                        key={p.id}
                        onClick={() => applyProfile(p.id)}
                        className="group flex items-center justify-between gap-2 rounded-lg px-3 py-2 cursor-pointer transition-colors"
                        style={{
                          background: isCurrent ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                          border: isCurrent ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                        }}
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <Sparkles
                            className="size-3.5 shrink-0"
                            style={{ color: isCurrent ? "var(--v2-accent)" : "var(--v2-muted)" }}
                          />
                          <span className="text-t2 font-medium text-foreground truncate">{p.name}</span>
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          {isCurrent && <Check className="size-3.5" style={{ color: "var(--v2-accent)" }} />}
                          <V2Tooltip label="刪除此工作區" side="left">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                deleteProfile(p.id);
                                toast(`已刪除工作區「${p.name}」`);
                              }}
                              aria-label="刪除此工作區"
                              className="opacity-0 group-hover:opacity-100 grid size-6 place-items-center rounded text-muted-foreground hover:text-down transition-opacity cursor-pointer"
                            >
                              <Trash2 className="size-3" />
                            </button>
                          </V2Tooltip>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="space-y-1.5 pt-2" style={{ borderTop: "1px solid var(--v2-border)" }}>
              <span className="text-t2 font-semibold text-foreground block">預設佈局</span>
              <div className="space-y-1.5">
                {SYSTEM_PRESETS.map((p) => {
                  const isSelected =
                    (activeProfile?.id === "layout_tsplit_v1_core" && p.id === "tsplit") ||
                    activeProfile?.name?.includes(p.name);
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => applyLayoutPreset(p.id)}
                      className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left transition-colors hover:bg-white/[0.04] cursor-pointer"
                      style={{
                        background: isSelected ? "var(--v2-accent-soft)" : "var(--v2-surface)",
                        border: isSelected ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                      }}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="text-t2 font-semibold text-foreground">{p.name}</span>
                          <span className="v2-num text-t1 text-muted-foreground">{p.cardsCount} 卡</span>
                        </div>
                        <p className="text-t1 text-muted-foreground truncate mt-0.5">{p.desc}</p>
                      </div>
                      {isSelected && <Check className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: 卡片開關（統一 V2 香檳金開關） */}
        {activeTab === "workspace" && (
          <div className="space-y-1.5">
            {ALL_CARDS.map((card) => {
              const isMounted = activeCardIds.includes(card.id);
              const Icon = card.icon;
              return (
                <div
                  key={card.id}
                  className="flex items-center justify-between gap-3 rounded-lg px-3 py-2.5 transition-colors"
                  style={{
                    background: "var(--v2-surface)",
                    border: isMounted ? "1px solid var(--v2-border-strong)" : "1px solid var(--v2-border)",
                    opacity: isMounted ? 1 : 0.72,
                  }}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span
                      className="grid size-7 shrink-0 place-items-center rounded-md"
                      style={{
                        background: isMounted ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.04)",
                        color: isMounted ? "var(--v2-accent)" : "var(--v2-muted)",
                      }}
                    >
                      <Icon className="size-3.5" />
                    </span>
                    <div className="min-w-0">
                      <div className="text-t2 font-semibold text-foreground truncate">{card.nameZh}</div>
                      <p className="text-t1 text-muted-foreground truncate">{card.desc}</p>
                    </div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={isMounted}
                    aria-label={card.nameZh}
                    onClick={() => handleToggleCard(card.id)}
                    className="v2-switch"
                  >
                    <span className="v2-switch-knob" />
                  </button>
                </div>
              );
            })}
          </div>
        )}

        {/* TAB 3: 狀態微件（統一 V2 視覺與開關） */}
        {activeTab === "header" && (
          <div className="space-y-2">
            {/* K 線收盤倒數 */}
            <div
              className="rounded-lg p-3 space-y-2.5"
              style={{ background: "var(--v2-surface)", border: "1px solid var(--v2-border)" }}
            >
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <Timer className="size-4 shrink-0" style={{ color: klineClockMounted ? "var(--v2-accent)" : "var(--v2-muted)" }} />
                  <div className="min-w-0">
                    <div className="text-t2 font-semibold text-foreground">K 線收盤倒數</div>
                    <div className="text-t1 text-muted-foreground">已收盤週期進度</div>
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={klineClockMounted}
                  aria-label="K 線收盤倒數"
                  onClick={() => setKlineClockMounted(!klineClockMounted)}
                  className="v2-switch"
                >
                  <span className="v2-switch-knob" />
                </button>
              </div>
              {klineClockMounted && (
                <div className="flex items-center justify-between pt-2" style={{ borderTop: "1px solid var(--v2-border)" }}>
                  <span className="text-t1 text-muted-foreground">基準週期</span>
                  <div className="flex gap-1">
                    {(["15m", "1H", "4H"] as BarTimeframe[]).map((tf) => (
                      <button
                        key={tf}
                        type="button"
                        onClick={() => setKlineTimeframe(tf)}
                        className="v2-num rounded-md px-2 py-0.5 text-t1 cursor-pointer transition-colors"
                        style={{
                          background: klineTimeframe === tf ? "var(--v2-accent-soft)" : "transparent",
                          border: klineTimeframe === tf ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                          color: klineTimeframe === tf ? "var(--v2-accent)" : "var(--v2-muted)",
                        }}
                      >
                        {tf}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* 資金費結算倒數 */}
            <div
              className="flex items-center justify-between gap-3 rounded-lg p-3"
              style={{ background: "var(--v2-surface)", border: "1px solid var(--v2-border)" }}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <Clock className="size-4 shrink-0" style={{ color: fundingClockMounted ? "var(--v2-accent)" : "var(--v2-muted)" }} />
                <div className="min-w-0">
                  <div className="text-t2 font-semibold text-foreground">資金費結算倒數</div>
                  <div className="text-t1 text-muted-foreground">00 / 08 / 16 UTC</div>
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={fundingClockMounted}
                aria-label="資金費結算倒數"
                onClick={() => setFundingClockMounted(!fundingClockMounted)}
                className="v2-switch"
              >
                <span className="v2-switch-knob" />
              </button>
            </div>

            {/* 自選行情報價列 */}
            <div
              className="rounded-lg p-3 space-y-2.5"
              style={{ background: "var(--v2-surface)", border: "1px solid var(--v2-border)" }}
            >
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <TrendingUp className="size-4 shrink-0" style={{ color: marketTapeMounted ? "var(--v2-accent)" : "var(--v2-muted)" }} />
                  <div className="min-w-0">
                    <div className="text-t2 font-semibold text-foreground">行情報價列</div>
                    <div className="text-t1 text-muted-foreground">自選永續即時報價</div>
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={marketTapeMounted}
                  aria-label="行情報價列"
                  onClick={() => setMarketTapeMounted(!marketTapeMounted)}
                  className="v2-switch"
                >
                  <span className="v2-switch-knob" />
                </button>
              </div>

              {marketTapeMounted && (
                <div className="space-y-2 pt-2" style={{ borderTop: "1px solid var(--v2-border)" }}>
                  <div className="grid grid-cols-2 gap-1.5">
                    {(
                      [
                        { id: "auto", label: "自動跟隨持倉" },
                        { id: "custom", label: "自訂標的池" },
                      ] as const
                    ).map((m) => (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => setMarketTapeMode(m.id)}
                        className="rounded-md py-1 text-t1 font-medium cursor-pointer transition-colors"
                        style={{
                          background: marketTapeMode === m.id ? "var(--v2-accent-soft)" : "transparent",
                          border: marketTapeMode === m.id ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                          color: marketTapeMode === m.id ? "var(--v2-accent)" : "var(--v2-muted)",
                        }}
                      >
                        {m.label}
                      </button>
                    ))}
                  </div>

                  {marketTapeMode === "custom" && (
                    <>
                      <div className="flex flex-wrap gap-1">
                        {getActiveSymbols().map((sym) => (
                          <span
                            key={sym}
                            className="v2-num inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-t1"
                            style={{ background: "rgba(255,255,255,0.06)", border: "1px solid var(--v2-border)" }}
                          >
                            {sym.replace("-USDT-SWAP", "")}
                            <button
                              type="button"
                              onClick={() => removeCustomSymbol(sym)}
                              aria-label={`移除 ${sym}`}
                              className="text-muted-foreground hover:text-down cursor-pointer"
                            >
                              <X className="size-2.5" />
                            </button>
                          </span>
                        ))}
                      </div>
                      <div className="flex gap-1.5">
                        <input
                          type="text"
                          value={customSymbolInput}
                          onChange={(e) => setCustomSymbolInput(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") handleAddCustomSymbol();
                          }}
                          placeholder="輸入幣種（例：SOL）"
                          className="v2-num flex-1 min-w-0 rounded-md px-2.5 py-1 text-base sm:text-t1 text-foreground focus:outline-none"
                          style={{ background: "var(--v2-bg)", border: "1px solid var(--v2-border-strong)" }}
                        />
                        <button
                          type="button"
                          onClick={handleAddCustomSymbol}
                          className="rounded-md px-2.5 py-1 text-t1 font-semibold cursor-pointer"
                          style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
                        >
                          加入
                        </button>
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {POPULAR_SWAP_SYMBOLS.slice(0, 6).map((s) => (
                          <button
                            key={s.code}
                            type="button"
                            onClick={() => addCustomSymbol(s.code)}
                            className="v2-num rounded px-1.5 py-0.5 text-t1 text-muted-foreground hover:text-foreground cursor-pointer"
                            style={{ border: "1px solid var(--v2-border)" }}
                          >
                            +{s.code}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );

  if (isMobile) {
    return createPortal(
      <div className="fixed inset-0 z-[94] flex flex-col justify-end">
        <div
          data-state={state}
          onClick={onClose}
          className="v2-backdrop fixed inset-0 bg-black/60 backdrop-blur-[2px]"
        />
        {panel}
      </div>,
      document.body
    );
  }

  return createPortal(panel, document.body);
}
