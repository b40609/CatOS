import { useState, useRef, useEffect } from "react";
import { HelpCircle, Layers, LayoutGrid, SlidersHorizontal, X } from "lucide-react";
import {
  useV2LayoutLabStore,
  type CardStyleVersion,
  type LabScenePreset,
  type MultiCardAxisVersion,
} from "@/v2/store/v2LayoutLabStore";
import { useIsMobile } from "@/hooks/use-mobile";

const CARD_STYLE_OPTIONS: Array<{ id: CardStyleVersion; short: string; tip: string }> = [
  {
    id: "S1",
    short: "S1 純黑細線",
    tip: "底色 99% 融入純黑畫布，只用極淡 1px 冷灰細線勾勒 12px 圓角，零陰影零內盒",
  },
  {
    id: "S2",
    short: "S2 霧黑絲絨",
    tip: "比純黑多 2.5% 溫潤消光霧黑層次＋淡灰細線，焦點處僅有一絲無框微光呼吸",
  },
  {
    id: "S3",
    short: "S3 超透玻璃",
    tip: "極低不透明度＋28px 真實毛玻璃折射深空微光＋水晶細光學邊緣（iOS / visionOS 透感）",
  },
  {
    id: "S4",
    short: "S4 煙燻玻璃",
    tip: "深夜盯盤專用暗色煙燻半透玻璃（56% 深黑半透＋24px 柔霧折光），沉靜不刺眼",
  },
  {
    id: "S5",
    short: "S5 無框懸浮",
    tip: "卡片感趨近於零：平常近乎隱形直接懸浮於純黑背景，滑鼠移入才浮出極淡細線輪廓",
  },
];

const MULTI_OPTIONS: Array<{ id: MultiCardAxisVersion; short: string; tip: string }> = [
  {
    id: "3A",
    short: "3A 分割頁籤",
    tip: "既有分割樹升級同格 Tab Stack 頁籤堆疊（拖到卡片中央即疊入）＋安全底線",
  },
  {
    id: "3B",
    short: "3B Dockview",
    tip: "開源 dockview IDE 停靠引擎（原生多頁籤、自由拖放與單格最大化）",
  },
  {
    id: "3C",
    short: "3C 安全捲動",
    tip: "不疊頁籤，首屏核心 4 卡＋往下平滑捲動看完整下方選配卡",
  },
];

const SCENE_OPTIONS: Array<{ id: LabScenePreset; label: string; tip: string }> = [
  { id: "4cards", label: "4卡", tip: "載入標準 4 張核心卡片" },
  { id: "7cards", label: "7卡全開", tip: "一鍵載入全部 7 張卡片，對比 3A / 3B / 3C" },
];

function SegGroup<T extends string>({
  label,
  value,
  options,
  onChange,
  testPrefix,
}: {
  label: string;
  value: T;
  options: Array<{ id: T; short: string; tip: string }>;
  onChange: (v: T) => void;
  testPrefix: string;
}) {
  return (
    <div
      className="inline-flex items-center rounded-lg p-[2px]"
      style={{
        background: "rgba(255, 255, 255, 0.035)",
        border: "1px solid rgba(255, 255, 255, 0.07)",
      }}
      role="group"
      aria-label={label}
    >
      <span className="hidden xl:inline px-1.5 text-t1 text-muted-foreground select-none">
        {label}
      </span>
      {options.map((opt) => {
        const active = value === opt.id;
        return (
          <button
            key={opt.id}
            type="button"
            data-testid={`${testPrefix}-${opt.id}`}
            aria-pressed={active}
            title={opt.tip}
            onClick={() => onChange(opt.id)}
            className="rounded-md px-2 py-0.5 text-t1 font-medium transition-all cursor-pointer whitespace-nowrap"
            style={{
              background: active ? "rgba(212, 178, 114, 0.16)" : "transparent",
              color: active ? "var(--v2-accent)" : "var(--v2-muted)",
              border: active ? "1px solid rgba(212, 178, 114, 0.36)" : "1px solid transparent",
            }}
          >
            {opt.short}
          </button>
        );
      })}
    </div>
  );
}

/**
 * 嵌入頂欄中央的方案比較切換器（1B 6px 與 2A 自適應已定案，只保留待決的 5 種卡片方案與軸 3 多卡架構）
 */
export function V2LayoutLabBar() {
  const isMobile = useIsMobile();
  const cardStyle = useV2LayoutLabStore((s) => s.cardStyle);
  const multiCardAxis = useV2LayoutLabStore((s) => s.multiCardAxis);
  const activeScene = useV2LayoutLabStore((s) => s.activeScene);
  const setCardStyle = useV2LayoutLabStore((s) => s.setCardStyle);
  const setMultiCardAxis = useV2LayoutLabStore((s) => s.setMultiCardAxis);
  const triggerScene = useV2LayoutLabStore((s) => s.triggerScene);

  const [helpOpen, setHelpOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const popRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!helpOpen && !mobileOpen) return;
    const onDown = (e: MouseEvent) => {
      if (popRef.current && !popRef.current.contains(e.target as Node)) {
        setHelpOpen(false);
        setMobileOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setHelpOpen(false);
        setMobileOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [helpOpen, mobileOpen]);

  const activeCardLabel = CARD_STYLE_OPTIONS.find((x) => x.id === cardStyle)?.short ?? cardStyle;

  if (isMobile) {
    return (
      <div className="relative mb-2.5 w-full" ref={popRef}>
        <div
          className="flex w-full items-center justify-between gap-2 rounded-xl px-3 py-2"
          style={{
            background: "rgba(255, 255, 255, 0.03)",
            border: "1px solid rgba(255, 255, 255, 0.08)",
          }}
        >
          <span className="text-t1 text-muted-foreground truncate">
            卡片風格 <strong className="v2-num text-foreground font-semibold">{activeCardLabel}</strong>
          </span>
          <button
            type="button"
            data-testid="lab-mobile-trigger"
            onClick={() => setMobileOpen((v) => !v)}
            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-t1 font-medium cursor-pointer"
            style={{
              border: "1px solid var(--v2-accent-ring)",
              background: "var(--v2-accent-soft)",
              color: "var(--v2-accent)",
            }}
          >
            <SlidersHorizontal className="size-3.5" />
            <span>切換方案</span>
          </button>
        </div>

        {mobileOpen && (
          <div
            className="fixed top-14 right-3 left-3 z-50 rounded-xl p-3.5 space-y-3"
            style={{
              background: "rgba(12, 14, 18, 0.96)",
              backdropFilter: "blur(20px)",
              WebkitBackdropFilter: "blur(20px)",
              border: "1px solid var(--v2-border-strong)",
              boxShadow: "0 16px 40px rgba(0,0,0,0.85)",
            }}
          >
            <div className="flex items-center justify-between">
              <span className="text-t3 font-semibold text-foreground">選擇卡片風格與多卡架構</span>
              <button
                type="button"
                onClick={() => setMobileOpen(false)}
                aria-label="關閉比較選單"
                className="p-1 text-muted-foreground hover:text-foreground cursor-pointer"
              >
                <X className="size-4" />
              </button>
            </div>

            <div className="space-y-2">
              <div className="text-t1 text-muted-foreground">卡片風格（已定案 1B 6px · 2A 自適應）</div>
              <div className="grid grid-cols-2 gap-1.5">
                {CARD_STYLE_OPTIONS.map((o) => (
                  <button
                    key={o.id}
                    type="button"
                    onClick={() => setCardStyle(o.id)}
                    className="rounded-lg py-1.5 px-2 text-t1 font-medium cursor-pointer text-left"
                    style={{
                      background: cardStyle === o.id ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.04)",
                      border: cardStyle === o.id ? "1px solid var(--v2-accent-ring)" : "1px solid rgba(255,255,255,0.08)",
                      color: cardStyle === o.id ? "var(--v2-accent)" : "var(--v2-fg)",
                    }}
                  >
                    {o.short}
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-2">
              <div className="text-t1 text-muted-foreground">軸 3 · 多卡片架構</div>
              <div className="grid grid-cols-3 gap-1.5">
                {MULTI_OPTIONS.map((o) => (
                  <button
                    key={o.id}
                    type="button"
                    onClick={() => setMultiCardAxis(o.id)}
                    className="rounded-lg py-1.5 text-t1 font-medium cursor-pointer"
                    style={{
                      background: multiCardAxis === o.id ? "var(--v2-accent-soft)" : "rgba(255,255,255,0.04)",
                      border: multiCardAxis === o.id ? "1px solid var(--v2-accent-ring)" : "1px solid rgba(255,255,255,0.08)",
                      color: multiCardAxis === o.id ? "var(--v2-accent)" : "var(--v2-fg)",
                    }}
                  >
                    {o.short}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      ref={popRef}
      data-testid="v2-layout-lab-bar"
      className="relative flex items-center gap-2 min-w-0 overflow-x-auto no-scrollbar"
    >
      <SegGroup
        label="卡片"
        value={cardStyle}
        options={CARD_STYLE_OPTIONS}
        onChange={setCardStyle}
        testPrefix="lab-card"
      />
      <SegGroup
        label="多卡"
        value={multiCardAxis}
        options={MULTI_OPTIONS}
        onChange={setMultiCardAxis}
        testPrefix="lab-multi"
      />

      <div
        className="inline-flex items-center rounded-lg p-[2px] shrink-0"
        style={{
          background: "rgba(255, 255, 255, 0.03)",
          border: "1px solid rgba(255, 255, 255, 0.07)",
        }}
        role="group"
        aria-label="快捷實測場景"
      >
        {SCENE_OPTIONS.map((sc) => {
          const active = activeScene === sc.id;
          const Icon = sc.id === "7cards" ? Layers : LayoutGrid;
          return (
            <button
              key={sc.id}
              type="button"
              data-testid={`lab-scene-${sc.id}`}
              title={sc.tip}
              onClick={() => triggerScene(sc.id)}
              className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-t1 font-medium transition-colors cursor-pointer whitespace-nowrap"
              style={{
                background: active ? "rgba(255, 255, 255, 0.1)" : "transparent",
                color: active ? "var(--v2-fg)" : "var(--v2-muted)",
              }}
            >
              <Icon className="size-3" />
              <span>{sc.label}</span>
            </button>
          );
        })}
      </div>

      <button
        type="button"
        onClick={() => setHelpOpen((v) => !v)}
        aria-label="檢視 5 種卡片方案說明"
        title="5 種卡片方案差異說明"
        className="grid size-7 shrink-0 place-items-center rounded-md text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
        style={{
          border: helpOpen ? "1px solid var(--v2-accent-ring)" : "1px solid transparent",
          color: helpOpen ? "var(--v2-accent)" : undefined,
        }}
      >
        <HelpCircle className="size-3.5" />
      </button>

      {helpOpen && (
        <div
          className="fixed top-14 left-1/2 -translate-x-1/2 z-50 w-[560px] max-w-[92vw] rounded-xl p-4 space-y-2.5 text-t2"
          style={{
            background: "rgba(12, 14, 18, 0.96)",
            backdropFilter: "blur(20px)",
            WebkitBackdropFilter: "blur(20px)",
            border: "1px solid var(--v2-border-strong)",
            boxShadow: "0 20px 56px rgba(0,0,0,0.85)",
          }}
        >
          <div className="flex items-center justify-between">
            <span className="text-t4 font-semibold text-foreground">
              5 種輕質感卡片方案（已鎖定 1B 6px · 2A 自適應）
            </span>
            <button
              type="button"
              onClick={() => setHelpOpen(false)}
              aria-label="關閉說明"
              className="p-1 text-muted-foreground hover:text-foreground cursor-pointer"
            >
              <X className="size-3.5" />
            </button>
          </div>
          <div className="space-y-1.5 text-t1 text-muted-foreground leading-relaxed">
            {CARD_STYLE_OPTIONS.map((o) => (
              <p key={o.id}>
                <strong className="text-foreground">{o.short}：</strong>
                {o.tip}
              </p>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
