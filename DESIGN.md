---
name: "CatOS v2 — Swiss Noir Private Quant Terminal"
description: "純黑深空畫布、冷中性黑曜石層次與溫潤香檳金單一輔色的瑞士私行級量化交易終端設計系統"
colors:
  accent: "#d4b272"
  accent-ink: "#0a0907"
  gold-bright: "#e5c88e"
  gold-cta-deep: "#b89452"
  gold-dim: "#9c7e47"
  canvas-bg: "#000000"
  leaf-surface: "#050608"
  sidebar-bg: "#06070a"
  surface: "#0d0f14"
  popover: "#11141b"
  surface-raised: "#14171f"
  fg-ivory: "#f5f7fa"
  fg-muted: "#8e95a3"
  fg-dim: "#747b89"
  semantic-up: "#24c98b"
  semantic-down: "#f05a67"
  semantic-ok: "#24c98b"
  semantic-bad: "#f05a67"
  semantic-warn: "#ebb052"
  semantic-info: "#62a0ea"
  allocation-btc: "#df9452"
  allocation-eth: "#6ea8e5"
  allocation-sol: "#4cc3d1"
  allocation-arb: "#c8a96e"
  allocation-cash: "#525560"
  border-inner: "rgba(255, 255, 255, 0.048)"
  border-subtle: "rgba(255, 255, 255, 0.07)"
  border-leaf: "rgba(255, 255, 255, 0.085)"
  border-strong: "rgba(255, 255, 255, 0.14)"
  border-leaf-hover: "rgba(255, 255, 255, 0.15)"
typography:
  display:
    fontFamily: '"IBM Plex Sans", "IBM Plex Sans Fallback", -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", sans-serif'
    fontSize: "24px"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "-0.02em"
  headline:
    fontFamily: '"IBM Plex Sans", "IBM Plex Sans Fallback", -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", sans-serif'
    fontSize: "14px"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.015em"
  title:
    fontFamily: '"IBM Plex Sans", "IBM Plex Sans Fallback", -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", sans-serif'
    fontSize: "13.5px"
    fontWeight: 600
    lineHeight: 1.35
  body:
    fontFamily: '"IBM Plex Sans", "IBM Plex Sans Fallback", -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", sans-serif'
    fontSize: "12.5px"
    fontWeight: 400
    lineHeight: 1.45
  label:
    fontFamily: '"IBM Plex Sans", "IBM Plex Sans Fallback", -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", sans-serif'
    fontSize: "10.5px"
    fontWeight: 500
    lineHeight: 1.25
  numeric:
    fontFamily: '"JetBrains Mono", "JetBrains Mono Fallback", ui-monospace, SFMono-Regular, Menlo, monospace'
    fontSize: "12.5px"
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: "0em"
    fontFeature: "tabular-nums"
rounded:
  xs: "5px"
  sm: "7px"
  md: "8px"
  control: "9px"
  card: "12px"
  pill: "999px"
spacing:
  2xs: "2px"
  xs: "4px"
  seam: "6px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "20px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.accent-ink}"
    rounded: "{rounded.control}"
    padding: "6px 16px"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.fg-muted}"
    rounded: "{rounded.control}"
    padding: "6px 12px"
  segmented-control:
    backgroundColor: "rgba(255, 255, 255, 0.028)"
    textColor: "{colors.fg-muted}"
    rounded: "{rounded.control}"
    padding: "2px"
  segmented-button-active:
    backgroundColor: "rgba(255, 255, 255, 0.095)"
    textColor: "{colors.fg-ivory}"
    rounded: "{rounded.sm}"
    padding: "3px 9px"
  card-leaf:
    backgroundColor: "{colors.leaf-surface}"
    textColor: "{colors.fg-ivory}"
    rounded: "{rounded.card}"
    padding: "14px 20px"
  input-field:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.fg-ivory}"
    rounded: "{rounded.md}"
    padding: "8px 12px"
  nav-item:
    backgroundColor: "transparent"
    textColor: "{colors.fg-muted}"
    rounded: "{rounded.control}"
    padding: "0px 10px"
    height: "34px"
  nav-item-active:
    backgroundColor: "rgba(255, 255, 255, 0.085)"
    textColor: "{colors.fg-ivory}"
    rounded: "{rounded.control}"
    padding: "0px 10px"
    height: "34px"
---

# Design System: CatOS v2 — Swiss Noir Private Quant Terminal

## Overview

**Creative North Star: "The Zurich Vault Terminal"**

CatOS v2 為本機量化研發與資產配置的暗色私行終端系統（Operate Mode），權威變數位於 `frontend/cat-os-vite/src/v2/v2.css` 與 `frontend/cat-os-vite/src/v2/store/v2ThemeStore.ts`。以純黑畫布（`--v2-bg`）承載冷中性黑曜石層次與單一香檳金輔色（`--v2-accent`），退去裝飾光暈與冗餘框線，突顯權益、回撤、曝險與對帳真相。

系統嚴守「精密表格對齊、單一展開明細抽屜、低頻操作退居次要層」紀律；保留 `BotAvatarBadge` 彩色微框辨識並去重複狀態綠點（`D-20261209-01`）；明確拒絕霓虹漸層字、亮紫裝飾色、盒中盒（Nested Cards）、圓角左側粗色條、每列重複表頭、中文套等寬字體，以及主區重複靜態大標題或眉標（Eyebrow）。

**Key Characteristics:**
- **純黑細線與三材質引擎**：預設 `oled`（`#000000` 畫布、`#050608` 卡面、`1px` `--v2-leaf-border`、零陰影），由 `--v2-leaf-*` 同步支援霧黑絲絨、`acrylic` 毛玻璃與 `mica` 無框懸浮。
- **高克制色彩分工**：香檳金僅點亮主確認 CTA、焦點環、啟用開關與當前導覽圖示；紅綠嚴格保留給盈虧、多空與關鍵狀態。
- **中英數混排紀律**：中文字一律用無襯線（`--v2-font-sans`），僅純數值／金額／百分比／時間／代碼獨立套 `.v2-num`（等寬 `tabular-nums`）。
- **精密表格與單一抽屜**：同構列表採欄位對齊表格（表頭僅置頂印一次），一次僅展開單一微亮一階抽屜呈現實戰執行與風險指標。
- **零閃白瞬切底座**：持久化 `V2Shell`、度量校準 Fallback 字體（冷開 `CLS <= 0.005`）、0ms SWR 快照與高阻尼緩動（`--v2-ease-out`）。

## Colors

純暗色專用（`color-scheme: dark`），以冷中性灰階為骨架，配單一香檳金與金融語意色。

### Primary
- **溫潤香檳金**（`--v2-accent` / `--gold`，HSL `39, 52%, 64%`）：用於主確認鈕、啟用開關（`.v2-switch`）、滑桿填充（`.v2-slider-fill`）、`:focus-visible`、`caret-color` 與當前導覽圖示；深墨襯字為 `--v2-accent-ink`。
- **柔霧金底與焦點框**（`--v2-accent-soft: rgba(212, 178, 114, 0.14)`、`--v2-accent-ring: rgba(212, 178, 114, 0.38)`）：用於 `::selection`、次要強調細框鈕與滑桿光環；`--gold-bright`、`--cta-to`、`--gold-dim` 供 `.catos-cta-pill` 與 `--color-chart-1` 對齊。

### Secondary
- **翠綠與緋紅**（`--v2-up` / `--v2-up-soft: rgba(36, 201, 139, 0.14)`、`--v2-down` / `--v2-down-soft: rgba(240, 90, 103, 0.14)`）：國際預設（`intl`）綠為正損益／多頭／買入、紅為負損益／回撤／空頭／災難線；台灣習慣（`tw`）下兩者互換。
- **警示、資訊與固定健康色**（`--v2-warn`、`--v2-info`、`--ok`／`--ok-soft`、`--bad`／`--bad-soft`）：`--v2-warn` 標示快照逾時、曝險 `>= 80%` 與已暫停；`--ok`／`--bad`（含柔霧底色 `--ok-soft`／`--bad-soft`）固定代表系統正常／故障、Kill-Switch、災難日損線與實盤硬鎖，嚴禁與行情 `--v2-up`／`--v2-down` 混用，確保台股紅漲綠跌切換不反轉系統燈號。

### Tertiary
- **跨卡同步曲線色**：定義於 `frontend/cat-os-vite/src/adapters/strategy-instances-adapter.ts`（`STRATEGY_COLOR`：`core_tsmom_1d` `#C8A96E`、`donchian_ens_9` `#6EA8E5`、`xsmom_14d_stagger7` `#DF9452`、`carry_3_spot_swap` `#35B37E`）、`frontend/cat-os-vite/src/v2/store/v2BotRosterStore.ts`（`BOT_COLOR_PALETTE`）與 `v2.css`（`--allocation-btc`..`--allocation-cash`），僅用於曲線、圓環、細條與極小策略色點。

### Neutral
- **黑曜石表面**：`--v2-bg`（畫布／頂欄）、`--v2-leaf-bg`（總覽葉片卡／浮島側欄）、`--v2-sidebar`（手機底欄／彈窗底列）、`--v2-surface`（`.v2-card`／`.panel`／輸入框）、`--v2-popover`（選單／Modal／Tooltip）、`--v2-surface-raised`（抬升容器／展開抽屜）。
- **文字與細框**：`--v2-fg`（主文／數值）、`--v2-muted`（表頭／說明，隨 `contrastBoost` `70%`–`140%` 調節）、`--v2-dim`（軸刻度／`stopped` 沉靜態）；半透明白框 `--v2-inner-border`（`4.8%`）、`--v2-border`（`7%`）、`--v2-leaf-border`（`8.5%`）、`--v2-border-strong`（`14%`）、`--v2-leaf-border-hover`（`15%`）。

### Named Rules
**The PnL-Only Red/Green Rule.** 紅（`--v2-down`）與綠（`--v2-up`）嚴格保留給盈虧／回撤與多空方向；系統健康與頂欄通知數字徽章一律採固定語意色 `--ok`／`--bad`（不隨紅漲綠跌互換），嚴禁作一般裝飾。

**The Quiet Champagne Rule.** 香檳金（`--v2-accent`）僅點亮關鍵確認 CTA、焦點環、啟用開關與當前導覽圖示，靜態卡面維持冷黑灰階。

**The Bot Badge & Curve-Synced Identity Rule（`D-20261209-01`）.** 策略與 Bot 識別保留現行黑金清透配色與 `BotAvatarBadge` 彩色微框圖示（同步權益圖曲線色，去亮紫改琥珀金 `#DF9452`），移除頭像角重複綠點（狀態僅由「狀態」欄單一承載）；`stopped` 項目整列自動降對比沉靜化。

## Typography

**Display & Body Font:** `"IBM Plex Sans"` / `"Inter"`（`v2.css` 靜態宣告 `"IBM Plex Sans", "IBM Plex Sans Fallback"` 度量校準堆疊；`SWISS_NOIR_DEFAULT` 預設 `"Inter", "Noto Sans TC"`）
**Label/Mono Font:** `"JetBrains Mono"`（配 `"JetBrains Mono Fallback", ui-monospace, monospace`）

**Character:** 無襯線負責緊湊清晰的中西文語意閱讀，`JetBrains Mono` 負責嚴格對齊的金融數字；度量校準 Fallback 確保冷啟動 `CLS <= 0.005`。

### Hierarchy
全站採嚴格 6 階具名 Token（由 `v2.css` 宣告並受 `npm run check:tokens` 守門，嚴禁未定義 `text-t0` / `text-t6..t9` 與 `text-[..px]`）：
- **Display**（`text-display` `24px`, `700`, `1.15`, `-0.02em`）：總權益主值與圓環主 HUD（`calcDonutHudFontSize` 於 `10px`–`28px` 防撞縮放），套 `.v2-num`。
- **Page / KPI Hero**（`text-t5` `16px`, `600`, `1.25`, `-0.015em`）：子頁主標題（`h1`）與績效頁機構級 KPI 主數值。
- **Card Title**（`text-t4` `13.5px`, `600`, `1.35`）：全站 `<V2CardHeader>` 主標（`<h3>` 帶 `min-w-[4.5em]` 防窄卡蒸發）、`CatOS` 字標與核心帳務值。
- **Body / Row**（`text-t3` `12.5px`, `400`–`500`, `1.45`）：表單標籤、側欄導覽項、列表主列名稱與頂欄鈕。
- **Compact Body**（`text-t2` `11.5px`, `400`–`500`, `1.4`）：次要數值、彈窗說明、篩選條與時間軸摘要。
- **Label / Micro**（`text-t1` `10.5px`, `500`–`600`, `1.25`）：置頂單次表頭、`.v2-seg-btn`、時間戳、`<kbd>` 與狀態微籤。

### Named Rules
**The CJK-Sans / Pure-Numeral Mono Rule.** 中文字一律用無襯線（`--v2-font-sans`）；**僅限**純數值、金額、百分比、倍率、時間戳與代碼獨立以 `<span>` 套 `.v2-num`（或 `.num`，啟用 `tabular-nums`），嚴禁將 `.v2-num` 掛在含中文字的父容器上。

**The Token-Locked Type Scale Rule.** `frontend/cat-os-vite/src/` 禁用 `text-[..px]` 任意字級與未定義幽靈級（如 `text-t6`），必用 `text-t1`..`text-t5` 或 `text-display` 並通過 `npm run check:tokens`（隨 `--v2-font-scale` `0.85`–`1.25` 縮放）；`<= 767px` 輸入框於 `@layer` 外強制 `16px !important` 防 iOS 放大。

## Layout

- **鎖定外殼**：`.v2-shell-root` 為 `fixed inset-0 flex overflow-hidden`；桌機總覽零整頁捲動，子頁與手機以 `<main class="v2-scroll">` 為唯一捲動區。頂欄（`.v2-topbar`）與側欄品牌區齊高 `48px`（`h-12`）；預設 `A2 floating` 浮島側欄外留 `6px`（`p-1.5`）縫隙、寬 `216px`（可調 `184px`–`340px`，`< 136px` 收為 `58px`）。
- **分割樹與遲滯檔位**：`WorkspaceGrid` 鎖定 `1B` `6px` 微縫隙，支援 `3A` 分頁疊合（`[data-has-tabs="true"]` 隱藏重複卡內標題）與 `3C` 展開捲動；各卡設遲滯區間切換 `full`／`compact`／`micro` 密度並用 `my-auto` 防削頭。
- **精密表格與單一抽屜**：同構列表主視圖採欄位對齊表格（文字左、數值右 `tabular-nums`），**表頭僅置頂印一次**。點擊列**一次僅展開單一明細抽屜**（`.v2-accordion` `grid-template-rows: 0fr -> 1fr`，`190ms`），採微亮一階表面並縮排對齊，僅放實戰執行、各腿拆帳與風控距離，不重複靜態文案、不套盒中盒。
- **行動端（`< 768px`）**：側欄轉左側滑抽屜，底部固定 5 欄導覽（`min-h-[52px]` + `--safe-bottom`），主區零橫向溢位，`.touch-hit` 確保 `>= 44×44px` 熱區。

## Elevation & Depth

預設 `SWISS_NOIR_DEFAULT`（`oled`）下靜態卡片與側欄**零陰影、零模糊**，靠 `#000000` → `#050608` → `#0d0f14` → `#14171f` 微明度差與 `1px` 半透明細框分層；陰影與 `backdrop-filter` 僅用於浮層或 `acrylic` 材質。

### Shadow Vocabulary
- **Resting Leaf / Card**（`box-shadow: none`）：`cardElevation >= 4` 時僅加微高光 `inset 0 1px 0 rgba(255, 255, 255, 0.035)`。
- **Chart Glass Tooltip**（`box-shadow: 0 8px 28px rgba(0, 0, 0, 0.68)` + `blur(14px)`）：十字準星浮動框。
- **Drop Overlay & Drag Ghost**：`.v2-drop-overlay` 為 `0 12px 32px rgba(0, 0, 0, 0.34)`；`.v2-drag-ghost` 為 `0 22px 54px rgba(0, 0, 0, 0.65)` + `blur(24px) saturate(135%)`（`z-100`）。
- **Popover & Modal**：`V2Select` 為 `0 18px 48px rgba(0, 0, 0, 0.8)` + `blur(24px)`（`z-130`）；`.v2-modal-surface` 為 `0 24px 64px rgba(0, 0, 0, 0.85)`。

### Named Rules
**The Single-Declaration Depth Rule.** 靜態平面只用「微明度差＋1px 細框」界定邊界，不疊加寬散陰影、硬偏移陰影或霓虹外發光。

**The High-Damping Motion & Zero-Syrup Drag Rule.** 過渡統一用 `--v2-ease-out: cubic-bezier(0.22, 1, 0.36, 1)` 與 `--v2-motion-ms: 180ms`（Tooltip `120ms`、落點 `115ms`、手風琴 `190ms`）；`.v2-drag-ghost` 跟手追蹤純 `transform` 直寫、禁加 `transform` transition。

## Shapes

採同心遞減圓角：卡片、浮島側欄、下拉浮層與 Modal 為 `12px`（`--v2-radius`，可調 `0px`–`20px`）；頂欄／側欄控制鈕、`.v2-seg` 外槽與 `V2Select` 觸發器為 `9px`；內嵌選中塊（`9px - 2px`）為 `7px`，頁籤滑塊與輸入框為 `8px`；`<kbd>` 與微籤為 `4px`–`6px`；開關、滑桿與 `6px` 色點為 `999px`。嚴禁圓角左側粗色條與盒中盒。

## Components

### Buttons
- **Hierarchy:** `8px`–`9px` 圓角。主鈕為 `--v2-accent` 底配 `--v2-accent-ink` 字；次強調鈕為 `--v2-accent-soft` 配 `--v2-accent-ring`；中性鈕透明配 `--v2-border`。文案必寫具體動作（如「啟動模擬盤」「儲存分組設定」），禁寫「是／否」。
- **Ghost & Row Actions:** 圖示鈕套 `.v2-icon-hover`（hover `rgba(255, 255, 255, 0.06)`），`:focus-visible` 為 `1.5px solid var(--v2-accent)`；列表低頻操作（聚焦、編輯、詳情）退至列 hover 或展開抽屜。

### Chips & Segmented Controls
- **Segmented & ModeCapsule:** 全站頁內分頁與卡片分段控制統一採用 `.v2-seg`（`9px`）配 `.v2-seg-btn`（`7px` 選中 `rgba(255, 255, 255, 0.095)`，前導圖示可點亮香檳金），禁用散落 `rounded-full` 圓藥丸分頁。`ModeCapsule` 於交易頁顯示三段環境滑塊（`live` 為緋紅鎖頭態），於研究／看盤／系統頁退化為唯讀作用域徽章。
- **Tab Counters（方案 1 · 靜音降階等寬數字）:** 全站分頁與篩選計數統一使用 `<TabCount>`（`.v2-tab-count`）：去括號、無底塊零盒中盒、獨立等寬 `tabular-nums` 且字級與明度永遠低於標籤一階（選中時仍不搶標籤）；一般數量一律冷灰，僅非零告警／異常亮 `--bad`／`--v2-warn`；告警分頁 `0` 隱藏，資料清單分頁 `0` 降暗保留。
- **Strategy Identity:** 保留 `BotAvatarBadge` 彩色微框圖示（同步曲線色、去亮紫改琥珀金 `#DF9452`），移除頭像角重複綠點，狀態僅保留單一標記。

### Cards / Containers
- **Style:** `[data-leaf-id]`（`--v2-leaf-bg`、`1px solid var(--v2-leaf-border)`、`12px` 圓角、零陰影）。全站總覽卡片統一使用 `<V2CardHeader>`（標準 `h-[44px] px-5`、緊湊 `h-[36px] px-4`、**無硬底線**、主標 `<h3> text-t4 min-w-[4.5em]` 防窄卡蒸發、右鈕統一 `h-[26px] rounded-[9px]`）；多頁籤疊合時 `[data-has-tabs="true"]` 自動折疊重複標題並保留工具列；卡內直接鋪無盒表格與 `rgba(255, 255, 255, 0.055)` 極淡分隔線。跨卡金額遮罩由 `useV2WorkspaceStore.privacyMasked` 全域同步。

### Inputs / Fields
- **Controls:** 輸入框採 `--v2-surface` 底與 `--v2-border-strong` 框（手機 `>= 16px`）。下拉選單統一用 Portal `V2Select`（`z-[130]` 防裁切，`Escape` 不誤關外層彈窗）。開關用 `.v2-switch`（`38×22px`）／`.v2-switch-sm`（`30×17px`），滑桿用 `.v2-slider-track`。

### Navigation
- **Shell Nav:** `V2Sidebar` 常駐「帳戶總覽」與三大分組（交易執行／策略研發／行情看盤共 9 項），選中態為無框 `rgba(255, 255, 255, 0.085)` 配香檳金圖示，`onPointerDown` 瞬切。桌機頂欄含 `ModeCapsule`、`Ctrl+K` 搜尋，以及右上三顆統一 `18px / 1.75` 無框純圖示：總覽版面（`Alt+M`）、設定中心齒輪（`Ctrl+,`）與通知鈴鐺（採 `--bad` `14px` 迷你紅底白字角標配 `1.5px` 純黑切邊，預設僅對致命告警顯示數字、一般警告顯示琥珀微點，可於設定中心「守護與通知」切換為全部系統告警或含市場異動）；手機底欄固定 5 槽（含設定）。

### Financial Visualizations & Overlays
- **SVG Charts (`V2EquityCard`, `V2AllocationCard`):** 首屏零 Recharts 純 SVG。權益卡含資金結構尺、On-Chart 圖層膠囊、防碰撞末端籤與水下回撤副圖；圓環卡透明圓心守「上小標 → 正圓心動態字級主值 → 下 `% · x · $`」，左圓環滑過不閃爍（僅點擊鎖定），右側無盒排行條 hover 聯動聚焦。
- **Overlay Guardrails:** 關鍵風險禁只藏 `V2Tooltip`；可復原移除用 `Toaster` Undo；斷線或逾 `30s` 顯示內嵌警示橫幅；表單 `Modal`／`Drawer` **嚴禁點暗幕關閉**。

## Do's and Don'ts

### Do:
- **Do** 中文字維持無襯線（`--v2-font-sans`），僅純數值、金額、百分比、倍率、時間戳與代碼包進 `<span className="v2-num">` 套 `tabular-nums`。
- **Do** 主列表採欄位嚴格對齊精密表格（表頭僅置頂印一次），一次僅展開單一微亮一階抽屜放實戰執行與風險指標，低頻操作退至 hover 或抽屜。
- **Do** 策略識別保留 `BotAvatarBadge` 彩色微框圖示（同步曲線色、去亮紫改琥珀金 `#DF9452`）並去重複狀態點，`stopped` 項目整列降對比沉靜化。
- **Do** 使用 `v2.css` 變數與 `text-t1`..`text-t5`、`text-display`（過 `npm run check:tokens`），選單用 Portal `V2Select`，手機輸入框 `>= 16px`。
- **Do** 誠實標示帳務邊界：基準／門檻未知顯示 `—`／「基準未知」／「門檻未知」，斷線或逾 `30s` 標舊快照時間，`-0.00` 歸零，有效槓桿排除現貨。

### Don't:
- **Don't** 將 `.v2-num` 或 `font-mono` 套在含中文字的父容器上造成字距鬆散。
- **Don't** 在卡內嵌套帶框小卡（盒中盒 Nested Cards），或在圓角容器單側加粗色條（`border-left`／單側 `inset`）。
- **Don't** 在頭像角疊加雙重狀態綠點、引入亮紫裝飾色，或將紅綠行情色（`--v2-down`／`--v2-up`）混用於系統健康狀態。
- **Don't** 每列重複印欄位表頭、同時展開多列抽屜塞重複靜態文案，或在主區放重複大標題與眉標（Eyebrow）。
- **Don't** 寫任意字級 `text-[..px]`、首屏引 `Recharts`、給 `.v2-drag-ghost` 加 `transform` transition、讓表單彈窗點暗幕誤關，或改舊版 v1 前端。
