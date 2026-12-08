import { useState, useRef, useEffect } from "react";
import { HelpCircle, Layers, LayoutGrid, Minimize2, SlidersHorizontal, X } from "lucide-react";
import {
  useV2LayoutLabStore,
  type LabScenePreset,
  type MultiCardAxisVersion,
  type ScaleAxisVersion,
  type SeamAxisVersion,
} from "@/v2/store/v2LayoutLabStore";
import { useIsMobile } from "@/hooks/use-mobile";

const SEAM_OPTIONS: Array<{ id: SeamAxisVersion; short: string; tip: string }> = [
  { id: "1A", short: "1A 1px", tip: "0px 貼邊＋共享 1px 低對比暗線（VS Code / Bloomberg 一體式）" },
  { id: "1B", short: "1B 6px", tip: "6px 緊湊外框＋6px 純黑呼吸縫＋12px 精工圓角＋頂部微光邊" },
  { id: "1C", short: "1C 曜石", tip: "10px 緊湊外框＋10px 純黑溝槽＋16px 溫潤大圓角＋黑曜石微漸層與玻璃折光高光" },
];

const SCALE_OPTIONS: Array<{ id: ScaleAxisVersion; short: string; tip: string }> = [
  { id: "2A", short: "2A 自適應", tip: "全卡二維寬×高三檔漸進變形，拉矮圓餅無硬鎖、權益卡自動緊縮零截斷" },
  { id: "2B", short: "2B 內捲軸", tip: "解除圓餅削頭但保留各卡原排版，高度不足時改走卡片內部平滑捲軸" },
];

const MULTI_OPTIONS: Array<{ id: MultiCardAxisVersion; short: string; tip: string }> = [
  { id: "3A", short: "3A 分割頁籤", tip: "現有二元分割樹升級同格 Tab Stack 頁籤堆疊（拖到卡片中央即疊入）＋安全底線" },
  { id: "3B", short: "3B Dockview", tip: "開源 dockview IDE 停靠引擎（原生多頁籤、1px Sash、最大化單格、自由拖放）" },
  { id: "3C", short: "3C 安全捲動", tip: "不疊頁籤，調高各卡安全底線高度，開 7 卡時首屏看核心 4 卡＋往下平滑捲動" },
];

const SCENE_OPTIONS: Array<{ id: LabScenePreset; label: string; tip: string }> = [
  { id: "4cards", label: "4卡", tip: "載入標準 4 張核心卡片" },
  { id: "7cards", label: "7卡全開", tip: "一鍵載入全部 7 張卡片，立即對比 3A / 3B / 3C" },
  { id: "short175", label: "拉矮實測", tip: "將上排壓縮至 ~175px，實測 2A vs 2B 防削頭防截斷" },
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
      className="inline-flex items-center rounded-md p-[2px]"
      style={{
        background: "rgba(244, 236, 220, 0.04)",
        border: "1px solid var(--v2-border)",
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
            className="rounded px-2 py-0.5 text-t1 font-medium transition-colors cursor-pointer whitespace-nowrap"
            style={{
              background: active ? "var(--v2-accent-soft)" : "transparent",
              color: active ? "var(--v2-accent)" : "var(--v2-muted)",
              border: active ? "1px solid var(--v2-accent-ring)" : "1px solid transparent",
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
 * 嵌入既有頂欄中央的「三軸方案即時比較切換器」：
 * - 桌機零新增垂直高度（直接利用頂欄空白區），一鍵切換軸 1 / 軸 2 / 軸 3 與 7 卡／拉矮壓測場景
 * - 行動端收合為單一按鈕，點擊開啟浮層選單，絕不造成橫向溢出
 */
export function V2LayoutLabBar() {
  const isMobile = useIsMobile();
  const seamAxis = useV2LayoutLabStore((s) => s.seamAxis);
  const scaleAxis = useV2LayoutLabStore((s) => s.scaleAxis);
  const multiCardAxis = useV2LayoutLabStore((s) => s.multiCardAxis);
  const activeScene = useV2LayoutLabStore((s) => s.activeScene);
  const setSeamAxis = useV2LayoutLabStore((s) => s.setSeamAxis);
  const setScaleAxis = useV2LayoutLabStore((s) => s.setScaleAxis);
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

  if (isMobile) {
    return (
      <div className="relative mb-2.5 w-full" ref={popRef}>
        <div
          className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2"
          style={{
            background: "var(--v2-surface)",
            border: "1px solid var(--v2-border)",
          }}
        >
          <span className="text-t1 text-muted-foreground truncate">
            比較組合 <strong className="v2-num text-foreground font-semibold">{seamAxis} · {scaleAxis} · {multiCardAxis}</strong>
          </span>
          <button
            type="button"
            data-testid="lab-mobile-trigger"
            onClick={() => setMobileOpen((v) => !v)}
            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-t1 font-medium cursor-pointer"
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
            className="fixed top-14 right-3 left-3 z-50 rounded-lg p-3.5 space-y-3"
            style={{
              background: "var(--v2-popover)",
              border: "1px solid var(--v2-border-strong)",
              boxShadow: "0 16px 40px rgba(0,0,0,0.8)",
            }}
          >
            <div className="flex items-center justify-between">
              <span className="text-t3 font-semibold text-foreground">版面與縮放方案比較</span>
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
              <div className="text-t1 text-muted-foreground">軸 1 · 邊框與縫隙</div>
              <div className="grid grid-cols-3 gap-1.5">
                {SEAM_OPTIONS.map((o) => (
                  <button
                    key={o.id}
                    type="button"
                    onClick={() => setSeamAxis(o.id)}
                    className="rounded py-1.5 text-t1 font-medium cursor-pointer"
                    style={{
                      background: seamAxis === o.id ? "var(--v2-accent-soft)" : "rgba(244,236,220,0.04)",
                      border: seamAxis === o.id ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                      color: seamAxis === o.id ? "var(--v2-accent)" : "var(--v2-fg)",
                    }}
                  >
                    {o.short}
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-2">
              <div className="text-t1 text-muted-foreground">軸 2 · 卡片縮放</div>
              <div className="grid grid-cols-2 gap-1.5">
                {SCALE_OPTIONS.map((o) => (
                  <button
                    key={o.id}
                    type="button"
                    onClick={() => setScaleAxis(o.id)}
                    className="rounded py-1.5 text-t1 font-medium cursor-pointer"
                    style={{
                      background: scaleAxis === o.id ? "var(--v2-accent-soft)" : "rgba(244,236,220,0.04)",
                      border: scaleAxis === o.id ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
                      color: scaleAxis === o.id ? "var(--v2-accent)" : "var(--v2-fg)",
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
                    className="rounded py-1.5 text-t1 font-medium cursor-pointer"
                    style={{
                      background: multiCardAxis === o.id ? "var(--v2-accent-soft)" : "rgba(244,236,220,0.04)",
                      border: multiCardAxis === o.id ? "1px solid var(--v2-accent-ring)" : "1px solid var(--v2-border)",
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
      className="relative flex items-center gap-1.5 min-w-0 overflow-x-auto no-scrollbar"
    >
      <SegGroup
        label="邊縫"
        value={seamAxis}
        options={SEAM_OPTIONS}
        onChange={setSeamAxis}
        testPrefix="lab-seam"
      />
      <SegGroup
        label="縮放"
        value={scaleAxis}
        options={SCALE_OPTIONS}
        onChange={setScaleAxis}
        testPrefix="lab-scale"
      />
      <SegGroup
        label="多卡"
        value={multiCardAxis}
        options={MULTI_OPTIONS}
        onChange={setMultiCardAxis}
        testPrefix="lab-multi"
      />

      <span className="h-4 w-[1px] shrink-0" style={{ background: "var(--v2-border-strong)" }} />

      {/* 一鍵壓測場景（4 卡標準 / 7 卡全開 / 175px 拉矮實測） */}
      <div
        className="inline-flex items-center rounded-md p-[2px] shrink-0"
        style={{
          background: "rgba(244, 236, 220, 0.03)",
          border: "1px solid var(--v2-border)",
        }}
        role="group"
        aria-label="快捷實測場景"
      >
        {SCENE_OPTIONS.map((sc) => {
          const active = activeScene === sc.id;
          const Icon =
            sc.id === "7cards" ? Layers : sc.id === "short175" ? Minimize2 : LayoutGrid;
          return (
            <button
              key={sc.id}
              type="button"
              data-testid={`lab-scene-${sc.id}`}
              title={sc.tip}
              onClick={() => triggerScene(sc.id)}
              className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-t1 font-medium transition-colors cursor-pointer whitespace-nowrap"
              style={{
                background: active ? "rgba(244, 236, 220, 0.1)" : "transparent",
                color: active ? "var(--v2-fg)" : "var(--v2-muted)",
              }}
            >
              <Icon className="size-3" />
              <span>{sc.label}</span>
            </button>
          );
        })}
      </div>

      {/* 互動操作說明浮層按鈕 */}
      <button
        type="button"
        onClick={() => setHelpOpen((v) => !v)}
        aria-label="檢視三軸方案差異與操作提示"
        title="方案差異與拖曳操作提示"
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
          className="fixed top-14 left-1/2 -translate-x-1/2 z-50 w-[560px] max-w-[92vw] rounded-lg p-4 space-y-2.5 text-t2"
          style={{
            background: "var(--v2-popover)",
            border: "1px solid var(--v2-border-strong)",
            boxShadow: "0 20px 56px rgba(0,0,0,0.85)",
          }}
        >
          <div className="flex items-center justify-between">
            <span className="text-t4 font-semibold text-foreground">
              三軸可互動實機比較說明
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
            <p>
              <strong className="text-foreground">軸 1 邊縫與質感：</strong>
              <code>1A 1px</code> 0px 貼邊共享 1px 暗線；
              <code>1B 6px</code> 6px 緊湊純黑縫＋12px 圓角；
              <code>1C 曜石</code> 10px 緊湊外框與純黑呼吸縫＋16px 溫潤大圓角＋黑曜石頂部折光高光（對標並超越參考質感）。
            </p>
            <p>
              <strong className="text-foreground">軸 2 縮放：</strong>
              點右上 <code>拉矮實測</code> 或手動拖拉水平分割線壓矮上排，對比{" "}
              <code>2A 自適應</code>（圓餅連續縮至 76–240px、權益卡三檔變形零截斷）與{" "}
              <code>2B 內捲軸</code>（原排版走獨立內部捲動條）。
            </p>
            <p>
              <strong className="text-foreground">軸 3 多卡：</strong>
              點 <code>7卡全開</code> 對比{" "}
              <code>3A 分割頁籤</code>（拖卡片到另一卡中央即疊為同格頁籤，點頁籤「拆出」可獨立）、
              <code>3B Dockview</code>（原生 IDE 頁籤停靠、自由拖曳與單格最大化）、
              <code>3C 安全捲動</code>（無頁籤，首屏核心 4 卡＋往下平滑捲動看完整下方卡片）。
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
