# CatOS WEAK 模擬盤跟跑閘門制度與首批名單（事前登記版）

- **制度版本**：`2026-12-21-v1`
- **拍板依據**：KAI 決策（2026-12-21 16:46，降低閘門增設中間級 WEAK 模擬盤跟跑觀察＋先救 V2 四核與 Phase 3 Adapter）
- **負責人（Owner）**：`KAI / CatOS Mainline`
- **登記日期**：`2026-12-21`
- **檢視日**：槽位登記日 `+30` 天（期中健康檢核）與 `+60` 天（期滿裁決），由程式在登記時寫入各槽位。原訂 `2027-01-20`／`2027-02-19` 屬於 12-21 登記的舊帳本；重設後從重設日重新起算。
- **執行修訂**：2026-12-22 修正 6 項高嚴重度問題（資料新鮮度、缺資料、報價中斷、登記閘門、K1–K5 與資金費）。制度門檻沒有改；文件互相矛盾或沒定義的地方列在第 7 節，等 KAI 定案。
- **程式強制落點**：[`catos_lite/shadow_follow.py`](../../catos_lite/shadow_follow.py)（`WEAK_GATE_POLICY`、`evaluate_objective_and_kill_criteria`）、[`catos_lite/shadow_gate.py`](../../catos_lite/shadow_gate.py)（黑名單、配額、參數凍結、淘汰後不得復活）、[`catos_lite/shadow_data.py`](../../catos_lite/shadow_data.py)（資料新鮮度與完整性）與 [`catos_lite/folder_adapter.py`](../../catos_lite/folder_adapter.py)
- **安全與執行邊界**：本制度僅限**模擬盤／Paper Shadow 跟跑**（獨立 SQLite `outputs/core-portfolio/shadow_follow.sqlite3`），**不碰真實金鑰、不發實盤單、不中斷現行 OKX Demo 三方向主力（`:8770`＋`CatOS-Portfolio-Daemon`）**；實盤（Live）維持程式層硬鎖。

---

## 1. 三級閘門定義（不再只有「上實盤／淘汰」兩級）

| 閘門層級 | 定義與資格 | 執行環境與動作 | 嚴禁事項 |
| --- | --- | --- | --- |
| **PASS（主線／救援候選）** | 通過《策略研究總吸收報告》五道防敷衍守門規範，且組合或單兵達樣本外與統計顯著門檻（含預註冊固定組合 `PASS_CANDIDATE_NO_PBO`）。 | 進入獨立模擬盤影子 A/B 跟跑，或經使用者核准上 OKX Demo 主組合。 | 不可未經授權解鎖實盤。 |
| **WEAK（新增中間級：模擬盤跟跑觀察）** | 扣費後樣本外期望值嚴格為正、具明確經濟直覺與低相關保護／對沖定位、過 Gate 1 尾部控制與 Gate 5 防前視檢查，但單兵尚未達獨立上線門檻。 | **凍結參數與檔案雜湊**，以小配額（單槽 `<= 5%` NAV）進模擬盤影子跟跑實測 60 天，由系統自動追蹤成本、換手、看點與 Kill Criteria。 | **嚴禁看跟跑結果調參數救 WEAK**；嚴禁超過配額上限。 |
| **FAIL（永久淘汰黑名單）** | 累計 2,855 次試驗中已結案 FAIL 之 16 大策略家族（扣費期望 `<= 0`、無倖存者宇宙崩潰、或延遲即失效）。 | 永久封存於淘汰帳本；程式層 `FAIL_BLACKLIST_TOKENS` 硬拒絕註冊。 | **不得復活重測、不得進 WEAK 跟跑、不得調參再試**。 |

### 1.1 WEAK 進場條件（全部滿足始得入選）

1. **扣費後期望值下限（不可破）**：扣除雙邊手續費、滑價與真實資金費後，淨期望值 `E[r_net] > 0`，且樣本外淨 `Sharpe >= 0.30`。
2. **低相關／對沖價值**：與現行方向三核（`core_tsmom_1d`、`donchian_ens_9`、`xsmom_14d_stagger7`）相關性 `<= 0.30`，或於主三核回撤壓力期呈負相關／對沖作用。
3. **尾部防線齊備（Gate 1）**：凡含空頭或左尾肥尾結構，必須同時具備：① 收盤級停損／退出條件、② 山寨單幣空頭硬上限 `<= 8.0%–10.0%` NAV、③ 大盤或擁擠度濾網；且缺資料時一律回傳 `blocked` 整輪跳過，絕不傳空目標清單給 `reconcile_targets` 誤平倉。
4. **確定性與防偷看（Gate 3 & Gate 5）**：排序平手採純 `Decimal` 確定性次鍵、通過 0 前視偏差檢查，且無偷看保留期調門檻紀錄。
5. **參數凍結**：進跟跑當下鎖定參數與 SHA-256 雜湊，觀察期間零調參。

---

## 2. 跟跑期與資金占比上限（寫死於程式）

| 控制項目 | 硬上限／規格 | 程式常數 |
| --- | --- | --- |
| 單一 WEAK 策略資金占比上限 | `<= 5.0%` NAV | `WEAK_SINGLE_SLOT_MAX_ALLOC_PCT = Decimal("5.0")` |
| 全體 WEAK 策略合計資金上限 | `<= 15.0%` NAV | `WEAK_TOTAL_MAX_ALLOC_PCT = Decimal("15.0")` |
| WEAK 山寨單幣空頭硬上限 | `<= 8.0%` NAV（組合層 `<= 10.0%` NAV） | `WEAK_ALT_SHORT_CAP_PCT = Decimal("8.0")` |
| `probe` 驗證槽合計上限 | `<= 5.0%` NAV（不得變成第二份 WEAK 額度） | `PROBE_TOTAL_MAX_ALLOC_PCT = Decimal("5.0")` |
| `pass_candidate` 獨立帳戶 | `<= 100%`、本金 `<= 10,000 U` | `PASS_CANDIDATE_MAX_EQUITY_USDT` |
| 初始本金 | `<= 占比 × 登記時的 NAV` | `validate_allocation` |
| 最低跟跑觀察期 | `>= 60` 天 **且** 累計獨立有效交易 `>= 30` 筆（取較晚達成者） | `MIN_FOLLOW_DAYS = 60`、`MIN_FOLLOW_TRADES = 30` |
| 檢視節點 | 登記日 `+30` 天期中檢視、`+60` 天期滿裁決 | `FIRST_REVIEW_AFTER_DAYS`、`FINAL_REVIEW_AFTER_DAYS` |

層級跟著策略走：`v2_funding_panic_long`、`crowding_short_only` 只能登記為 `weak`，`v2_4core_carver_idm` 只能是 `pass_candidate`，資料夾策略只能是 `weak` 或 `probe`。

---

## 3. 目標函數（納入換手率與看點，但扣費後期望值下限不可破）

為避免選出「理論 Sharpe 好看但半年沒訊號（無看點）」或「過度換手被真實滑價吃光」的策略，模擬盤跟跑評估採**雙層目標函數**：

1. **硬底線（不可破，優先於所有加權）**：
   - 滿觀察窗後，**扣費（手續費 `5 bps`＋滑價 `2 bps`＋真實資金費）後淨期望值必須嚴格 `> 0`**（`net_ev_per_trade_usdt > 0` 且 `net_return_pct > 0%`）。
   - 一旦跌破此硬底線，綜合分數強制輸出 `"FLOOR_BREACHED"` 並觸發 `K2_NET_EV_BREACH`，**絕不得因換手率低或看點多而豁免**。
2. **綜合排序分數（僅在硬底線成立時生效）**：
   - `Score = 0.50 * NetReturnProxy + 0.25 * DiversificationBonus + 0.15 * EngagementScore - 0.10 * TurnoverPenalty`
   - **換手率（TurnoverPenalty）**：日均單邊換手率目標 `<= 0.35`（`35%/日`）；超出部分線性扣分（`min(1.0, (avg_daily_turnover - 0.35) * 2)`），抑制無效洗單。
   - **看點／活躍度（EngagementScore）**：追蹤每 30 天實質訊號切換／保護腿觸發次數（目標 `>= 2` 次／30 天，滿分 4 次／30 天），確保策略在真實行情中具備可觀測行為與檢驗樣本。

---

## 4. 事前登記淘汰條件（Pre-registered Kill Criteria）

以下五條任一觸發，系統自動將槽位狀態轉為 `killed`、停止開新倉並留存證據，**不得臨場改口徑續命**：

| 代號 | 淘汰條件 | 系統自動動作 |
| --- | --- | --- |
| **K1** | `K1_MDD_BREACH`：跟跑累積最大回撤 `> 1.5x` 事前登記歷史 MDD（無基線者硬上限 `15.0%`） | 自動標 `killed`、鎖定槽位不再調倉 |
| **K2** | `K2_NET_EV_BREACH`：滿 60 天或 `>= 30` 筆有效交易後（與第 2 節的「且」矛盾，見 7.1；程式目前採「且」），扣費後淨報酬 `<= 0%` 或淨期望值 `<= 0` | 自動標 `killed`、輸出 `FLOOR_BREACHED` |
| **K3** | `K3_COST_DRIFT`：累計 `>= 5` 筆交易後實測平均單邊成本 `> 10 bps`（`2x` 回測假設）且淨損益 `<= 0`。實測＝手續費 `5 bps`＋成交當下買賣價差的一半，只有 `live_okx` 調倉量得到 | 自動標 `killed`、標記成本飄移 |
| **K4** | `K4_RISK_OR_INTEGRITY`：調倉後山寨空頭仍穿透上限（之後的價格漂移不算）、資料夾策略的 `strategy.py`／`strategy.json` 與登記時不符或消失、或核准撤銷 | 立刻標 `killed`、停止調倉，部位原樣留存，絕不傳空清單誤平倉 |
| **K5** | `K5_CORR_BREAKDOWN`：對沖／保護腿在現行三核回撤 `>= 5%` 期間，與三核日報酬相關性 `> +0.60`（重疊不足 20 天不評） | 只在 `review_flags` 標記，檢視日裁決下線（失去對沖目的） |

每次 tick 的 `objective.kill_checks` 會寫明每一條是「已評估」還是「未評估」與原因；沒有評估過的條件不得當成通過。

資金費以歸檔的已結算費率逐筆入帳，缺任何一筆就先不入帳、也不調倉（`blocked:funding_unsettled`），補到資料後再算。K 棒不是最新一根、缺任何一檔的 K 線或資金費、即時報價不完整、或價格時間早於帳本，一律 `blocked` 且不動部位。

---

## 5. 晉級條件（WEAK → OKX Demo 主組合小槽 → 實盤候選）

1. **WEAK 晉級至 OKX Demo 主組合小槽（`<= 5%` NAV）**：
   - 完成 60 天且累計有效交易 `>= 30` 筆，K1–K5 **0 條觸發**；
   - 扣費後樣本外淨 `Sharpe >= 0.50`、淨期望值 `> 0`、最大回撤 `<= 1.2x` 歷史 MDD 基線；
   - 與現行三核合併回算後，達成「組合 Sharpe 增量 `>= +0.05`」或「組合 MDD 降幅 `>= 1.0%`」至少一項；
   - 經使用者檢視期滿報告後核准掛載。
2. **晉級實盤（Live）**：
   - 本制度不自動授予實盤權限。實盤維持程式層硬鎖，須完成 B2 實盤帳務驗收並由使用者另行明確授權。

---

## 6. 首批跟跑名單（2026-12-21 登記，嚴禁 FAIL 入選）

### 6.1 WEAK 首批名單（合計 `10.0%` NAV `<= 15.0%` 上限）

| 槽位 ID | 來源與審計定性 | 配額上限 | 歷史 MDD 基線 / K1 紅線 | 凍結參數與紅線 | 檢視日 |
| --- | --- | --- | --- | --- | --- |
| `v2_funding_panic_long` | **WEAK #1**（V2 恐慌負費率保護腿；12-08 5 年實證 Sh `0.693`、MDD `12.54%`、PBO `0.30`、與三核低相關） | `5.0%` NAV | `12.54%` / `18.81%` | `lookback=60`, `z_entry=1.75`, `z_exit=0.40`, `max_hold=7d`, `mode=panic_long`（只做負費恐慌多單，零調參） | 登記日 `+30` / `+60` 天 |
| `crowding_short_only` | **WEAK #2**（擁擠度純空頭對沖腿；12-16 1A 補驗 1 完賽結案 WEAK，59 試，降級為對沖衛星候選） | `5.0%` NAV | `12.00%` / `18.00%` | `top_short_k=2`, `min_daily_funding=3 bps`, 山寨單幣空頭硬上限 `<= 8.0%` NAV，缺資料 `blocked` 整輪跳過，絕不引用過時 `1.55` Sharpe | 登記日 `+30` / `+60` 天 |

### 6.2 救援主線對照與 Phase 3 Adapter 實證槽

| 槽位 ID | 層級 | 目的與說明 | 檢視日 |
| --- | --- | --- | --- |
| `v2_4core_carver_idm` | `pass_candidate` | **V2 四核救援影子對照帳戶**（TSMOM＋Carver EWMAC＋FIP 1D＋恐慌負費保護腿；獨立 `10,000 U` 模擬盤 A/B 對照現行三核；12-08 實證 Sh `1.434`、MDD `11.61%`、K1 紅線 `17.42%`） | 登記日 `+30` / `+60` 天 |
| `folder:example-sma-cross@4h` | `probe` | **Phase 3 Adapter 4H 最小插槽驗證槽**（驗證資料夾策略 `strategies/example-sma-cross/` 在 4H 週期、raw-bytes SHA-256 鎖定、虛擬子帳本 `opened_at_ms` 透傳與組合風控下穩定運行；非投資推薦） | 隨 Phase 3 演進檢視 |

### 6.3 明確排除之 FAIL 黑名單（永久禁入）

以下 2,855 次審計已 FAIL 結案之策略家族**永久禁止進入 WEAK 跟跑與參數復活**：
- `LIQ`（4H 實證 MCPT `p=0.787/0.816` FAIL）與 `IBS`（1D/4H 均負 Sharpe FAIL）
- 1H 突破 `top3-s1` / `top3-s2`（CSCV PBO `0.77`、空頭腿負貢獻 FAIL）
- `VB_MA5_HiRange`（12-16 補驗 3A FAIL）與 24h 大跌買籃子 `H1`（12-16 補驗 3B FAIL）
- 下架公告做空（12-16 補驗 2 FAIL 永久結案）與上新幣做空（樣本枯竭降級淘汰）
- 社群 KOL 蒸餾策略（5 頻道 0 PASS FAIL）

---

## 7. 待 KAI 定案（程式目前採不會提早判死的解讀）

1. **K2 觀察窗「且／或」**：第 1、2、5 節寫 60 天「且」30 筆，第 4 節 K2 寫「或」。程式採「且」。
2. **「獨立有效交易」怎麼算**：文件沒有定義。程式算一次完整進出場（平倉或反手）為 1 筆，同方向調倉不算。用真實歸檔重播最近三段 60 天：恐慌多單 25／5／16 筆、擁擠空頭 0／13／0 筆、V2 四核 47／28／36 筆。也就是採「且」時，兩個 WEAK 槽在第 60 天很可能都還不能裁決。
3. **期滿仍不足 30 筆**：文件沒有寫要延長、淘汰還是人工裁決。程式維持 `watching`，不自動處置。
4. **K5 是否自動淘汰**：第 4 節開頭說任一觸發就轉 `killed`，K5 那列寫「檢視日裁決下線」。程式只標記，不自動淘汰。重疊天數下限 20 天也是程式暫定。

「天」的算法：首次有效 K 棒為第 0 天，之後每個資料完整、有新收盤 K 棒的 UTC 日算 1 天；中斷的日子不算。

---

## 8. 重設影子帳本（合併後另外執行）

舊帳本沒有資金費、獨立交易數與價格時間，修正後的程式會拒絕續算（`blocked:legacy_ledger_requires_reset`），也不會改動它。停服務、啟動服務、登記槽位都要先取得使用者同意（`AGENTS.md`「先問再做」）。

1. 確認沒有其他程序在 tick，停掉 `:8770` 的 CatOS 服務（要重啟才會載入新程式）。
2. 備份：用 SQLite 線上備份把 `outputs/core-portfolio/shadow_follow.sqlite3` 存成 `shadow_follow.legacy-<日期>.sqlite3`，對備份跑 `PRAGMA integrity_check`，並核對三張表的筆數與原檔一致。
3. 把原檔連同 `-wal`、`-shm` 改名移到備份旁，不刪除。
4. 更新歸檔到最新收盤：`tools/fetch_okx_multi_research.py`（整包重抓 5 年，10 檔約 1,800 次請求；`--days` 不可縮短，否則歷史會被截短）。
5. 啟動服務，以當時實際 NAV 呼叫 `POST /api/portfolio/shadow-follow/bootstrap`，確認 4 個槽位、`legacy_slots_requiring_reset` 為空、檢視日為當天 `+30`／`+60`。
6. 執行第一次 tick，四個槽位都要是 `ok`；任何 `blocked:` 先處理資料再重試。
7. 之後每個 UTC 日收盤後都要「先更新歸檔、再 tick」。目前沒有排程會做這件事，沒做的日子不計入 60 天。
