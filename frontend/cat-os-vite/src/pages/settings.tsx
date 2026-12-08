import { createFileRoute } from "@tanstack/react-router";
import { useState } from "react";
import { toast } from "sonner";
import {
  Eye,
  Layers,
  Palette,
  PictureInPicture2,
  RefreshCw,
  RotateCcw,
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
  type V2AppearanceSubTab,
  type V2SettingsTab,
} from "@/v2/store/v2WorkspaceStore";
import { FullAppearanceTabContent } from "@/v2/components/AppearanceControls";
import {
  SystemSettingsContent,
  useSystemSettingsData,
} from "@/v2/components/SystemSettingsContent";
import {
  SETTINGS_CENTER_NAV,
  isSameAsDefaultTheme,
} from "@/v2/components/PersonalizationDrawer";
import { V2IconButton, V2Tooltip } from "@/v2/components/V2Tooltip";

export const Route = createFileRoute("/settings")({
  head: () => ({
    meta: [
      { title: "設定中心 — catOS" },
      { name: "description", content: "catOS 環境與系統總管：本機服務、風控基準、守護排程、AI Agent MCP 與外觀顯示。" },
    ],
  }),
  component: SettingsPage,
});

const APPEARANCE_SUB_TABS: ReadonlyArray<{
  id: V2AppearanceSubTab;
  labelZh: string;
  labelEn: string;
  icon: typeof Palette;
}> = [
  { id: "color", labelZh: "色彩", labelEn: "Color", icon: Palette },
  { id: "surface", labelZh: "材質", labelEn: "Surface", icon: Layers },
  { id: "type", labelZh: "字體", labelEn: "Display", icon: Type },
  { id: "profiles", labelZh: "主題", labelEn: "Presets", icon: Sparkles },
];

function SettingsPage() {
  const { config, update, resetDefault } = useV2ThemeStore();
  const setPersonalizationOpen = useV2WorkspaceStore((s) => s.setPersonalizationOpen);
  const [tab, setTab] = useState<V2SettingsTab>("connection");
  const [subTab, setSubTab] = useState<V2AppearanceSubTab>("surface");
  const [comparing, setComparing] = useState(false);

  const systemSnapshot = useSystemSettingsData(tab !== "appearance");
  const isZh = config.language !== "en";
  const isDefault = isSameAsDefaultTheme(config);

  return (
    <AppShell>
      <div className="mx-auto max-w-[1040px] space-y-4">
        <div
          className="flex flex-wrap items-center justify-between gap-3 pb-3"
          style={{ borderBottom: "1px solid var(--v2-border)" }}
        >
          <h1 className="text-base font-semibold text-foreground tracking-tight">
            {isZh ? "設定中心" : "Settings"}
          </h1>

          <div className="flex items-center gap-1.5">
            {tab === "appearance" ? (
              <>
                <V2Tooltip label={isZh ? "開啟浮動外觀預覽窗" : "Floating preview"} side="bottom">
                  <button
                    type="button"
                    onClick={() => setPersonalizationOpen(true)}
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-t2 font-medium transition-colors hover:bg-white/[0.06] cursor-pointer"
                    style={{ border: "1px solid var(--v2-border-strong)", color: "var(--v2-accent)" }}
                  >
                    <PictureInPicture2 className="size-3.5" />
                    <span>{isZh ? "浮動預覽窗" : "Float"}</span>
                  </button>
                </V2Tooltip>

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
                    className="grid size-8 place-items-center rounded-lg transition-colors cursor-pointer v2-icon-hover"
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
                  disabled={isDefault}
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
              </>
            ) : (
              <V2IconButton
                tooltip={isZh ? "重新檢測本機服務與守護狀態" : "Refresh"}
                disabled={systemSnapshot.checking}
                onClick={() => void systemSnapshot.refresh(true)}
                className="v2-icon-hover"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <RefreshCw className={`size-3.5 ${systemSnapshot.checking ? "animate-spin" : ""}`} />
              </V2IconButton>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-[216px_minmax(0,1fr)] gap-5 items-start">
          <nav
            aria-label="設定分類"
            className="flex md:flex-col gap-1 overflow-x-auto no-scrollbar pb-1 md:pb-0 md:sticky md:top-4"
          >
            {SETTINGS_CENTER_NAV.map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTab(item.id)}
                  className="flex shrink-0 items-center gap-2.5 rounded-[9px] px-3 py-2 text-left text-t2 font-medium transition-colors cursor-pointer"
                  style={{
                    background: active ? "rgba(255, 255, 255, 0.085)" : "transparent",
                    color: active ? "var(--v2-fg)" : "var(--v2-muted)",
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
            className="rounded-xl p-5 space-y-4"
            style={{
              background: "var(--v2-surface)",
              border: "1px solid var(--v2-border)",
            }}
          >
            {tab === "appearance" ? (
              <>
                <div
                  className="grid grid-cols-4 rounded-[9px] p-[2px]"
                  style={{
                    background: "rgba(255, 255, 255, 0.03)",
                    border: "1px solid rgba(255, 255, 255, 0.065)",
                  }}
                  role="tablist"
                >
                  {APPEARANCE_SUB_TABS.map((st) => {
                    const Icon = st.icon;
                    const active = subTab === st.id;
                    return (
                      <button
                        key={st.id}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => setSubTab(st.id)}
                        className="flex items-center justify-center gap-1.5 rounded-[7px] py-1.5 text-t2 font-medium transition-colors cursor-pointer"
                        style={{
                          background: active ? "rgba(255, 255, 255, 0.095)" : "transparent",
                          color: active ? "var(--v2-fg)" : "var(--v2-muted)",
                        }}
                      >
                        <Icon className="size-3.5 shrink-0" style={{ color: active ? "var(--v2-accent)" : undefined }} />
                        <span>{isZh ? st.labelZh : st.labelEn}</span>
                      </button>
                    );
                  })}
                </div>
                <FullAppearanceTabContent tab={subTab} />
              </>
            ) : (
              <SystemSettingsContent section={tab} snapshot={systemSnapshot} />
            )}
          </div>
        </div>
      </div>
    </AppShell>
  );
}
