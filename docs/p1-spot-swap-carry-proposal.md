# P1 設計提案：層級 2 單幣現貨＋永續對沖執行層（BTC 資金費套利與雙核心 P6 落地）

- 日期：2026-12-02（台北）
- 狀態：待使用者審閱與拍板（**未動工、未連線 OKX、未改寫 INVARIANTS**）
- 實證依據：[docs/reports/2026-12-02-開箱核心策略五大引擎實證研究報告.md](reports/2026-12-02-開箱核心策略五大引擎實證研究報告.md)（commit `a797dff9`）

---

## 一、需要你拍板的 5 個關鍵決策（附建議）

1. **帳戶隔離與保證金模式（建議：選 A）**
   - **A（建議）**：為套利 Bot 使用獨立的 OKX 模擬盤子帳戶，並由你在 OKX 網頁手動切為 **`acctLv=3`（跨幣種保證金 / Multi-Currency Margin）**。現貨 BTC 自動作統一保證金（OKX 折算率約 0.98）抵禦永續空單上漲浮虧，資金利用率達 90%–95%，且與 P0 `core-tsmom-1d` 子帳戶天然硬隔離（零 Virtual Lots、互不視為陌生部位）。
   - **B（不建議）**：沿用現行 `acctLv=2`（單幣種保證金）。BTC 現貨無法作為 USDT-SWAP 保證金，最多只能買 50% 現貨、留 50% USDT 扛空單，收益腰斬且 BTC 漲逾 85% 時合約腿仍會爆倉。
2. **架構邊界與持久化（建議：選 R4 專用配對執行層）**
   - 採 **R4（專用配對執行層 `catos/pair_carry_bot.py` + 獨立 SQLite 帳本 `pair_state.sqlite3`）**，完全不修改現行單合約 `journal.py`（維持 schema 7 零遷移、1036+ 單合約測試零回歸風險），共用 `kill_switch.py`、`AccountGuard`、`demo_bot_liveness.py` 與 OmniKeep 告警。
3. **INVARIANTS 三條底線修訂（動工前須你核准）**
   - **產品範圍**：現行「僅 USDT-M SWAP、`cross`＋`net_mode`」增補例外：配對套利 Bot（`spot-swap-carry`）限於專用 `acctLv=3` 子帳戶，允許成對操作同一標的之現貨腿（`BTC-USDT`，`tdMode="cash"`）與永續空單（`BTC-USDT-SWAP`，`tdMode="cross"`, `net_mode`）。
   - **曝險規則**：單合約方向型 Bot 維持單幣 `0.50x` 權益上限不變；配對套利 Bot 改採雙尺——**淨方向 Delta 曝險上限 `<= 0.05x` 權益**、**雙腿總名目（Gross）上限 `<= 1.90x` 權益（約 0.95x 現貨 + 0.95x 永續空單，留 5% 緩衝）**；帳戶級日損 Soft `5%`／Hard `10%` 與 Kill-Switch 鎖存維持不變。
   - **固定 Tag**：延伸至所有 OKX `SPOT` 與 `SWAP` 委託皆由執行層強制注入 `"tag": "41cb53c54d6dABDE"`。
4. **退場開關策略（建議：長駐＋慢速安全閥）**
   - 依 5 年實證，7 天高頻負費率開關（`E2b`）在 Taker 7 bps 下反而因換手手續費多虧 6.6 個百分點。建議預設**長駐收租**，僅設兩道慢速安全閥（預設可調）：① 連續 30 天累計已結算資金費率 `<= -0.50%` 時自動平雙腿退回 USDT；② 永續對現貨基差（`(swap_mark - spot_px) / spot_px`）極端異常（例如 `> +5%` 或 `< -5%`）時停止加倉並告警（觸發日損 Soft/Hard 則依既有風控熔斷清倉）。
5. **階段 0 模擬盤探針授權（建議：授權）**
   - 動工實作前，授權在你的獨立 `acctLv=3` 模擬盤子帳戶執行一次「唯讀規格查詢 + 最小單位（0.01 張 = 0.01 BTC 等值）開平配對試單」探針（比照 M1 的 `demo first-order`），將下文標註為「待驗證」的 OKX 實機欄位（現貨手續費扣幣種、`tgtCcy="base_ccy"`、`disEq`、`liab`、`mgnRatio`）全部實測驗證，確認後再進入核心實作與獨立驗收。Live 仍完全未授權。

---

## 二、為什麼優先做 P1（一手數據依據）

根據 [2026-12-02 開箱核心策略五大引擎實證研究報告](reports/2026-12-02-開箱核心策略五大引擎實證研究報告.md)（OKX 4H 真實 K 線＋97.5% 真實歷史資金費率＋OKX 0.98 抵押折算與 `0.000096/日` 借息）：

| 組合／引擎 | 期間 | 總報酬 | CAGR | 最大回撤 | Sharpe | Calmar | 正報酬月 | 逐年報酬（2023 / 2024 / 2025 / 2026） |
| --- | --- | ---: | ---: | ---: | ---: | ---: | :---: | --- |
| `E1a` BTC `tsmom-multi`（P0 對應 `core-tsmom-1d`） | 2023–2026 | +69.28%（45%上限整數張 +46.71%） | +14.38%（+10.29%） | 17.27%（12.95%） | 0.844（0.807） | 0.833（0.795） | 25/48 | 4 年全正（2026 暴跌 -30.4% 仍正） |
| **`E2a` BTC 長駐資金費套利（P1 目標）** | 2022-04–2026-12（4.67 年） | **+29.91%**（4 年 +28.51%） | **+5.76%**（4 年 +6.61%） | **0.46%**（4 年 0.17%） | **8.108**（4 年 9.468） | **37.955**（4 年） | **53/57（93.0%）** | **5 年全正**（2022 熊市 +1.15%、2024 +12.3%） |
| **`P6` 極簡 BTC 雙核心（50% P0 + 50% P1）** | 2023–2026 | **+48.89%** | **+10.69%** | **8.95%** | **1.089** | **1.195** | — | **+11.6 / +19.0 / +7.3 / +4.5（4 年全正）** |

- **正交分散效果**：`E2a` 與 `E1a` 的日報酬相關係數僅 **`-0.014`**，拼成 `P6` 後最大回撤直接砍半至 **`8.95%`**，最差單月壓至 `-4.43%`，是 CatOS 最短工程路徑、最穩健的「開箱穩定獲利核心」。

---

## 三、業界一手模式拆解與七條路比對（R0～R6）

### 3.1 高星開源與交易所一手架構模式

1. **Hummingbot Strategy V2（`v2_funding_rate_arb.py` / `PositionExecutor`）**：
   - 把雙腿建倉／平倉封裝為具冪等 `clOrdId` 的狀態機，嚴防網路逾時後重試造成雙重下單（對應 Hummingbot GitHub 實戰 issue：`MarketOrderFailureEvent` 後毫秒級補到 `OrderFilledEvent`）。這與 CatOS 既有的「UNKNOWN 不盲重送，必先查詢終態」原則完全契合。
2. **OKX Unified Account v5（`acctLv=3` Multi-Currency Margin）**：
   - 依 OKX 官方 API 文件：`acctLv=1` 僅現貨不可做永續；`acctLv=2`（單幣種保證金，目前模擬盤狀態）下 BTC 現貨不可充當 USDT-SWAP 保證金；`acctLv=3`（跨幣種保證金）下 `GET /api/v5/account/balance` 回傳全帳戶 `totalEq`、`adjEq`、`mgnRatio` 與各幣種 `details[].{ccy, eq, cashBal, disEq, liab}`，BTC 現貨依梯度折算率計入 `adjEq` 自動抵禦空單上漲浮虧。
   - 單腿現貨下單 `POST /api/v5/trade/order` 採 `instId="BTC-USDT"`、`tdMode="cash"`、`ordType="market"`、`tgtCcy="base_ccy"`（以 BTC 精確數量對齊 SWAP `0.01 BTC/張`）。
3. **實盤核心微結構陷阱（Cash-and-Carry 業界鐵律）**：
   - **現貨手續費扣 Base 幣（BTC）造成 Delta 漂移**：OKX 買現貨時預設從買到的 BTC 扣除手續費（例如買 0.05 BTC 扣 0.1% 手續費只剩 0.04995 BTC，空 5 張 = 0.0500 BTC 會留微幅淨空）。解方：買單向上補償預估手續費，且以「現貨成交後實際到手 `net_btc`」決定空單張數 `floor(net_btc / 0.01)`。
   - **瘸腿風險（Legging Risk）**：無跨市場原子交易，必須嚴格規定開平倉順序與失敗回滾狀態機。
   - **待驗證清單（無實測前不寫成既定事實）**：
     - `[待驗證]` OKX Demo 模擬盤網頁是否開放切換至 `acctLv=3` 及實際 `BTC` 折算率；
     - `[待驗證]` `acctLv=3` 下 `BTC-USDT` 市價買單帶 `tdMode="cash"`、`tgtCcy="base_ccy"`、`tag="41cb53c54d6dABDE"` 時，OKX 是否回傳完整 `tag`、`feeCcy`（是否固定為 `"BTC"`）與 `accFillSz`；
     - `[待驗證]` `acctLv=3` 持倉時 `GET /api/v5/account/balance`（不帶 `ccy`）的 `mgnRatio` 是在頂層還是 `details[]`，以及 `liab`（空單浮虧借 USDT）的精確欄位與自動還款行為。

### 3.2 七條路並排比對

| 路徑 | 做法 | 核心優缺點 | 結論 |
| :---: | --- | --- | --- |
| **R0** | 不做套利，只跑單合約趨勢（P0） | 零改動，但單跑趨勢 MDD 13–17%、震盪年體驗偏弱 | 僅作過渡（P0），不足以達「開箱穩健」 |
| **R1** | 叫使用者另裝 Hummingbot 獨立跑套利 | 割裂 CatOS 帳本、Kill-Switch、Guardian 告警與 UI | 不採用 |
| **R2** | 依賴 OKX 網頁內建套利機器人 | 脫離 CatOS 風控與審計，無法與 `core-tsmom-1d` 統一 Kill 與聚合 | 不採用 |
| **R3** | 現行單合約架構開兩隻獨立 Bot 硬湊 | 無跨腿協調與瘸腿回滾，任一腿斷線直接變裸單爆倉 | 嚴禁（金融風險過高） |
| **R4** | **專用配對執行層（獨立 `acctLv=3` 子帳戶 + `pair_carry_bot` 共用 Kill/Guard/Guardian）** | **不碰 Virtual Lots、不動 schema 7 既有單合約帳本、安全邊界清晰、可直接與 P0 拼成 `P6` 雙核** | **推薦採用** |
| **R5** | 重寫 `journal`/`ipc`/`worker`/`risk` 為通用 N 合約引擎 | 改動超過 6,000 行金流核心、回歸與獨驗成本極高、違背最小可行邊界 | 延後（無當前需求） |
| **R6** | 另開獨立新 repo 寫套利程式 | 無法與 CatOS 共用核准鏈、Kill-Switch、Guardian 與前端介面 | 不採用 |

---

## 四、R4 架構與安全設計細節

### 4.1 模組邊界（零破壞既有單合約核心）

- **複用不動既有行為的模組**：`catos/kill_switch.py`（共用總開關，一鍵同步停 P0 與 P1）、`catos/demo_bot_liveness.py`（心跳與存活監看）、`tools/demo_bot_guardian.py` + `tools/demo_bot_notify.py`（擴充支援監看 `outputs/okx-demo-pair-bot/` 發手機告警）。
- **最小擴充 `catos/okx_demo.py`**（既有 SWAP 路徑 0 變動）：
  - 新增 `SPOT` 白名單正則 `_SPOT_INST = re.compile(r"BTC-USDT\Z")`（首期僅限 `BTC-USDT`）；
  - 新增唯讀白名單端點 `GET /api/v5/public/funding-rate`；
  - 新增 `spot_instrument("BTC-USDT")`、`spot_ticker("BTC-USDT")`、`funding_rate("BTC-USDT-SWAP")`、`multi_ccy_account_snapshot()`（讀全帳戶 `totalEq`、`adjEq`、`mgnRatio`、`USDT` 與 `BTC` 的 `eq`/`cashBal`/`availBal`/`liab`）；
  - 新增 `place_spot_market_order(inst_id, side, base_qty, cl_ord_id)`：強制 `tdMode="cash"`、`ordType="market"`、`tgtCcy="base_ccy"`、固定 `tag="41cb53c54d6dABDE"`，並嚴禁使用 `tdMode="cross"` 借幣買現貨（防意外開槓桿）。
- **新增專用模組**：
  - `catos/pair_carry_journal.py`：專用 SQLite WAL 帳本（`pair_state.sqlite3`，schema v1），記錄配對狀態機（`FLAT` / `OPENING_SPOT` / `OPENING_SWAP` / `HEDGED` / `CLOSING_SWAP` / `CLOSING_SPOT` / `LEGGED_RECOVERY` / `HALTED`）、兩腿 `clOrdId` 與成交明細、每期資金費觀察、台北日基準與 Soft/Hard 鎖存。
  - `catos/pair_carry_bot.py`：配對套利 Bot 主迴圈（每分鐘巡檢保證金率／Delta 偏離／陌生部位／Kill-Switch，每 8 小時資金費結算前與收盤紀錄資金費收益與檢查 30 日慢速負費率保護閥）。
  - 部署設定檔：`catos/deployment_profiles/core-carry-btc-5k.json`（沿用 `strategy_approvals.py` 使用者本人終端機輸入 sha256 核准，代理不得代核准）。

### 4.2 瘸腿處理（Legging State Machine）與對沖精確度

```
FLAT
  │ (使用者啟動 + 帳戶潔淨檢查通過 + 30D 累積費率正常)
  ▼
OPENING_SPOT  ──[送 BTC-USDT 市價買單, 補償預估手續費]──► 查單至終態
  │                                                         ├─ REJECTED/CANCELED(0成交) ─► FLAT（安全停止）
  │                                                         └─ UNKNOWN(逾時) ────────────► HALTED（不重送，告警）
  ▼ (已得實際淨 BTC 數量 net_btc，算 swap_sz = floor(net_btc / 0.01))
OPENING_SWAP  ──[送 BTC-USDT-SWAP 市價賣單 swap_sz 張]──► 查單至終態
  │                                                         ├─ FILLED 且 delta <= 0.05x ──► HEDGED
  │                                                         └─ REJECTED/PARTIAL/失敗 ─────► LEGGED_RECOVERY
  ▼
LEGGED_RECOVERY（自動縮回安全態，嚴禁裸奔）
  ├─ 策略 1（優先）：若仍可下單，針對未對沖餘量補送一次等值 SWAP 空單（限 1 次，帶冪等 clOrdId）
  ├─ 策略 2（退路）：若空單仍被拒，立即送 BTC-USDT 市價賣單賣回多餘現貨（qty <= 實際可用 BTC）
  └─ 若回滾後 |delta_notional / equity| > 0.05 或有 UNKNOWN 委託 ─► 立即鎖存 HALTED + 發送緊急手機告警
```

- **Kill-Switch / Hard 日損清倉順序**：
  1. 鎖存 `FLAT`（同步寫入共用 `kill-switch.jsonl`）。
  2. 先送 `BTC-USDT-SWAP` 市價買單（`reduceOnly=true`、帶 `expTime` 防逾時重複）平空至 `0`。
  3. 確認 SWAP 部位歸 `0` 後，立即送 `BTC-USDT` 市價賣單（數量 = `min(帳本記錄持倉, OKX BTC availBal)` 向下對齊 `lotSz`，嚴禁賣超借 BTC）。
  4. 驗收條件：SWAP 部位 `== 0` 且 殘餘現貨 BTC 市值 `< 5 USDT`（最小下單粉塵容差）；任一步驟未完成回傳退出碼 `2` 並發緊急告警。

### 4.3 風險防護五道防線

1. **帳戶潔淨與陌生部位拒絕**：啟動與每分鐘巡檢確認帳戶內除 `BTC-USDT-SWAP` 空單與 `BTC` 現貨外，無其他合約部位、無其他現貨倉位、無陌生掛單或條件單。
2. **Delta 偏離硬閘**：`|spot_btc - swap_short_btc| * mark / total_eq > 5%` 立即進入告警／停止加倉；大於 `10%` 觸發停機告警。
3. **保證金率保護**：`mgnRatio < 3.0`（300%）阻擋加倉並告警；`< 1.8` 觸發緊急縮倉／平雙腿保護（在 `acctLv=3` 下 0.95x 雙腿滿倉正常 `mgnRatio` 遠高於 10 倍，掉到 3 倍代表極端基差暴衝或抵押折算率異動）。
4. **保底保護差異說明（誠實揭露）**：配對套利**不對單腿掛 P6 10% 條件停損單**（單邊止損會瞬間破壞對沖、把套利變成裸單方向曝險！）；改由「`acctLv=3` 跨幣種對沖抵押 + `mgnRatio` 分級保護 + 雙腿同步清倉 + Guardian 5 分鐘離線告警」取代。
5. **慢速負費率停損閥**：追蹤已結算資金費率（30 天滑動總和 `<= -0.50%` 自動平雙腿退回 USDT 並停機通知），兼顧長駐低手續費優勢與長期深熊防出血。

### 4.4 雙核心開箱套餐 `P6` 的落地形態（零 Virtual Lots）

| 子帳戶 | OKX 模式 | 運行 Bot | 資金配比 | 角色與相關係數 |
| --- | --- | --- | :---: | --- |
| **子帳戶 A** | `acctLv=2` 或 `3`（`net_mode`） | P0 `core-tsmom-1d`（`BTC-USDT-SWAP` 1D） | 50% | 全週期趨勢獲利引擎（多／空，4 年 `+46.7%`） |
| **子帳戶 B** | `acctLv=3`（跨幣種，`net_mode`） | P1 `core-carry-btc`（`BTC-USDT` 現貨 + `BTC-USDT-SWAP` 空單） | 50% | 低回撤收租底倉（月勝率 93%，與趨勢相關性 `-0.014`） |

- 兩隻 Bot 各自擁有獨立的 `AccountGuard` 鎖與日損基準，**共用同一份 `outputs/controls/kill-switch.jsonl`**（一鍵 Kill 同步清倉雙帳戶），前端總覽直接彙整呈現雙核淨值與回撤。

---

## 五、分期交付與獨立驗收計畫

| 階段 | 內容 | 驗證與獨立驗收要求 |
| :---: | --- | --- |
| **M2-0（探針）** | 在獨立 `acctLv=3` 模擬盤子帳戶實測唯讀 `balance`/`funding-rate` 與最小單位（0.01 BTC）現貨買入＋永續空單開平循環，記錄真實 payload 至 `reports/` | 消除本文所有 `[待驗證]` 項目；無誤才進入 M2-1 |
| **M2-1（核心與測試）** | 實作 `okx_demo.py` 現貨擴充、`pair_carry_journal.py`、`pair_carry_bot.py`、假 OKX 完整瘸腿／部分成交／UNKNOWN／Kill／Hard／重啟接續單元與整合測試 | 屬帳務、風控與執行路徑，**強制跨家獨立驗收（Opus xhigh）** |
| **M2-2（實跑與整合）** | 使用者 CLI 核准並於模擬盤小倉實跑、接通 Guardian 告警與前端 `/demo-bot` 雙核檢視 | 真機 0 錯、全套前後端測試與整合測試全綠 |

---

## 六、與 P2（層級 1 一帳戶多幣獨立 Bot）的銜接

P1 完工落地 `P6` 極簡雙核心後，下一階段 **P2（層級 1 一帳戶多幣獨立 Bot）** 可直接複用現有 `catos/journal.py`（`ownership` 原生支援 `(inst_id PRIMARY KEY, bot_id UNIQUE)` 多組 1 對 1 獨佔，仍零需 Virtual Lots），僅將 `demo_bot.py` 單一迴圈擴充為多合約排程器＋放寬 `AUTHORIZED_INSTRUMENTS` 白名單，即可在子帳戶 A 內解鎖 9 幣 `Donchian` 集成與 9 幣 `TSMOM`，升級至 **`P7` 三核穩健旗艦套餐**（4 年 MDD 僅 `5.07%`、Sharpe `1.330`、Calmar `1.679`）。
