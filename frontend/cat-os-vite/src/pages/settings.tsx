import { createFileRoute } from "@tanstack/react-router";
import { useState } from "react";
import { toast } from "sonner";
import {
  Eye,
  Layers,
  Palette,
  RotateCcw,
  Server,
  Sparkles,
  Type,
} from "lucide-react";
import { AppShell } from "@/components/catos/shell";
import {
  SWISS_NOIR_DEFAULT,
  applyV2ThemeToDom,
  useV2ThemeStore,
} from "@/v2/store/v2ThemeStore";
import {
  useV2WorkspaceStore,
  type V2AppearanceMode,
  type V2SettingsTab,
} from "@/v2/store/v2WorkspaceStore";
import {
  APPEARANCE_MODE_META,
  AppearanceModeSwitcher,
  FullAppearanceTabContent,
} from "@/v2/components/AppearanceControls";
import { SystemSettingsContent } from "@/v2/components/SystemSettingsContent";
import { V2IconButton, V2Tooltip } from "@/v2/components/V2Tooltip";

export const Route = createFileRoute("/settings")({
  head: () => ({
    meta: [
      { title: "系統設定 — catOS" },
      { name: "description", content: "catOS 統一設定中心：外觀個人化、本機服務連線與預設風控。" },
    ],
  }),
  component: SettingsPage,
});

const NAV_ITEMS: ReadonlyArray<{
  id: V2SettingsTab;
  labelZh: string;
  labelEn: string;
  icon: typeof Palette;
}> = [
  { id: "profiles", labelZh: "外觀場景", labelEn: "Presets", icon: Sparkles },
  { id: "color", labelZh: "色彩偏好", labelEn: "Color", icon: Palette },
  { id: "surface", labelZh: "材質與背景", labelEn: "Surface", icon: Layers },
  { id: "type", labelZh: "字體與動效", labelEn: "Display", icon: Type },
  { id: "system", labelZh: "系統與風控", labelEn: "System & Risk", icon: Server },
];

function SettingsPage() {
  const { config, update, resetDefault } = useV2ThemeStore();
  const setAppearanceMode = useV2WorkspaceStore((s) => s.setAppearanceMode);
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const openSettingsModal = useV2WorkspaceStore((s) => s.openSettingsModal);
  const [tab, setTab] = useState<V2SettingsTab>("profiles");
  const [comparing, setComparing] = useState(false);

  const isZh = config.language !== "en";

  const handleSelectMode = (next: V2AppearanceMode) => {
    setAppearanceMode(next);
    const meta = APPEARANCE_MODE_META[next];
    if (next === "C") {
      openSettingsModal(tab);
    } else if (next === "A" || next === "B") {
      setPersonalizationOpen(true);
    }
    toast(`已切換至模式 ${next}：${meta.name}`, { duration: 1800 });
  };

  return (
    <AppShell>
      <div className="mx-auto max-w-[1040px] space-y-4">
        {/* 頂部精簡標頭：含 4 模式切換＋對比／回復純 Icon */}
        <div
          className="flex flex-wrap items-center justify-between gap-3 pb-3"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
        >
          <h1 className="text-base font-semibold text-foreground tracking-tight">
            {isZh ? "系統與外觀設定" : "Settings"}
          </h1>

          <div className="flex items-center gap-2">
            <span className="hidden sm:inline text-t1 text-muted-foreground">
              呼叫模式
            </span>
            <AppearanceModeSwitcher onSelectMode={handleSelectMode} />

            <V2Tooltip label={isZh ? "按住對比預設外觀" : "Hold to compare"} side="bottom">
              <button
                type="button"
                aria-label="按住對比預設外觀"
                onPointerDown={() => {
                  setComparing(true);
                  applyV2ThemeToDom(SWISS_NOIR_DEFAULT);
                }}
                onPointerUp={() => {
                  setComparing(false);
                  applyV2ThemeToDom(config);
                }}
                onPointerLeave={() => {
                  if (comparing) {
                    setComparing(false);
                    applyV2ThemeToDom(config);
                  }
                }}
                className="grid size-8 place-items-center rounded-lg transition-colors cursor-pointer"
                style={{
                  border: comparing ? "1px solid var(--v2-accent)" : "1px solid var(--v2-border)",
                  background: comparing ? "var(--v2-accent-soft)" : "transparent",
                  color: comparing ? "var(--v2-accent)" : "var(--v2-muted)",
                }}
              >
                <Eye className="size-4" />
              </button>
            </V2Tooltip>

            <V2IconButton
              tooltip={isZh ? "回復原廠預設外觀" : "Reset Default"}
              onClick={() => {
                const prev = { ...config };
                resetDefault();
                toast(isZh ? "已回復原廠預設外觀" : "Restored default appearance", {
                  action: {
                    label: isZh ? "復原" : "Undo",
                    onClick: () => update(prev),
                  },
                });
              }}
              className="v2-icon-hover"
              style={{ border: "1px solid var(--v2-border)" }}
            >
              <RotateCcw className="size-3.5" />
            </V2IconButton>
          </div>
        </div>

        {/* 雙欄設定主體（模式 D 原生體驗，手機自動收成頂部橫向頁籤） */}
        <div className="grid grid-cols-1 md:grid-cols-[216px_minmax(0,1fr)] gap-5 items-start">
          <nav
            aria-label="設定分類"
            className="flex md:flex-col gap-1 overflow-x-auto no-scrollbar pb-1 md:pb-0 md:sticky md:top-4"
          >
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTab(item.id)}
                  className="flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2 text-left text-t2 font-medium transition-colors cursor-pointer"
                  style={{
                    background: active ? "var(--v2-accent-soft)" : "transparent",
                    color: active ? "var(--v2-fg)" : "var(--v2-muted)",
                    border: active ? "1px solid var(--v2-accent-ring)" : "1px solid transparent",
                  }}
                >
                  <Icon
                    className="size-4 shrink-0"
                    style={{ color: active ? "var(--v2-accent)" : undefined }}
                  />
                  <span className="whitespace-nowrap">{isZh ? item.labelZh : item.labelEn}</span>
                </button>
              );
            })}
          </nav>

          <div
            className="rounded-xl p-5"
            style={{
              background: "var(--v2-surface)",
              border: "1px solid var(--v2-border)",
            }}
          >
            {tab === "system" ? (
              <SystemSettingsContent />
            ) : (
              <FullAppearanceTabContent tab={tab} />
            )}
          </div>
        </div>
      </div>
    </AppShell>
  );
}
