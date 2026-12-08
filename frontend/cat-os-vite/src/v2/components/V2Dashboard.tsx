import React, { useRef, useState } from "react";
import {
  ArrowRight,
  EyeOff,
  GripVertical,
  Lock,
  Plus,
  RotateCcw,
  Save,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { PortfolioDashboardProvider } from "@/state/dashboardData";
import { useIsMobile } from "@/hooks/use-mobile";
import { useRouter } from "@/lib/router";
import {
  V2_CARD_REGISTRY,
  useV2WorkspaceStore,
  type V2CardId,
  type V2CardLayoutItem,
} from "@/v2/store/v2WorkspaceStore";
import { useV2ThemeStore } from "@/v2/store/v2ThemeStore";
import { V2EquityCard } from "./cards/V2EquityCard";
import { V2AllocationCard } from "./cards/V2AllocationCard";
import { V2StrategiesCard } from "./cards/V2StrategiesCard";
import { V2AuditCard } from "./cards/V2AuditCard";
import { V2MarketPulseCard, V2RiskGuardCard } from "./cards/V2OptionalCards";

function renderCardContent(id: V2CardId) {
  switch (id) {
    case "equity":
      return <V2EquityCard />;
    case "allocation":
      return <V2AllocationCard />;
    case "strategies":
      return <V2StrategiesCard />;
    case "audit":
      return <V2AuditCard />;
    case "market_pulse":
      return <V2MarketPulseCard />;
    case "risk_guard":
      return <V2RiskGuardCard />;
  }
}

function LiveLockedPanel() {
  const setEnvMode = useV2WorkspaceStore((s) => s.setEnvMode);
  const { navigate } = useRouter();
  return (
    <div className="mx-auto max-w-2xl py-8">
      <div className="v2-card p-6 sm:p-8 space-y-5">
        <div className="flex items-start gap-3.5">
          <span
            className="grid size-10 shrink-0 place-items-center rounded-md"
            style={{ background: "var(--v2-down-soft)", border: "1px solid rgba(217,83,96,0.35)", color: "var(--v2-down)" }}
          >
            <Lock className="size-5" />
          </span>
          <div className="space-y-1">
            <h2 className="v2-display text-lg font-semibold text-foreground">OKX 實盤通道目前處於程式層硬鎖狀態</h2>
            <p className="text-t3 text-muted-foreground leading-relaxed">
              依 CatOS 安全底線，實盤（Live）維持程式碼層級硬鎖：不會對外送出任何實盤下單、撤單或帳戶修改請求，必須待模擬盤觀察達標並經使用者明確授權後才開放。
            </p>
          </div>
        </div>

        <div
          className="rounded-md p-4 space-y-2 text-t2"
          style={{ border: "1px solid var(--v2-border)", background: "var(--v2-bg)" }}
        >
          <div className="flex items-center justify-between">
            <span className="text-muted-foreground">實盤 API 下單閘門</span>
            <span className="v2-num font-semibold" style={{ color: "var(--v2-down)" }}>LOCKED</span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-muted-foreground">模擬盤策略驗證狀態</span>
            <span className="v2-num inline-flex items-center gap-1" style={{ color: "var(--v2-up)" }}>
              <ShieldCheck className="size-3.5" /> OKX Demo 持續對帳中
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-muted-foreground">風控門檻底線</span>
            <span className="v2-num text-foreground">單幣上限 50% · Soft -5% · Hard -10%</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() => setEnvMode("demo")}
            className="inline-flex items-center gap-1.5 rounded-md px-4 py-2 text-t3 font-semibold cursor-pointer"
            style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
          >
            <span>切換回 OKX 模擬盤</span>
            <ArrowRight className="size-4" />
          </button>
          <button
            type="button"
            onClick={() => navigate("/live")}
            className="inline-flex items-center gap-1.5 rounded-md px-4 py-2 text-t3 font-medium text-muted-foreground hover:text-foreground cursor-pointer"
            style={{ border: "1px solid var(--v2-border-strong)" }}
          >
            <span>檢視完整實盤前置檢核表</span>
          </button>
        </div>
      </div>
    </div>
  );
}

function DashboardCanvas() {
  const isMobile = useIsMobile();
  const editMode = useV2WorkspaceStore((s) => s.editMode);
  const layoutItems = useV2WorkspaceStore((s) => s.layoutItems);
  const savedLayouts = useV2WorkspaceStore((s) => s.savedLayouts);
  const activeLayoutId = useV2WorkspaceStore((s) => s.activeLayoutId);
  const toggleCardVisible = useV2WorkspaceStore((s) => s.toggleCardVisible);
  const updateCardSize = useV2WorkspaceStore((s) => s.updateCardSize);
  const swapOrMoveCards = useV2WorkspaceStore((s) => s.swapOrMoveCards);
  const resetLayoutDefault = useV2WorkspaceStore((s) => s.resetLayoutDefault);
  const saveLayoutPreset = useV2WorkspaceStore((s) => s.saveLayoutPreset);
  const applySavedLayout = useV2WorkspaceStore((s) => s.applySavedLayout);
  const deleteSavedLayout = useV2WorkspaceStore((s) => s.deleteSavedLayout);

  const density = useV2ThemeStore((s) => s.config.density);

  const [dragFrom, setDragFrom] = useState<V2CardId | null>(null);
  const [dragOver, setDragOver] = useState<V2CardId | null>(null);
  const [layoutName, setLayoutName] = useState("");
  const gridRef = useRef<HTMLDivElement>(null);

  const visibleItems = layoutItems.filter((it) => it.visible);
  const hiddenItems = layoutItems.filter((it) => !it.visible);

  // 右下角拖曳縮放卡片尺寸（寬度依 12 欄對齊，高度平滑 10px 步進）
  const startResize = (item: V2CardLayoutItem, e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const gridEl = gridRef.current;
    const gridW = gridEl ? gridEl.getBoundingClientRect().width : 1200;
    const colUnit = Math.max(48, gridW / 12);
    const startX = e.clientX;
    const startY = e.clientY;
    const startCols = item.colSpan;
    const startH = item.height;

    const onMove = (ev: PointerEvent) => {
      const dx = ev.clientX - startX;
      const dy = ev.clientY - startY;
      const nextCols = Math.max(4, Math.min(12, Math.round(startCols + dx / colUnit)));
      const nextH = Math.max(300, Math.min(760, Math.round((startH + dy) / 10) * 10));
      updateCardSize(item.id, { colSpan: nextCols, height: nextH });
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const gapPx = Math.round(14 * (density / 100));

  return (
    <div className="mx-auto w-full max-w-[1680px] space-y-3">
      {/* 僅在點開「編輯看板」後才浮出排版控制列（平時零雜訊） */}
      {editMode && !isMobile && (
        <div
          className="v2-card px-4 py-3 space-y-3"
          style={{ borderColor: "var(--v2-accent-ring)" }}
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-t2 font-semibold" style={{ color: "var(--v2-accent)" }}>
                看板排版編輯模式
              </span>
              <span className="text-t1 text-muted-foreground">
                拖曳卡片頂部可互換位置 · 拖曳右下角手把可自由縮放寬高
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={layoutName}
                onChange={(e) => setLayoutName(e.target.value)}
                placeholder="輸入名稱儲存目前排版…"
                className="rounded px-2.5 py-1 text-t2 text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
                style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-bg)" }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && layoutName.trim()) {
                    saveLayoutPreset(layoutName);
                    setLayoutName("");
                  }
                }}
              />
              <button
                type="button"
                onClick={() => {
                  saveLayoutPreset(layoutName);
                  setLayoutName("");
                }}
                className="inline-flex items-center gap-1 rounded px-3 py-1 text-t2 font-semibold cursor-pointer"
                style={{ background: "var(--v2-accent)", color: "var(--v2-accent-ink)" }}
              >
                <Save className="size-3.5" />
                <span>儲存排版</span>
              </button>
              <button
                type="button"
                onClick={resetLayoutDefault}
                className="inline-flex items-center gap-1 rounded px-2.5 py-1 text-t2 text-muted-foreground hover:text-foreground cursor-pointer"
                style={{ border: "1px solid var(--v2-border)" }}
              >
                <RotateCcw className="size-3.5" />
                <span>重設 4 卡預設</span>
              </button>
            </div>
          </div>

          {/* 新增隱藏卡片 + 快速套用已存排版 */}
          <div
            className="flex flex-wrap items-center justify-between gap-3 pt-2.5"
            style={{ borderTop: "1px solid var(--v2-border)" }}
          >
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-t1 text-muted-foreground mr-1">可新增卡片：</span>
              {hiddenItems.length === 0 ? (
                <span className="text-t1 text-muted-foreground/70">全部卡片均已顯示</span>
              ) : (
                hiddenItems.map((it) => (
                  <button
                    key={it.id}
                    type="button"
                    onClick={() => toggleCardVisible(it.id)}
                    className="inline-flex items-center gap-1 rounded px-2 py-1 text-t1 text-foreground hover:border-primary/60 cursor-pointer"
                    style={{ border: "1px solid var(--v2-border-strong)", background: "var(--v2-bg)" }}
                  >
                    <Plus className="size-3" style={{ color: "var(--v2-accent)" }} />
                    <span>{V2_CARD_REGISTRY[it.id].titleZh}</span>
                  </button>
                ))
              )}
            </div>

            {savedLayouts.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-t1 text-muted-foreground mr-1">已儲存排版：</span>
                {savedLayouts.map((sl) => (
                  <div
                    key={sl.id}
                    className="inline-flex items-center rounded overflow-hidden"
                    style={{
                      border:
                        activeLayoutId === sl.id
                          ? "1px solid var(--v2-accent)"
                          : "1px solid var(--v2-border)",
                      background: activeLayoutId === sl.id ? "var(--v2-accent-soft)" : "var(--v2-bg)",
                    }}
                  >
                    <button
                      type="button"
                      onClick={() => applySavedLayout(sl.id)}
                      className="px-2 py-0.5 text-t1 text-foreground cursor-pointer"
                    >
                      {sl.name}
                    </button>
                    <button
                      type="button"
                      onClick={() => deleteSavedLayout(sl.id)}
                      aria-label={`刪除排版 ${sl.name}`}
                      className="px-1.5 py-0.5 text-muted-foreground hover:text-down cursor-pointer"
                      style={{ borderLeft: "1px solid var(--v2-border)" }}
                    >
                      <Trash2 className="size-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* 12 欄自由卡片網格（手機自動單欄堆疊） */}
      <div
        ref={gridRef}
        className="grid grid-cols-1 lg:grid-cols-12"
        style={{ gap: `${gapPx}px` }}
      >
        {visibleItems.map((item) => {
          const meta = V2_CARD_REGISTRY[item.id];
          const isOver = dragOver === item.id && dragFrom !== item.id;
          return (
            <section
              key={item.id}
              draggable={editMode && !isMobile}
              onDragStart={() => setDragFrom(item.id)}
              onDragOver={(e) => {
                if (!editMode || !dragFrom) return;
                e.preventDefault();
                if (dragOver !== item.id) setDragOver(item.id);
              }}
              onDragLeave={() => {
                if (dragOver === item.id) setDragOver(null);
              }}
              onDrop={(e) => {
                e.preventDefault();
                if (dragFrom && dragFrom !== item.id) {
                  swapOrMoveCards(dragFrom, item.id);
                }
                setDragFrom(null);
                setDragOver(null);
              }}
              onDragEnd={() => {
                setDragFrom(null);
                setDragOver(null);
              }}
              className="v2-card relative flex min-w-0 flex-col overflow-hidden"
              style={{
                gridColumn: isMobile ? undefined : `span ${item.colSpan} / span ${item.colSpan}`,
                height: isMobile ? (item.id === "equity" ? "auto" : "420px") : `${item.height}px`,
                minHeight: isMobile && item.id === "equity" ? "440px" : undefined,
                borderColor: isOver
                  ? "var(--v2-accent)"
                  : editMode
                  ? "var(--v2-border-strong)"
                  : "var(--v2-border)",
              }}
            >
              {/* 編輯態卡片控制條 */}
              {editMode && !isMobile && (
                <div
                  className="flex shrink-0 items-center justify-between gap-2 px-3 py-1.5 cursor-grab active:cursor-grabbing select-none"
                  style={{
                    background: "var(--v2-accent-soft)",
                    borderBottom: "1px solid var(--v2-accent-ring)",
                  }}
                >
                  <div className="flex items-center gap-1.5 min-w-0">
                    <GripVertical className="size-3.5 shrink-0" style={{ color: "var(--v2-accent)" }} />
                    <span className="text-t1 font-semibold text-foreground truncate">{meta.titleZh}</span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className="v2-num text-t1 text-muted-foreground">
                      {item.colSpan}/12 欄 · {item.height}px
                    </span>
                    <button
                      type="button"
                      onClick={() => toggleCardVisible(item.id)}
                      title="隱藏此卡片"
                      aria-label={`隱藏 ${meta.titleZh}`}
                      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-t1 text-muted-foreground hover:text-down cursor-pointer"
                    >
                      <EyeOff className="size-3" />
                      <span>隱藏</span>
                    </button>
                  </div>
                </div>
              )}

              {/* 卡片實際內容 */}
              <div className="flex-1 min-h-0 overflow-hidden">{renderCardContent(item.id)}</div>

              {/* 編輯態右下角拖曳縮放手把 */}
              {editMode && !isMobile && (
                <div
                  onPointerDown={(e) => startResize(item, e)}
                  title="拖曳自由調整卡片寬度與高度"
                  aria-label={`縮放 ${meta.titleZh}`}
                  className="absolute right-0 bottom-0 z-20 grid size-5 cursor-nwse-resize place-items-end p-1 select-none touch-none"
                >
                  <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
                    <path d="M9 1L1 9M9 5L5 9" stroke="var(--v2-accent)" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}

/**
 * 總覽入口：依全域三段膠囊 (虛擬 / OKX 模擬 / OKX 實盤) 原地切換真實資料來源
 */
export function V2Dashboard() {
  const envMode = useV2WorkspaceStore((s) => s.envMode);

  if (envMode === "live") {
    return <LiveLockedPanel />;
  }

  if (envMode === "demo") {
    return (
      <PortfolioDashboardProvider pollMs={15000}>
        <DashboardCanvas />
      </PortfolioDashboardProvider>
    );
  }

  // envMode === "local"（虛擬本機模擬：不掛 PortfolioDashboardProvider，全部卡片直連 catStore）
  return <DashboardCanvas />;
}
