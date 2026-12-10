# CatOS 12-18 解凍後架構演進路線圖（Phase 2 / Phase 3 / Backlog）

- **制定日期**：2026-12-10（使用者拍板定案）
- **適用時機**：**2026-12-18 模擬盤 14 天觀察期收口解凍後**，分獨立 PR 逐包實作與跨家獨立驗收；12-18 前絕不觸動 `main` 與 `:8770`。
- **前導收斂**：Phase 1 低風險收斂（P0-1、P2-1、P2-2、P2-4、P2-5、`strategies/README.md` 與 `reporting.py` 最高觀測槓桿診斷）已於隔離 Draft PR（`fix/audit-phase1-low-risk-20261210`）完成，待 12-18 後併入。

---

## Phase 2：核心效能優化與多幣定倉擴充（須跨家獨立驗收）

涉及 `AGENTS.md` 獨立驗收核心（`strategy_registry`、`worker`、`ipc`、`strategy_approvals`、`research_catalog`、`demo_bot`），須由未參與實作的模型完成跨家獨立驗收後始得合併。

### 2.1 P1-1：消除 `local_sim_replay`／`Worker` 每根 K 線 25 次 `ast.parse` 瓶頸
- **實碼根因**（2026-12-10 實查）：
  - 每推進 1 根 K 線呼叫 5 次 `strategy_registry.resolve_deployment()`（`local_sim_replay.py:336`、`worker.py:59`、`worker.py:72` 經 `ipc.parse_result`→`WorkerConfig.from_wire`、`worker.py:73`、`worker_host.py:165`）。
  - 單次 `resolve_deployment()` 內部又觸發 5 次 `strategy_folder.load()`（`bot_strategy()`、`bot.research`、`load_strategy_manifest()`、`validate_profile()` 內的 `bot_strategy()` 與 `bot.research`），合計每根 K 線 **25 次 `ast.parse` + 50 次讀檔 + 5 次整條 `approvals.jsonl` 雜湊鏈全掃描**。
- **設計規格（零安全妥協）**：
  1. 消除 `resolve_deployment()` 單次呼叫內對同一策略的重複讀檔與驗證（將已載入的 `spec` 直接傳遞）。
  2. 利用 SHA-256 碰撞不可行性：策略於核准時已完整通過 AST／JSON 結構驗證，執行期只須對磁碟原始 bytes 計算一次 `sha256` 比對 `record["source_sha256"]` 與 `record["manifest_sha256"]`；只要位元組雜湊一致即跳過重複 `ast.parse()` 與 `ast.walk()`。**100% 維持「改動任何 1 byte 下一根立刻 fail-closed 停機」的 P1 不變量**。
  3. 評估 `approvals.jsonl` 於同一 `WorkerHost` `generation` 內的 stat（mtime/size/inode）＋原 bytes 雜湊快取，確保任何新增撤銷紀錄在下一根立即生效。
- **驗收條件**：
  - 400 根 1H `local_sim_replay` 耗時自 ~70s 壓至 `<= 5s`（`>= 15x` 加速）。
  - 紅隊測項：運行中竄改 `strategy.py` 或 `strategy.json` 任意 1 byte、或於 `approvals.jsonl` 追加 `revoke`，下一根 K 線必 fail-closed 停機。

### 2.2 P1-3 前半：暴露 `ContractSpec.base_per_contract` 與統一放寬 `quantity` 上限
- **暴露合約乘數**：
  - 讓 `strategies/<id>/` 資料夾策略可在不浪費 8 個參數名額（免硬填 `contract_milli`）的前提下讀取唯讀 `ContractSpec.base_per_contract`（優先方案：於引擎實例化後或 `Strategy` 基底類別提供唯讀 `contract_spec` 屬性，並於 `strategy_folder.check()` 與 `local_sim_replay`／`demo_bot` 一致注入；不破壞現有 `Strategy.__init__(quantity=..., **params)` 簽章）。
- **統一放寬 `quantity` 上限至 `1,000,000`**：
  - 同步放寬三處硬上限（避免遺漏）：
    1. `catos/strategy_approvals.py:177`（`Decimal("1000")` → `Decimal("1000000")`）
    2. `catos/research_catalog.py:425-426` 與 `792-793`（研究回測與 check 請求上限）
    3. 前端 `frontend/cat-os-vite/src/components/catos/demo-deploy-drawer.tsx:321`（同步調整上限輸入夾擠）
  - 實際風險仍由 `Supervisor` 的 `risk.Limits`（單幣 0.50x）與保證金模型硬擋。
- **單幣沙盒過渡白名單**：
  - `catos/demo_bot.py:98` 的 `AUTHORIZED_INSTRUMENTS` 可順手放寬至 2026-12-02 已授權的 10 檔 `USDT-SWAP`（`BTC, ETH, SOL, XRP, DOGE, ADA, LINK, AVAX, BNB, TRX`），僅供獨立子帳戶單策略隔離沙盒過渡使用，不作為長期多策略主力。

---

## Phase 3：P1-4 長期統一入口（資料夾策略 Adapter 接入 `catos_lite/`）

**原則**：不深改舊單幣 `demo_bot.py`，將「已核准 `strategies/<id>/` 資料夾策略」透過 Adapter 納入 `catos_lite/` 多策略組合引擎，共享單一 OKX 帳戶的淨額合併執行、虛擬拆帳與全倉風控（`3.0x` 總槓桿／單幣 `20–25%` 淨曝險上限／雙向壓測）。

### 3.1 核心架構轉譯設計要點

| 維度 | `catos_lite/` 現況 | `strategies/` 資料夾策略契約 | Adapter 轉譯與保護設計 |
| :--- | :--- | :--- | :--- |
| **排程時鐘** | 固定每日 `08:05`（台北）觸發日線調倉（`DAILY_RUN_HM = (8, 5)`） | 支援 `1H`（`3_600_000 ms`）與 `4H`（`14_400_000 ms`）整點收盤 | 擴充排程器支援按策略實例註冊之週期分組觸發（例如每整點 `:01` 僅驅動該整點已收盤之 `1H`/`4H` 實例，並沿用單一寫入者鎖避免與 `08:05` 日線調倉併發衝突）。 |
| **K 線供給** | `DailyBar`（由 4H／1D 聚合） | `catos.research.Candle`（最近 `lookback <= 512` 根已收盤同週期 K 線） | 由 `catos_lite` 市場資料層統一抓取已收盤 `1H`/`4H` 序列，做連續性與未收盤過濾後餵入獨立 `Worker` 子行程或無狀態實例重播預熱。 |
| **狀態與介面轉譯** | `DailyBar -> TargetAllocation`（按配額比例給各幣目標名目／方向） | `on_bar(candle, account: AccountView) -> Decimal \| None`（回傳目標合約張數） | **Virtual `AccountView` 建構**：從 `catos_lite` 虛擬拆帳帳本抽取「該實例專屬虛擬權益、虛擬持倉張數、虛擬持倉均價、未實現損益與建倉時間戳 `opened_at_ms`」組裝成唯讀視圖餵入策略。<br>**回傳值轉譯**：將策略回傳之目標張數（`None` 表示維持該實例既有虛擬目標、`0` 表示平倉）乘以 `base_per_contract * mark_price / instance_equity` 轉為 `TargetAllocation`，送入 `catos_lite/risk.py` 與 `reconciler.py` 做跨策略淨額對沖。 |
| **安全與核准不變量** | 內建策略清單 | 雜湊鏈 `approvals.jsonl` 綁定 `source_sha256`、`manifest_sha256` 與參數 | Adapter 每次喚醒前必驗 `resolve_deployment()`（沿用 Phase 2 的 raw-bytes SHA-256 核對）；策略檔變動或遭撤銷時該實例立即轉為 `paused`／停止下單（不誤傳空清單給 `reconcile_targets`，防誤平其他策略倉位）。 |
| **重啟恢復** | 讀 SQLite 虛擬拆帳與實盤對帳 | 僅用最近 `lookback` 根重建指標，不依賴記憶體狀態 | 只允許 `bot_eligible == True` 且經使用者核准之資料夾策略掛載；每次重啟以最後 `lookback` 根收盤 K 線重餵重建。 |

### 3.2 設計鐵律：由虛擬子帳本維護並透傳 `opened_at_ms`，嚴禁均價反推

- **實戰教訓（2026-12-10 實證）**：外部策略 `top3-s2-bb-breakout-1h`（已淘汰）嘗試靠比對 `account.average_entry` 與歷史 `bar.open` 反推進場 K 線來實現 72h 時間停損；實測顯示只要交易所市價成交出現哪怕 **1 tick（0.1 USDT）正滑點**（成交均價略優於開盤價），反推即失效並在 1 小時後誤觸平倉。
- **硬規範**：未來 `catos_lite` Adapter 實作時，**必須由虛擬子帳本直接持久化維護並透傳該實例當前淨部位之 `opened_at_ms` 給策略**（空倉為 `None`、由 0 建倉或過零反手時寫入成交時間戳、同向加減倉保留原值），**嚴禁任何策略靠成交均價 `average_entry` 反推測算持倉時間或進場根**。

---

## 明確暫緩（Backlog，暫不排程）

以下兩項經 2026-12-10 評估，牽動範圍廣且目前無迫切已過關策略依賴，明確暫緩：

1. **P1-2：`Candle` 新增 `volume: Decimal = ZERO`**
   - **暫緩理由**：雖可於 `Candle` 末端非破壞性加欄位，但端到端落地需同步改動 `fetch_okx_candles.py`、`data_io.py`、`ipc.py`、`demo_bot.py` 及重抓現有 `data/okx/`（更動既有 manifest 雜湊）。
   - **重啟條件**：未來有明確量價突破或成交量濾網策略在離線研究通過《防敷衍守門規範》全部 5 道 Gate（含無倖存者宇宙與組合增量正貢獻）後，再開專項補齊。
2. **P1-3 後半：舊單幣 `catos/` `AccountView` 新增 `entry_time_ms: int | None = None`**
   - **暫緩理由**：舊單幣線牽動 `research.py`、SQLite `journal.py` schema、`ipc.py`、`supervisor.py` 與 `demo_bot.py` 跨重啟接續（OKX 持倉 API 跨重啟不易無歧義還原首次建倉時間戳）。
   - **長期收斂方向與重啟條件**：長期多策略主力改由 Phase 3 `catos_lite` Adapter 透過虛擬子帳本直接維護並透傳 `opened_at_ms`（見 3.2 節鐵律）；舊單幣線除非未來確有獨立研究需求，否則不回頭更動 `journal.py` schema。
