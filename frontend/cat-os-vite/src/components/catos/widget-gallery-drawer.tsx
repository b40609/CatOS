import { useState, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import {
  X,
  Sparkles,
  FolderKanban,
  LayoutGrid,
  Check,
  Plus,
  Trash2,
  RotateCcw,
} from "lucide-react";
import { useLayoutStore, type CardId, type LayoutPresetId } from "@/state/layoutStore";
import { getAllCardIds } from "@/lib/layout-tree/tree-ops";
import { useIsMobile } from "@/hooks/use-mobile";
import { usePresence } from "@/v2/hooks/usePresence";
import { useV2LayoutLabStore } from "@/v2/store/v2LayoutLabStore";
import { V2IconButton, V2Tooltip } from "@/v2/components/V2Tooltip";
import { TabCount } from "@/v2/components/TabCount";
import { ALL_CARDS } from "./card-registry";

interface WidgetGalleryDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  /** v2 多卡排版策略：3A 分頁疊合 / 3C 展開捲動 */
  multiCardMode?: "3A" | "3C";
  onChangeMultiCardMode?: (mode: "3A" | "3C") => void;
  onApplyPreset?: (presetId: LayoutPresetId) => void;
  onApplyQuickScene?: (scene: "4cards" | "7cards") => void;
}

interface PresetOption {
  id: LayoutPresetId;
  name: string;
  cardsCount: number;
  desc: string;
  scrollDesc?: string;
}

const SYSTEM_PRESETS: PresetOption[] = [
  {
    id: "tsplit",
    name: "標準總覽",
    cardsCount: 4,
    desc: "權益＋配置 / 策略持倉＋事件日誌",
  },
  {
    id: "full9",
    name: "全景監控",
    cardsCount: 7,
    desc: "七卡四格分頁疊合，單屏零捲動",
    scrollDesc: "七卡全展開平鋪，垂直平滑捲動",
  },
  {
    id: "quad",
    name: "對稱四象限",
    cardsCount: 4,
    desc: "左右 50:50 平衡雙欄四象限",
  },
  {
    id: "focus_positions",
    name: "持倉專注",
    cardsCount: 1,
    desc: "滿版檢視 Bot 與持倉",
  },
];

/**
 * 總覽版面與卡片配置浮層（統一 V2 瑞士私行設計系統）
 * - 桌機：右上無暗幕懸浮面板，點空白或 Esc 秒收合，左側卡片 100% 原亮度即時重排
 * - 單一狀態來源：工作區預設佈局、快捷場景與卡片開關完全同步，不殘留假勾選與無效開關
 */
export function WidgetGalleryDrawer({
  isOpen,
  onClose,
  multiCardMode,
  onChangeMultiCardMode,
  onApplyPreset,
  onApplyQuickScene,
}: WidgetGalleryDrawerProps) {
  const [activeTab, setActiveTab] = useState<"profiles" | "workspace">("profiles");
  const [isSavingNew, setIsSavingNew] = useState(false);
  const [newProfileName, setNewProfileName] = useState("");
  const panelRef = useRef<HTMLDivElement>(null);
  const isMobile = useIsMobile();
  const { mounted, state } = usePresence(isOpen, 170);

  const rootNode = useLayoutStore((s) => s.rootNode);
  const toggleCardStable = useLayoutStore((s) => s.toggleCardStable);
  const applyLayoutPreset = useLayoutStore((s) => s.applyLayoutPreset);
  const profiles = useLayoutStore((s) => s.profiles);
  const currentProfileId = useLayoutStore((s) => s.currentProfileId);
  const activePresetId = useLayoutStore((s) => s.activePresetId);
  const applyProfile = useLayoutStore((s) => s.applyProfile);
  const saveNewProfile = useLayoutStore((s) => s.saveNewProfile);
  const deleteProfile = useLayoutStore((s) => s.deleteProfile);

  const customProfiles = profiles.filter((p) => !p.isSystem);
  const activeCustomProfile =
    customProfiles.find((p) => Boolean(currentProfileId) && p.id === currentProfileId) ?? null;
  const activeCardIds = getAllCardIds(rootNode);
  const effectiveMode = multiCardMode ?? "3A";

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

  const handleApplyPreset = (presetId: LayoutPresetId) => {
    useV2LayoutLabStore.getState().clearActiveScene();
    if (onApplyPreset) {
      onApplyPreset(presetId);
    } else {
      applyLayoutPreset(presetId, { multiCardMode: effectiveMode });
    }
  };

  const handleApplyProfile = (profileId: string) => {
    useV2LayoutLabStore.getState().clearActiveScene();
    applyProfile(profileId);
  };

  const handleToggleCard = (cardId: CardId) => {
    useV2LayoutLabStore.getState().clearActiveScene();
    toggleCardStable(cardId, { preferTabStack: effectiveMode === "3A" });
  };

  const handleSaveSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProfileName.trim()) return;
    const name = newProfileName.trim();
    saveNewProfile(name);
    setNewProfileName("");
    setIsSavingNew(false);
    toast.success(`已儲存工作區「${name}」`);
  };

  if (!mounted || typeof document === "undefined") return null;

  const isStandard4Active = !activeCustomProfile && activePresetId === "tsplit";
  const isFull7Active = !activeCustomProfile && activePresetId === "full9";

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
            data-testid="drawer-reset-layout"
            tooltip="重設為標準 4 卡版面"
            onClick={() => handleApplyPreset("tsplit")}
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

      {/* 雙分頁（僅保留實際接線生效的工作區與卡片開關） */}
      <div
        className="grid shrink-0 grid-cols-2 px-2 pt-1"
        style={{ borderBottom: "1px solid var(--v2-border)" }}
        role="tablist"
      >
        {(
          [
            {
              id: "profiles" as const,
              label: "工作區",
              icon: FolderKanban,
              count: customProfiles.length > 0 ? `${customProfiles.length}` : null,
            },
            {
              id: "workspace" as const,
              label: "卡片開關",
              icon: LayoutGrid,
              count: `${activeCardIds.length}/${ALL_CARDS.length}`,
            },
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
              <TabCount value={t.count} active={on} />
              {on && (
                <span
                  className="absolute left-3 right-3 bottom-0 h-[2px] rounded-full"
                  style={{ background: "var(--v2-accent)" }}
                />
              )}
            </button>
          );
        })}
      </div>

      {/* 內容捲動區 */}
      <div className="v2-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-3 space-y-3">
        {/* 多卡行為切換（桌機生效；與下方預設佈局共用單一狀態來源） */}
        {!isMobile && multiCardMode && onChangeMultiCardMode && (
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
                    aria-pressed={isStandard4Active}
                    onClick={() => onApplyQuickScene("4cards")}
                    className="rounded-md px-2 py-0.5 text-t1 font-medium transition-colors cursor-pointer"
                    style={{
                      background: isStandard4Active ? "var(--v2-accent-soft)" : "transparent",
                      border: isStandard4Active
                        ? "1px solid var(--v2-accent-ring)"
                        : "1px solid var(--v2-border)",
                      color: isStandard4Active ? "var(--v2-accent)" : "var(--v2-muted)",
                    }}
                  >
                    標準 4 卡
                  </button>
                  <button
                    type="button"
                    data-testid="drawer-scene-7cards"
                    aria-pressed={isFull7Active}
                    onClick={() => onApplyQuickScene("7cards")}
                    className="rounded-md px-2 py-0.5 text-t1 font-medium transition-colors cursor-pointer"
                    style={{
                      background: isFull7Active ? "var(--v2-accent-soft)" : "transparent",
                      border: isFull7Active
                        ? "1px solid var(--v2-accent-ring)"
                        : "1px solid var(--v2-border)",
                      color: isFull7Active ? "var(--v2-accent)" : "var(--v2-muted)",
                    }}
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
                    const isCurrent = Boolean(activeCustomProfile && activeCustomProfile.id === p.id);
                    return (
                      <div
                        key={p.id}
                        data-testid={`custom-profile-${p.id}`}
                        data-selected={isCurrent ? "true" : undefined}
                        onClick={() => handleApplyProfile(p.id)}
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
                          <div className="min-w-0">
                            <div className="text-t2 font-medium text-foreground truncate">{p.name}</div>
                            {p.desc && (
                              <div className="text-t1 text-muted-foreground truncate">{p.desc}</div>
                            )}
                          </div>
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
                              aria-label={`刪除工作區 ${p.name}`}
                              className="opacity-70 sm:opacity-0 sm:group-hover:opacity-100 grid size-6 place-items-center rounded text-muted-foreground hover:text-down transition-opacity cursor-pointer"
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
                  const isSelected = !activeCustomProfile && activePresetId === p.id;
                  const descText =
                    effectiveMode === "3C" && p.scrollDesc ? p.scrollDesc : p.desc;
                  return (
                    <button
                      key={p.id}
                      type="button"
                      data-testid={`layout-preset-${p.id}`}
                      data-selected={isSelected ? "true" : undefined}
                      aria-pressed={isSelected}
                      onClick={() => handleApplyPreset(p.id)}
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
                        <p className="text-t1 text-muted-foreground truncate mt-0.5">{descText}</p>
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
