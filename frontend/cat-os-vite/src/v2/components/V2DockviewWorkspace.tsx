import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  DockviewReact,
  type DockviewApi,
  type DockviewReadyEvent,
  type DockviewTheme,
  type IDockviewHeaderActionsProps,
  type IDockviewPanelProps,
  type IWatermarkPanelProps,
} from "dockview-react";
import "dockview-react/dist/styles/dockview.css";
import { Layers, LayoutGrid, Maximize2, Minimize2, Plus } from "lucide-react";
import { ALL_CARDS } from "@/components/catos/card-registry";
import { StrategyPipelineCard } from "@/components/catos/strategy-pipeline-card";
import { CARD_TITLES, type CardId } from "@/state/layoutStore";
import {
  useV2LayoutLabStore,
  type LabScenePreset,
  type SeamAxisVersion,
} from "@/v2/store/v2LayoutLabStore";
import { V2EquityCard } from "./cards/V2EquityCard";
import { V2AllocationCard } from "./cards/V2AllocationCard";
import { V2StrategiesCard } from "./cards/V2StrategiesCard";
import { V2AuditCard } from "./cards/V2AuditCard";
import { V2MarketPulseCard, V2RiskGuardCard } from "./cards/V2OptionalCards";

const DOCKVIEW_CARD_IDS: CardId[] = [
  "equity",
  "allocation",
  "bots",
  "pipeline",
  "activity_deck",
  "market_watch",
  "strategy_intents",
];

function cardTitle(id: CardId): string {
  return CARD_TITLES[id]?.zh ?? ALL_CARDS.find((c) => c.id === id)?.nameZh ?? id;
}

function PanelHost({ id }: { id: CardId }) {
  return (
    <div
      data-dockview-card-id={id}
      className="flex h-full w-full min-h-0 min-w-0 flex-col overflow-hidden [&_.panel]:border-0 [&_.panel]:rounded-none [&_.panel]:bg-transparent [&_.panel]:backdrop-blur-none [&_.panel]:shadow-none"
    >
      {id === "equity" && <V2EquityCard />}
      {id === "allocation" && <V2AllocationCard />}
      {id === "bots" && <V2StrategiesCard />}
      {id === "pipeline" && <StrategyPipelineCard className="border-0 bg-transparent shadow-none" />}
      {id === "activity_deck" && <V2AuditCard />}
      {id === "market_watch" && <V2MarketPulseCard />}
      {id === "strategy_intents" && <V2RiskGuardCard />}
    </div>
  );
}

const DOCKVIEW_COMPONENTS: Record<string, React.FunctionComponent<IDockviewPanelProps>> = {
  equity: () => <PanelHost id="equity" />,
  allocation: () => <PanelHost id="allocation" />,
  bots: () => <PanelHost id="bots" />,
  pipeline: () => <PanelHost id="pipeline" />,
  activity_deck: () => <PanelHost id="activity_deck" />,
  market_watch: () => <PanelHost id="market_watch" />,
  strategy_intents: () => <PanelHost id="strategy_intents" />,
};

function DockviewGroupRightActions({ containerApi, group }: IDockviewHeaderActionsProps) {
  const [isMax, setIsMax] = useState(() => group.api.isMaximized());
  const [menuOpen, setMenuOpen] = useState(false);
  const [missingCards, setMissingCards] = useState<CardId[]>([]);
  const menuRef = useRef<HTMLDivElement>(null);

  const refreshMissing = useCallback(() => {
    const existing = new Set(containerApi.panels.map((p) => p.id));
    setMissingCards(DOCKVIEW_CARD_IDS.filter((cid) => !existing.has(cid)));
  }, [containerApi]);

  useEffect(() => {
    refreshMissing();
    const d1 = containerApi.onDidMaximizedGroupChange(() => {
      setIsMax(group.api.isMaximized());
    });
    const d2 = containerApi.onDidAddPanel(refreshMissing);
    const d3 = containerApi.onDidRemovePanel(refreshMissing);
    return () => {
      d1.dispose();
      d2.dispose();
      d3.dispose();
    };
  }, [containerApi, group, refreshMissing]);

  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [menuOpen]);

  return (
    <div className="flex h-full items-center gap-0.5 px-1.5" ref={menuRef}>
      {missingCards.length > 0 && (
        <div className="relative">
          <button
            type="button"
            data-testid={`dv-add-panel-${group.id}`}
            onClick={() => setMenuOpen((v) => !v)}
            title="加入卡片到此頁籤群組"
            aria-label="加入卡片到此頁籤群組"
            className="grid size-6 place-items-center rounded text-muted-foreground hover:text-foreground hover:bg-white/10 transition-colors cursor-pointer"
          >
            <Plus className="size-3.5" />
          </button>
          {menuOpen && (
            <div
              className="absolute top-full right-0 mt-1 z-50 min-w-[156px] rounded-md py-1 text-t1"
              style={{
                background: "var(--v2-popover)",
                border: "1px solid var(--v2-border-strong)",
                boxShadow: "0 12px 32px rgba(0,0,0,0.85)",
              }}
            >
              <div className="px-2.5 py-1 text-t1 text-muted-foreground border-b border-white/[0.06]">
                加入頁籤至此窗格
              </div>
              {missingCards.map((cid) => (
                <button
                  key={cid}
                  type="button"
                  onClick={() => {
                    containerApi.addPanel({
                      id: cid,
                      component: cid,
                      title: cardTitle(cid),
                      position: { referenceGroup: group },
                    });
                    setMenuOpen(false);
                  }}
                  className="flex w-full items-center px-2.5 py-1.5 text-left text-foreground hover:bg-white/[0.07] cursor-pointer"
                >
                  {cardTitle(cid)}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      <button
        type="button"
        data-testid={`dv-max-group-${group.id}`}
        onClick={() => {
          if (group.api.isMaximized()) group.api.exitMaximized();
          else group.api.maximize();
        }}
        title={isMax ? "還原分割視圖" : "最大化此窗格"}
        aria-label={isMax ? "還原分割視圖" : "最大化此窗格"}
        className="grid size-6 place-items-center rounded text-muted-foreground hover:text-foreground hover:bg-white/10 transition-colors cursor-pointer"
      >
        {isMax ? <Minimize2 className="size-3" /> : <Maximize2 className="size-3" />}
      </button>
    </div>
  );
}

function DockviewWatermark({ containerApi }: IWatermarkPanelProps) {
  return (
    <div className="flex h-full w-full flex-col items-center justify-center gap-3 p-6 text-center">
      <div className="text-t4 font-semibold text-foreground">Dockview 工作區已清空</div>
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => applyDockviewScene(containerApi, "4cards")}
          className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-t2 font-medium cursor-pointer"
          style={{
            background: "var(--v2-accent-soft)",
            border: "1px solid var(--v2-accent-ring)",
            color: "var(--v2-accent)",
          }}
        >
          <LayoutGrid className="size-3.5" />
          <span>載入 4 卡標準</span>
        </button>
        <button
          type="button"
          onClick={() => applyDockviewScene(containerApi, "7cards")}
          className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-t2 font-medium text-foreground cursor-pointer"
          style={{
            background: "rgba(244,236,220,0.06)",
            border: "1px solid var(--v2-border-strong)",
          }}
        >
          <Layers className="size-3.5" />
          <span>載入 7 卡多頁籤停靠</span>
        </button>
      </div>
    </div>
  );
}

function applyDockviewScene(api: DockviewApi, scene: LabScenePreset) {
  if (api.hasMaximizedGroup()) {
    api.exitMaximizedGroup();
  }
  api.clear();

  // 先建立上下兩條完整橫帶（Top Row / Bottom Row），再各自左右切分，確保四象限幾何精準對稱
  const eq = api.addPanel({
    id: "equity",
    component: "equity",
    title: cardTitle("equity"),
  });

  const bots = api.addPanel({
    id: "bots",
    component: "bots",
    title: cardTitle("bots"),
    position: { referencePanel: eq, direction: "below" },
  });

  const alloc = api.addPanel({
    id: "allocation",
    component: "allocation",
    title: cardTitle("allocation"),
    position: { referencePanel: eq, direction: "right" },
  });

  const audit = api.addPanel({
    id: "activity_deck",
    component: "activity_deck",
    title: cardTitle("activity_deck"),
    position: { referencePanel: bots, direction: "right" },
  });

  if (scene === "7cards") {
    api.addPanel({
      id: "strategy_intents",
      component: "strategy_intents",
      title: cardTitle("strategy_intents"),
      position: { referencePanel: alloc, direction: "within" },
    });
    api.addPanel({
      id: "pipeline",
      component: "pipeline",
      title: cardTitle("pipeline"),
      position: { referencePanel: bots, direction: "within" },
    });
    api.addPanel({
      id: "market_watch",
      component: "market_watch",
      title: cardTitle("market_watch"),
      position: { referencePanel: audit, direction: "within" },
    });
    // 讓核心 4 張卡停留在前景頁籤，次要 3 卡隨時一點就切
    alloc.api.setActive();
    bots.api.setActive();
    audit.api.setActive();
    eq.api.setActive();
  }

  // 依據場景調整黃金比例（或 175px 矮卡壓測）
  const applySizing = () => {
    const totalW = api.width;
    const totalH = api.height;
    if (totalW <= 0 || totalH <= 0) return;
    if (scene === "short175") {
      eq.group.api.setSize({ width: Math.round(totalW * 0.6), height: 190 });
      alloc.group.api.setSize({ width: Math.round(totalW * 0.4), height: 190 });
      bots.group.api.setSize({ width: Math.round(totalW * 0.58) });
    } else {
      const topH = Math.round(totalH * 0.47);
      eq.group.api.setSize({ width: Math.round(totalW * 0.62), height: topH });
      alloc.group.api.setSize({ width: Math.round(totalW * 0.38), height: topH });
      bots.group.api.setSize({ width: Math.round(totalW * 0.58) });
      audit.group.api.setSize({ width: Math.round(totalW * 0.42) });
    }
  };

  requestAnimationFrame(() => {
    applySizing();
    setTimeout(applySizing, 80);
  });
}

function buildDockviewTheme(seamAxis: SeamAxisVersion): DockviewTheme {
  return {
    name: `catos-swiss-noir-${seamAxis}`,
    className: "v2-dockview-theme",
    colorScheme: "dark",
    gap: seamAxis === "1A" ? 0 : seamAxis === "1B" ? 6 : 10,
    dndPanelOverlay: "group",
    dndOverlayBorder: "1.5px solid var(--v2-accent)",
    tabAnimation: "smooth",
  };
}

/**
 * 軸 3B：真實開源 dockview 停靠引擎實作（可與 3A / 3C 一鍵實機盲測手感）
 * - 完整掛載 7 張 CatOS v2 真實卡片與同一個 V2EnvDataScope 真資料
 * - 原生支援自由拖放頁籤停靠、共享 1px Sash、單格最大化、+ 加入頁籤，並與軸 1 / 軸 2 聯動
 */
export function V2DockviewWorkspace() {
  const seamAxis = useV2LayoutLabStore((s) => s.seamAxis);
  const activeScene = useV2LayoutLabStore((s) => s.activeScene);
  const sceneTick = useV2LayoutLabStore((s) => s.sceneTick);

  const apiRef = useRef<DockviewApi | null>(null);
  const lastAppliedTickRef = useRef<number>(-1);

  const theme = useMemo(() => buildDockviewTheme(seamAxis), [seamAxis]);

  const onReady = useCallback(
    (event: DockviewReadyEvent) => {
      apiRef.current = event.api;
      applyDockviewScene(event.api, activeScene);
      lastAppliedTickRef.current = sceneTick;
    },
    // 僅初始化一次；後續由 sceneTick 驅動
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );

  useEffect(() => {
    const api = apiRef.current;
    if (!api) return;
    if (lastAppliedTickRef.current === sceneTick) return;
    lastAppliedTickRef.current = sceneTick;
    applyDockviewScene(api, activeScene);
  }, [activeScene, sceneTick]);

  return (
    <div
      data-testid="v2-dockview-workspace"
      data-seam={seamAxis}
      className="v2-dockview-host flex-1 min-h-0"
    >
      <DockviewReact
        theme={theme}
        components={DOCKVIEW_COMPONENTS}
        rightHeaderActionsComponent={DockviewGroupRightActions}
        watermarkComponent={DockviewWatermark}
        onReady={onReady}
        disableFloatingGroups
      />
    </div>
  );
}
