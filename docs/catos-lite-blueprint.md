# CatOS Lite 架構藍圖與七條路決策報告（2026-12-02）

> 定位：極簡、無前端、無重型框架包袱的純 Python 執行層（`catos_lite/`），**獨立於未完工的完整版 CatOS UI／研究系統**，專注一件事——將 5 年真實數據實證勝出的四大贏家策略安全跑起來、從本機模擬平滑推進至 OKX 模擬盤與小資金實盤。

---

## 一、答案卡（先看結論）

- **結論**：針對我們剛實證出的四大低頻贏家策略（3 幣精選長駐套利、BTC 日線 TSMOM、9 幣日線 Donchian 集成、10 幣 14D 7 相位跨截面動能），高星開源框架（[Freqtrade](https://github.com/freqtrade/freqtrade) ★57,459、[NautilusTrader](https://github.com/nautechsystems/nautilus_trader) ★31,982、[Hummingbot](https://github.com/hummingbot/hummingbot) ★21,469，2026-12-02 `gh api` 實測）皆不適合作為統一引擎；業界低頻系統交易共識（[pysystemtrade](https://github.com/pst-group/pysystemtrade) ★3,670、RobotWealth）採「**無狀態目標部位對帳器 ＋ 緩衝帶 ＋ 排程喚醒**」。
- **推薦路徑**：採 **「R3 薄轉接層（複用 CatOS 已獨驗的風控／Kill-Switch／OKX 簽名／OmniKeep 手機通知）＋ R6 極簡獨立包 `catos_lite/` ＋（若實盤收租資金 `< 10,000 USD`）R1 搭配 OKX 原生智能套利」**。
  - **為什麼不直接把完整版 CatOS 拿來硬改**：完整版 CatOS 已膨脹至 69 個 Python 模組（1.3 MB）＋ React 前端 ＋ FastAPI ＋ Worker/IPC ＋ 單合約 P8 帳本；為多幣與雙腿去改動整套完整版，工程與回歸成本過高，直接拖慢實盤上線。
  - **為什麼不換成 Freqtrade／Hummingbot／NautilusTrader**：Freqtrade 綁死單筆進出場生命週期、難做 10 幣跨截面權重與雙腿期現；Hummingbot 專攻高頻做市與跨所、拿來跑每日一次調倉維運包袱過重；NautilusTrader 為機構級 Rust 低延遲框架，對日線策略屬過度設計。
- **改判條件**：
  1. 若日後需跨 3 家以上交易所做跨所套利或毫秒級高頻做市 → 改評估 Hummingbot V2 或 NautilusTrader。
  2. 若實盤收租資金已達 `>= 10,000 USD` 且完成 OKX `acctLv=3`（跨幣種保證金）實機驗證 → 收租腿由 OKX 原生智能套利全面切回 `CatOS Lite` 統一控管（享 `Maker-Chase` 省手續費＋統一 Kill-Switch＋30 天慢速負費率安全閥）。
- **需要你拍板的 3 件事（附建議）**：見下文第 5 節。

---

## 二、七條路並排比對（R0～R6）

門檻說明：`G1` 授權相容（MIT／Apache-2.0／GPL/LGPL 個人自用皆過，僅再散布需留意）、`G2` 供應鏈可信（皆為官方原倉且近 30 天活躍）。

| 路徑 | 具體方案 | G1 | G2 | 核心差異化 | 改動落點 | 上游健康 | 長期擁有成本 | 退出成本 | 結論 |
| :---: | --- | :-: | :-: | --- | --- | --- | --- | --- | --- |
| **R0** | 只維持現行單幣 BTC 日線 `core-tsmom-1d` | 過 | 過 | 低（只跑 1/4 策略） | 0 改動 | 本機 | 0 | 0 | **不足**：無法跑收租、9 幣趨勢與跨截面 |
| **R1** | 全靠 OKX 原生機器人（Smart Arbitrage + Signal Bot） | 過 | 過 | 無（平台公用設施） | 僅網頁設定 | OKX 官方 | 極低 | 低 | **部分採用（收租 `<10k USD` 首選）**：但做不了 9 幣波動目標集成與 14D 7 相位跨截面 |
| **R2** | 裝 Freqtrade（★57k）或 Hummingbot（★21k）寫 plugin 策略 | 過 | 過 | 策略邏輯是核心，但被框架綁手 | 須硬繞過單筆交易迴圈或高頻做市架構 | 極活躍 | 中（追大框架升級＋修框架相容） | 中 | **不採用**：低頻日線調倉＋雙腿期現硬套重型框架是反效果 |
| **R3** | **薄轉接層複用 CatOS 已獨驗底座（Kill-Switch／OKX 簽名／OmniKeep 通知）** | 過 | 過 | 金融風控與單一退出保護為核心底線 | 唯讀匯入既有模組，零改動 `catos/` | 本機已獨驗 | 低 | 最低（介面僅 6 個函式） | **採用（與 R6 組合）** |
| **R4** | 修改完整版 CatOS（重構 `journal`/`worker`/`ipc`/`demo_bot` 為多幣＋雙腿） | 過 | 過 | 過早綁定未完工 UI 與複雜 IPC | 動 10+ 核心模組，重驗成本極高 | 本機 | 高 | 高 | **延後**：會被未完工 CatOS 拖慢數週 |
| **R5** | Fork Hummingbot / Freqtrade 精簡 | 過 | 過 | 框架多餘程式碼過多 | 須刪改數萬行 | 上游大改易分叉 | 最高 | 高 | **不採用**（典型 hard fork 陷阱） |
| **R6** | **獨立極簡 `catos_lite/`（約 800 行純 Decimal 無狀態對帳器＋排程）** | 過 | 過 | **高：精準對應 5 年實證 4 大策略＋Maker-Chase＋雙腿瘸腿回滾** | 全新獨立資料夾，零干擾 `catos/` 與 `frontend/` | 本機極簡核心 | 低（單人可全讀懂） | 低（純 JSON/CLI，隨時替換 Broker） | **主推薦（R3 + R6，小資金收租輔以 R1）** |

---

## 三、資金規模分層設計（破解 OKX `acctLv=3` 的 10,000 USD 硬門檻）

依 OKX 官方統一帳戶文件，**跨幣種保證金（`acctLv=3`，讓現貨自動充當永續空單保證金）要求帳戶總淨值 `>= 10,000 USD`**；低於該門檻的帳戶只能開單幣種保證金（`acctLv=2`），在 `acctLv=2` 下自寫程式買現貨無法作為合約保證金（收益腰斬且暴漲會爆合約腿）。因此採實務雙層路線：

| 資金規模 | 資金費收租腿（BTC / DOGE / LINK） | 趨勢與動能腿（BTC TSMOM / 9 幣 Donchian / 10 幣 14D 跨截面） |
| --- | --- | --- |
| **小資金起步（`< 10,000 USD`）** | **OKX 官方內建「智能套利（Smart Arbitrage）」**（50 USDT 起、免 `acctLv=3`、無額外策略費、原生隔離資金 1x 對沖，手動設 BTC／DOGE／LINK 三組） | **獨立子帳戶跑 `CatOS Lite`**（只需 `acctLv=2` 單幣種保證金，全 USDT-M 永續，先跑 **BTC 日線 TSMOM + 9 幣 Donchian 集成**，倉位足再加 **10 幣 14D 7 相位跨截面 Maker-Chase**） |
| **標準資金（`>= 10,000 USD` 或 OKX Demo `acctLv=3` 演練）** | **子帳戶 B（`acctLv=3`）由 `CatOS Lite` 統一跑 3 幣長駐雙腿（Maker-Chase）**，享 95% 資金利用率、統一 Kill-Switch、30 天慢速負費率保護閥與手機日報 | **子帳戶 A（`acctLv=2` 或 `3`）由 `CatOS Lite` 跑趨勢＋跨截面**，雙帳戶共用同一份 `kill-switch.jsonl` |

---

## 四、CatOS Lite 極簡架構（僅 5 支核心檔，零前端、零 IPC、零常駐重服務）

```text
catos_lite/
├── strategies.py   # 純 Decimal 無狀態四大策略計算（與 full_matrix_backtest 零誤差對齊）
├── broker.py       # 極簡 Broker 介面：PaperBroker（本機真實數據無風險演練）+ OkxDemoBroker（授權後接上）+ Live 硬鎖
├── reconciler.py   # 目標部位對帳器：先平/賣後開/買、緩衝帶、Maker-Chase（Post-Only 逾時追單）、UNKNOWN 停機、瘸腿回滾、日損 Soft/Hard 與共用 Kill-Switch
├── runner.py       # 每日 08:01 台北（UTC 00:01）單次喚醒執行 + 帳本/審計日誌（JSONL）+ OmniKeep 手機日報格式
└── cli.py          # 4 個指令：plan（唯讀預覽調倉單）、paper-run（無風險實機演練）、status（查狀態與淨值）、kill（緊急觸發總開關）
```

### 與完整版 CatOS 相同的 5 條金融安全鐵律（一條不縮水）
1. **純 Decimal 帳務**（啟用 `FloatOperation` 硬陷阱，零 float）。
2. **先減倉／平倉、後加倉／開倉**（釋放保證金、合法減倉永不被風控擋下）。
3. **冪等 `clOrdId` + 固定 Tag（`41cb53c54d6dABDE`）+ UNKNOWN 絕不盲重送**（對 OKX `post_only` 跨盤口直轉 `canceled` 亦顯式處理）。
4. **雙重熔斷**：共用 `outputs/controls/kill-switch.jsonl`（代理永不解除）＋ 台北日損 Soft `5%`（禁增倉）／Hard `10%`（市價清倉鎖存），方向性永續持倉由交易所端掛 P6 `10%` 條件停損保底。
5. **Live 硬鎖**：`CatOS Lite` 預設僅允許 `paper` 與已授權的 `demo`；`live` 模式在程式層強制拒絕，須待模擬盤連續驗證達標並取得使用者明確實盤授權後才開放。

---

## 五、推進路線（從今天到正式賺錢，只要 3 步）

- **Phase 0（今天已直接執行並落地）**：建置獨立 `catos_lite/` 套件與完整單元測試，以本機最新 OKX 真實歷史收盤數據跑通 `plan` 與 `paper-run` 全鏈路端到端實測（零修改 `catos/`、零連網、零風險）。
- **Phase 1（OKX Demo 模擬盤實跑 7–14 天）**：在你的 OKX 模擬盤子帳戶接通 `OkxDemoBroker`（支援多幣永續 + `Maker-Chase` Post-Only 掛單逾時追單 + 每日 08:05 台北 OmniKeep 手機日報），實機驗證 9 幣 Donchian 集成、14D 7 相位跨截面與（若開 `acctLv=3`）3 幣雙腿套利。
- **Phase 2（小資金實盤啟動）**：Demo 驗證 0 異常後，依你的投入資金規模決定「小資金（`< 10k USD`：OKX 原生智能套利收租 ＋ `CatOS Lite` 跑永續趨勢/跨截面）」或「標準資金（`>= 10k USD`：`CatOS Lite` 全統一雙子帳戶）」，從小額實盤正式開賺。

### 需要你拍板的 3 個問題
1. **預計投入實盤的資金區間是哪一檔？**（決定收租腿直接走 OKX 原生智能套利，還是自控 `acctLv=3` 雙腿）
   - A：`< 10,000 USD`（推薦先用 OKX 原生 Smart Arbitrage 跑 BTC/DOGE/LINK 收租，同時用 `CatOS Lite` 跑多幣永續趨勢＋跨截面）
   - B：`>= 10,000 USD`（推薦開雙子帳戶，收租與趨勢全部統一由 `CatOS Lite` 控管）
2. **Phase 1（OKX 模擬盤）是否授權開放 `CatOS Lite` 交易 10 檔主流幣永續（BTC/ETH/SOL/XRP/DOGE/ADA/LINK/AVAX/TRX/BNB）與 3 檔現貨（BTC/DOGE/LINK）的 OKX Demo 模擬盤連線？**（沿用你桌面的模擬盤金鑰，或另建一個專用模擬盤子帳戶，不影響現場正在跑的 BTC 日線 Bot）
3. **CatOS Lite 第一波在模擬盤要同時開啟哪幾個核心？**（建議：**全開三核心——3 幣收租 + 9 幣日線 Donchian 集成 + 10 幣 14D 7 相位跨截面（Maker-Chase）**，BTC TSMOM 現場已有 Bot 在跑可先併行對照）
