# 下一步

- **2026-12-30 草稿 #46，Windows 試用包 R3，待獨立複查**。R2 及更早的 ZIP 作廢。R3 改用 UTC+8 月初查詢 OKX 資金費月檔，重試會檢查快取是否缺月。交易規則與停損門檻不變。請用 R3 壓縮檔與同版附圖說明，見[驗收與打包說明](windows-viewer-next-steps.md)。
- **R3 自測**。全新解壓後，390 天 OKX 公開行情通過完整性檢查。另取 R2 失敗資料副本，同日重試 118 秒，10 個合約的資金費缺漏全數補齊。用真行情、假 OKX 走完啟動、運行、停機留倉與重查。兩個新增測試在舊程式失敗、修正後通過。相關 Python 測試 95 項、前端型別、建置、146 項測試與整合 19 項通過。未驗真實金鑰或交易所模擬成交。維持草稿，不合併、不發版。

- **2026-12-29 草稿 #45 兩次複查未過，朋友版縮小範圍**。V2 記憶體模式只查模擬持倉和停止本機組合 Bot，保留部位與掛單。服務端停用交易排程，封鎖交易 API，送往交易所只准 GET。平倉請回 OKX，不提供自動代平。見[安裝說明](selfhost-install.md)。
- **仍待處理**。舊交易引擎補報費用、重複成交、最小開平仍可能賣到外部現貨。硬日損或緊急全平漏查掛單、拒單仍可能回報完成，舊面板也可能誤報。不要用舊版交易路徑試用。未動 8770。重新開放交易前須另行決策與獨立複查。
- **自測**。假交易所測試見 `test_v2_demo_session.py`，覆蓋兩組 API 前綴、只停留倉、快照失敗後拒用舊資料。瀏覽器互動見 `portfolio_flatten_result_test.mjs`。待簡化版獨立複驗。

- **2026-12-26 新手試裝與 Paper 升級（草稿 PR #33）**。新安裝不借用相鄰目錄的行情。舊帳本仍有持倉時，先依 [README](../README.md#升級後-paper-提示無法確認行情) 指定原行情，核對成功才可估值與推進。使用原有 `kv_state`，無資料庫結構變動。隔離測試從 `44c715f1` 建立 9 筆持倉，切到樣本時維持原狀，指定原行情後可續跑。行情、停損與組合測試共 31 項通過。Windows 建置介面需 Node.js 22.12.0 以上。待檢查草稿 CI，未合併、未部署。

- **2026-12-26 Paper 日損全平（草稿，待獨立驗收）**：軟線觸發即全平並停到台北換日，殘倉會擋下恢復並回報明細。操作與限制見 [停損說明](stoploss-known-issues.md)。`tests/test_paper_stoploss.py` 驗證 1,000 組觸線與 100 組缺價，`frontend/cat-os-vite/tests/paper_stoploss_test.mjs` 實際點擊全平確認。未變更 Demo；未觸線時手動暫停新增的反手問題仍待處理。

更新：2026-12-23。2026-11-17 前的完整沿革（研究線、工作包 A～F、v1 驗收、repo 重建、兩台機器分工）在 `docs/archive/next-steps-20261117.md`，本頁只寫現況。

- **2026-12-23 朋友試裝前的必修項目（分支 `t3/friend-trial-must-fix`，草稿 PR；未合併、未部署、待獨立驗收）**：
  - 本機模擬跑完卻停在 `recovery_required`：事件迴圈卡住超過 2 秒時，停止逾時會搶在「程序已結束」的通知之前觸發。`catos/worker_host.py` 改成分段等待（合計最多 10 秒），只認真的看到程序結束；`catos/supervisor.py` 收尾時，程序結束沒得到確認、或收尾本身被取消，都會先等進行中的寫入結束，再關帳本和帳戶鎖；停不掉的程序不重等一輪。
  - 停在「待恢復」以前沒有出路，重開也一樣。新增 `POST /api/workspace/simulation/runs/{run_id}/recover` 與「策略中心 → 本機模擬盤」的「確認釋放」：只能由使用者觸發，先確認帳戶鎖沒人握著，再標成失敗並釋放。不自動恢復。
  - `start.bat -Port`、`workspace_api --port`、`selfhost_doctor --port`；預設仍是 8770。新增 `~/.catos/workspace-service.lock`，同一個使用者只能跑一份 CatOS：以前靠固定埠擋住兩個資料夾同時對同一個 OKX 帳戶下單，現在靠這個鎖。
  - 看門狗排程仍固定檢查 8770，換埠時不支援（寫在 `docs/selfhost-install.md`）。
- **2026-12-23 上架文件草稿（分支 `t3/open-source-launch-docs`，草稿 PR，只改文件）**：新增風險說明、Builder Code 揭露、代理使用說明、版本與發布方案、`CHANGELOG.md`；維護者授權紀錄從 `AGENTS.md` 移到 `docs/maintainer-authorizations.md`，「先問再做」「紅線」「INVARIANTS」沒有改。
  - 待維護者定案：Builder Code 的揭露文字、第一個公開版的版本號（建議 `v0.5.0-beta.1`）。
  - 待辦（要改程式，這輪沒動）：介面補上分潤揭露（位置在 `docs/builder-code.md`）與 `demo --help` 漏列子指令，兩項已在 12-23 試裝前修正補上；`catos_lite/api.py:108` 的說明還寫「絕不於急跌底部市價全平」，和 30% 全平線不一致。
- **2026-12-23 低風險策略研究（分支 `t3/low-risk-strategy-research`，草稿 PR；未合併、未經獨立驗收）**：11 個候選沒有一個完全過關。建議先做「活期／USDG／季度鎖利」的唯讀監看，不寫自動下單；三幣收租 9% 建議先擱著（待使用者決定）。結論與淘汰原因見 [`docs/reports/2026-12-23-低風險策略研究.md`](reports/2026-12-23-低風險策略研究.md)。

- **2026-12-22 開源試用前修正（分支 `t3/open-source-demo-safety-fixes`，草稿 PR；未合併、未部署、未經獨立驗收）**：第一版範圍是模擬盤與 OKX 模擬盤，不含實盤。
  - 緊急全平與手動全平：永續空單買回確認成交多少，現貨才賣多少；沒平乾淨會回報未完成、排程每分鐘重試，介面顯示錯誤而不是「已平倉」（`catos_lite/reconciler.py`、`okx_demo_execution.py`、`demo_instances.py`）。
  - 新安裝的方向倍率預設 `1.0x`（檔位 `demo_first_1x`，套利現貨 10%、單幣上限 20%）；已存的設定與執行中的實例不變。
  - 不再回退讀桌面的 `OKX_API.txt`。合併後要用單幣 Bot，得先把檔案搬到 `~/.catos/okx-demo.json`。
  - `AGENTS.md`：核准、啟停、調倉、平倉、解鎖、push、合併改回先問使用者。README 與安裝說明寫明訂單帶 Builder Code。

- **2026-12-22 影子跟跑 6 項高嚴重度修正（分支 `t3/shadow-weak-high-fixes`，草稿 PR，待 Gemini 獨立驗收；未合併、未部署、線上影子帳本未動）**：K2 改成 60 天且 30 筆獨立交易；過期行情、缺資金費、即時報價中斷一律 `blocked`；登記閘門補上層級、配額、黑名單正規化與淘汰後不得復活；真實資金費入帳；K3 用實測價差、K4 涵蓋全部完整性失敗、K5 只標記並保留到檢視日。
  - **KAI 已定案（12-22 21:24）**：60 天且 30 筆；一次完整進出場算 1 筆；不足者最多延到登記日 +120 天，再標 `manual_review` 交人工裁決；K5 不自動判死。全文在 `docs/research/weak-follow-gate-policy.md` 第 7 節。裁決結果目前沒有寫回槽位的功能。
  - **合併後要做**：備份並重設影子帳本（同文件第 8 節），60 天重新起算。
  - **每日更新歸檔（12-22 補上，未註冊）**：`tools/shadow_archive_update.py` 只在檔尾追加公開行情，排程 `CatOS-Shadow-ArchiveUpdate` 由 KAI 合併後自己註冊（同文件第 8 節第 7 步）。正式歸檔仍停在 2026-12-01；在暫存複本上用真實端點補過一次，四個槽位從 `blocked:stale_bar` 變成 `ok`。
  - **每日 tick 排程（12-22 22:24 KAI 同意，已寫好、未註冊）**：`tools/shadow_daily_tick.py`，排程 `CatOS-Shadow-DailyTick`。歸檔補到當天 00:00 UTC 後，每個槽位用 `live_okx` 記一次帳；實測只寫影子帳本與 `outputs/shadow-daily-tick/`。引擎同時加了兩個程序撞在一起時後者作廢的保護。
  - **Gemini 複核的兩個 K4 缺口已修（等再次複核）**：登記的雜湊改在解析前先比，`lookback` 超出範圍也算；`approvals.jsonl` 損毀判為淘汰，不再拋例外。
  - **已知限制**：Paper 帳本的 `bar_index` 是位置索引，共同日數超過 1,600 天會位移；歸檔每天追加後，約在 2027-05 中碰到，另案處理。
  - **這輪沒修**：同次複查的第 7～12 項（影子四核規格與報告不符、策略碼在伺服器行程內執行、進場均價、異常權益放行；單槽錯誤中斷整批只在每日排程工具避開，介面與 CLI 的整批 tick 仍會中斷）。
  - **驗證（合入 `ccadd594` 後，開發者自測）**：快組 91 檔 1,263 支全過；慢組 16 檔 366 支，1 支失敗；前端型別檢查、133 支測試、建置、19 項整合測試全過。失敗的是 `test_catos_lite_phase_b` 的 `test_web_and_daemon_in_separate_processes`：尾部防線重試佔住排程約 3 秒，Kill-Switch 清倉在 2.2–2.9 秒後才開始（門檻 2 秒）。`main` 單獨跑也失敗，另案處理。

- **2026-12-21 V2 四核救援＋Phase 3 資料夾策略 Adapter＋WEAK 模擬盤跟跑閘門落地（`feat/v2-rescue-follow-gate` 併入 `main`；未經跨家獨立驗收，不中斷現行三策略與 `:8770`／`CatOS-Portfolio-Daemon`）**：
  - **A. V2 四核救援**：定位隔離分支 `origin/feat/catos-v2-alpha-and-backtest-os`（`3136bbc0`，距 `main` base `98a84376` 領先 11 檔 `+5,165/-1`，已含 PR #1 措辭修訂、零衝突），重跑 5 年 OKX 實證（`tools/v2_alpha_empirical_study.py --perms 1000 --seed 42`，逐位復現 `portfolio_v2_4core_carver_idm` CAGR `+20.08%`、Sharpe `1.434`、MDD `11.61%`、MCPT `0.0130/0.0050`、`DSR30=0.9275`）與 15 支 V2 單元測試全綠後併入 `main`，並透過 `catos/v2_shadow_bridge.py` 接入獨立影子跟跑帳戶（`v2_4core_carver_idm`）與 `/api/backtest-os/*`。
  - **B. Phase 3 資料夾策略 Adapter（`catos_lite/folder_adapter.py`）**：提供 `1h`/`4h`/`1d` 頻率契約（已收盤過濾、無缺口連續性、`lookback <= 512`）、raw-bytes SHA-256＋AST＋核准帳本 fail-closed（異常回 `should_trade=False` 絕不傳空清單給 reconciler 誤平倉）、虛擬子帳本 `opened_at_ms` 透傳鐵律（嚴禁靠均價反推）、與組合風控邊界（單幣 `25%`、總空頭 `35%`、山寨空頭 `10%`、`TAIL_RESTRICTED` 退空），零靜態耦合 `catos.*`；實測載入 `strategies/example-sma-cross/`（4H）與 `strategies/example-dual-thrust/`（1H）並於 `:8770` 掛載 `/api/portfolio/folder-slots` 與影子槽 `folder:example-sma-cross@4h`。
  - **C. WEAK 模擬盤跟跑閘門制度化（`docs/research/weak-follow-gate-policy.md` ＋ `catos_lite/shadow_follow.py`）**：獨立 SQLite WAL（`outputs/core-portfolio/shadow_follow.sqlite3`），程式層硬鎖 FAIL 黑名單（LIQ/IBS、`top3-s2`、VB、大跌買籃子、下架／上新幣做空、KOL 蒸餾）、WEAK 單槽 `<= 5%`／合計 `<= 15%` NAV、山寨空頭 `<= 8%` NAV、目標函數納入換手率與看點且扣費後期望值下限不可破、事前登記 K1–K5 淘汰條件；首批名單啟動 `v2_funding_panic_long`（WEAK #1）與 `crowding_short_only`（WEAK #2），檢視日 `2027-01-20`（30d）／`2027-02-19`（60d），Owner `KAI / CatOS Mainline`。
  - **驗證**：`ruff check` 0 錯、`run_fast_tests.py` **86 檔 1,157 支測試 0 失敗**（含新增 10 支 Phase 3/WEAK 測試、15 支 V2 測試與零耦合檢查）；未重跑慢測試組與前端（零改動前端），未經跨家獨立驗收（`catos_lite/` 新增獨立影子與 Adapter 模組，既有 OKX Demo 實倉執行路徑零改動）。

- **2026-12-18 收口與 2026-12-19 滿 14 天達標（`main` `@ f7fac056`）**：
  - **12-16 桌機 1A 補驗 3/3 完賽結案**：補驗 1（擁擠度純空頭腿）**WEAK**（59 試）、補驗 2（下架公告做空）**FAIL 永久結案**（30 試）、補驗 3（VB＋24h 大跌買籃子＋四核合體）**3A/3B FAIL、四核合體不併入**（58 試）；總試驗數 `2,708 -> 2,855`（詳見狀態板 `NOW.md`）。
  - **12-18 合併進 `main`（PR #3～#12 全併）**：含 `feat/catos-prelive-1218-candidate`（Phase A/B 實盤前底座）、`#4`、`#6`、`#3`、`#8`、`#10`、`#5`、`#7`、`#11`、`#9`（Phase 1 稽核收斂，Anne Astra R2 PASS）、`#12`（Phase 2：P1-1 AST/雜湊鏈快取＋P1-3 `ContractSpec` 暴露與放寬 `quantity` 上限至 `1,000,000`，Anne Astra R2 PASS）及組合引擎對齊 `CATOS_DISABLE_DESKTOP_KEY_FALLBACK`（`376e6dab`）。
  - **獨立排程與 14 天連勝達標**：`:8770` 已以 `external` 模式運行獨立排程 `CatOS-Portfolio-Daemon`（PID `15992`、`S4U／Running`）；`outputs/core-portfolio/soak_attestations.jsonl` 於 **2026-12-19** 達成 `soak_day=16`、`clean_streak_days=14`（6/6 硬不變式全過、三方對帳 0 差）。
  - **A1 升檔（2026-12-19 已執行於 `:8770`）**：依使用者同意，三個方向策略（`core_tsmom_1d` 31%、`donchian_ens_9` 30%、`xsmom_14d_stagger7` 30%）倍率皆由 `1.5x` 調升至 `2.0x`（下次台北時間 `2026-12-20 08:05` 自動調倉生效）。
- **A2 防裸空修補＋B1 規格 2.1/2.2＋`id=51` 日誌修正（已併入 `main`，經 Codex Kai R1→R2→R3 三輪跨家獨立驗收；達硬上限後依使用者拍板方案 A 補 G01–G03 最小修正並自測全綠收口，未開 R4）**：
  - **A2 重疊防裸空修補（`catos_lite/reconciler.py`）**：當 `carry_3_spot_swap` 與方向策略重疊同一永續走單一寫入者淨額路徑時，先買重疊 `SPOT`，依實際持有＋成交之 base qty 精算 `SWAP` 可對沖空頭上限（覆蓋緩衝略過、正基差、`50124` 零成交、部分成交、反手與 `overlap_shrink`），且統一對沖現貨賣出閘門（含純配對 `is_closing` 分支，防止紅燈／拒單／部分成交下裸賣現貨轉成方向空倉，並保持綠燈正常轉倉順暢）；`carry` 啟用時須設 `9%`。**重開 `carry_3_spot_swap` 仍須先確認 OKX 模擬盤子帳戶 `CatOS_Test` 現貨交易權限。**
  - **B1 規格 2.1 三段分級策略監控（`catos_lite/health_monitor.py`、`okx_demo_store.py`、`api.py`）**：純 `Decimal` 精確比較四狀態機（`green`／`yellow` 6M 負報酬只警示／`review_12m` 12M 負報酬維持執行／`red` 累積回撤 `> 1.5x` 不可變基線 MDD 鎖存停開新倉且減倉照常）；新增 `daily_equity_history_v1`（450 天）與 `equity_usdt_exact`（含解除 API 精確重錨）；`execute_demo_rebalance` 與 `reconcile_targets` 送單前最終快照皆即時重驗；`POST /api/portfolio/demo/health-clear` 採單一 SQLite 交易 `kv_set_and_bump_rev`。
  - **B1 規格 2.2 山寨空頭尾部三防線（`catos_lite/tail_guard.py`、`portfolio_runtime.py`、`okx_demo_client.py`）**：① 單幣山寨方向空頭硬上限鎖死 `10.0%` NAV（合併方向淨額後只套一次，排除 BTC/ETH 與 carry 1:1 對沖腿）；② 公開唯讀 `/api/v5/public/funding-rate`＋`InstrumentSpec.{state,exp_time}`（缺 `state` 留空不預設 `live`，平倉後仍持續重查，無有效證據不解除，首次開空／加空前即時查核 fail-closed）；③ `PortfolioScheduler` 每 4H UTC 收盤窗嚴格比對當窗已收盤 4H K 線與 `opened_at`（缺當窗不誤平且重試、`avg_px` 暫缺標記降級並於恢復時升級、鎖內先對帳未決單並立刻落盤份額與 pending、隔離不明倉差）。
  - **`id=51` 日誌修正（`catos_lite/okx_demo_execution.py`）**：實倉空頭超限但依相同 `spec` 量化可送量核對終態全成且事後無總額／單幣超限，僅擋下新增空頭時改記 `info`（`short_cap_blocked_new`）；任何非終態（`PARTIAL`/`UNKNOWN`/`LIVE`）、缺量或仍超限維持 `error`；紅燈擋新空與尾部限制逾時不再誤報空頭上限壓回失敗。
  - **跨家獨立驗收與測試證據**：`codex` Kai（`gpt-6.3-astra`、`reasoningEffort: high`、`serviceTier: priority`）完成三輪唯讀審查——R1（`d16b88e1`）FAIL 12 項（B01–B12）→ R2（`27706195`）FAIL 10 項（F01–F10；B03/B06/B07 通過）→ R3/3（`7cdb8bbf`）**F01–F10 原反例與 B03/B06/B07 全過**、延伸測試餘 3 項微小缺陷 G01–G03；達 3 輪硬上限後依使用者拍板方案 A 補 G01–G03 最小修正並重跑 6 支回歸套件（`test_b1_risk_and_carry_guard` 22/22＋5 支 `catos_lite`/`soak_guard` 108/108，合計 **130/130 OK, skipped=1**）。未開 R4、未跑前端測試（零改動前端）。
  - **後續待辦**：① 確認 `CatOS_Test` 現貨權限後啟用 `carry_3_spot_swap` `9%`；② **B1 規格 2.3**（連虧降倉／利潤隔離參數）；③ `hard_latched` 緊急全平分支賣現貨前須確認永續買回成交（2026-12-22 已修，見上）；④ **B2**（實盤帳務／`OkxLiveBroker`）與 **Phase 3**（資料夾策略 Adapter 接入 `catos_lite/`）。

- **Phase 1 低風險稽核收斂（已於 2026-12-18 PR #9 合併進 `main` `@ 25d8d7d2`，Anne Astra 6.3 Low R2 PASS）**：
  - **P0-1**：`strategy_folder.check()` 與 `strategy_approvals.folder_check()` 支援傳入部署檔 `timeframe_ms` 與多尺度價格／波動重試（`default 60000` → `low_price 100` → `high_vol 100`）；若重試後仍 `trades == 0` 不一刀切封殺，改為強制標示 `holding_branch_untested = True`，並於 CLI 核准摘要與本機核准抽屜（`DemoDeployDrawer`）以固定 `--bad` 系統紅字警示。
  - **P2-1 / P2-2 / P2-4 / P2-5**：`account_lock.py` 補齊 POSIX `fcntl.flock`（相容第 1 byte 後 DB 路徑綁定）；`optimization.py` 改為延遲匯入 `optuna`；修正 `README.md:15` 與平台需求過時文案；`demo_bot_control.py` 複用 `research_trades._compact()` 消除 `hard_loss_pct` 科學記號 `"1E+1"`。
  - **P0-2 / P2-3 文件與診斷**：於 `strategies/README.md` 補寫 `0.50x` 單幣上限下的 ATR 定倉防截斷鐵律與次根開盤市價模型邊界；於純報表層 `catos/reporting.py` 補印純 Decimal `最高觀測槓桿 (max_observed_leverage)` 卡片（零碰 `research.py`／`research_costs.py`／`research_trades.py`）。
  - **12-18 解凍後路線圖**：落盤 [`docs/post-1218-architecture-roadmap.md`](post-1218-architecture-roadmap.md)（涵蓋 Phase 2 核心效能與多幣定倉、Phase 3 `strategies/` Adapter 接入 `catos_lite/` 規格、以及 P1-2／P1-3 後半明確暫緩條件）。

- **CatOS v2「曝險與配置」卡同時落地「方案 1（卡片下 3 欄純文字建築底座，預設）」與「方案 2（卡片上 3 欄純文字建築格線＋底線封口）」並解鎖雙環尺寸上線 `:8770`（2026-12-09，純前端零碰 `catos/` 與 `catos_lite/`，未重啟 `:8770`，未經獨立驗收）**：
  - **消除截圖上下大片死黑**：`V2AllocationCard.tsx` 將 `maxDonutSide` 由 `156px` 解鎖至隨卡高自適應（`204px / 224px`、`estBodyH * 0.92`、`estBodyW * 0.40`），右側 3–5 列與圓環上下緣齊平（`<= 2` 活躍 Bot 置中聚攏防裂縫、待機列貼底）；同步讓 `AllocationChartViews.tsx` 與 `AllocationSecondaryViews.tsx` 隨卡高彈性撐滿高度。
  - **雙方案零額外長條、零主題跳色、一鍵切換**：`allocation-style.ts` 將預設 `summaryBand` 設為 `"footer"`（方案 1 卡片下 3 欄純文字建築底座），同步於 `summaryBand === "top"` 實作方案 2（卡片上 3 欄純文字建築格線＋雙環視圖貼底單行封口線＋圓心智慧去重，幣種頁報最大單幣、Bot 頁報持倉策略數）；`AllocationStylePanel.tsx` 將「摘要位置：`卡片下｜卡片上｜隱藏`」提升至面板頂層便於即時實機對照。
  - **驗證**：`wiring_audit.py` 0 異常（1,501 檔）、`typecheck` 0 錯、`npm test`（含 `check:tokens` 與更新後 `v2_allocation_card_test.mjs`）**127/127 PASS**、`vite build` 成功（`main-B7WiO_ya.js` 已即時生效於 `:8770`）、隔離埠（`19871/19891`）`simulation_integration_test.mjs` **19/19 PASS**，並完成 `:8770` 桌機 Chromium（`1536×864`、`1920×1080`，含冷藍 `--v2-accent` 零跳色）＋手機 WebKit（`390×844`，`overflowX=0`、`smallInputs=0`、`scrollAfter=480`）實拍目檢。未重跑後端 Python `unittest`（零改動後端）、未於實體 iPhone 實測、未重刷 `check:ui` 視覺基準圖（待使用者實機比較方案 1 與 2 定案後再更新），純前端未經獨立驗收。

- **CatOS v2 三合一自動化 UI 自檢閘門（精選版 A + B）＋全站 10 頁 WCAG 2.1/2.2 AA 修復＋總覽互動回歸整合上線 `:8770`（2026-12-09，純前端＋測試工具，零碰 `catos/` 與 `catos_lite/`，未重啟 `:8770`，未經獨立驗收）**：
  - **升級 `npm run check:ui`（`scripts/ui-self-check.mjs`）＋新增 `npm run check:ui:update-baselines`**：以純本機原生 Playwright 整合三層防呆（全程網路層攔截非 GET/HEAD `/api/**` 保護模擬盤）：
    1. **Bombadil 風格自主探索＋5 條全域不變量**：以暫時 `data-ui-explore-id` 鎖定目標防 DOM 漂移、過濾寫入／離頁鈕並於跳頁時自動回頁，逐一點擊總覽與 8 個主要子頁互動控制項，搭配點前 rAF 逐幀監控攔截首幀 `(0,0)` 飛角、祖先 `overflow` 裁切（可見率 `>= 90%`）、視口外溢、遮擋、橫向溢位與手機輸入框 `>= 16px`。
    2. **`@axe-core/playwright` 全站 10 頁無障礙稽核（WCAG 2.1/2.2 AA）**：覆蓋 `/`（桌機＋手機 WebKit）及 8 個子頁（`preload: false` 避開外部 Google Fonts 撞後端 CSP `connect-src 'self'`，同時驗證 `color-contrast` 等規則 100% 啟用），`critical`/`serious` 直接失敗。
    3. **Playwright 視覺基準回歸（`pixelmatch`＋`pngjs`）**：凍結動畫並精準遮罩 `.v2-num`、`.num`、`.font-mono`、圖表、`.tl-feed` 時間軸與倒數文字，於 `tests/visual-baselines/` 建置 4 張基準圖（`desktop-overview`、`desktop-strategies`、`desktop-risk`、`mobile-overview`），兩次實測比對差異分別為 `2px / 0px / 16px / 0px`（均 `<= 0.00001`）。
  - **初檢實抓並修復 6 處真實 WCAG 2.1/2.2 AA 缺陷**：`V2EquityCard.tsx`「權益週期」分頁補 `role="tab"` 與 `aria-selected`；`replay-panel.tsx` 與 `strategies.tsx` 誤用 `<dl>` 包卡片列表改為 `<ul><li>`；`backtest.tsx`（2 處）、`optimization.tsx`、`validation.tsx` 與 `performance.tsx` 可捲動容器補 `tabIndex={0}` 與 `aria-label` 供鍵盤聚焦。同步擴充 `tests/v2_overlay_clip_guard_test.mjs` 防回歸。
  - **收整總覽互動回歸至 `simulation_integration_test.mjs`**：共抽 `scripts/load-playwright.mjs` 並併入 `tests/dashboard_interactions.mjs`（Chromium 實拖卡片與加回頁籤、手機 WebKit 驗證兩浮層首幀與頁底導覽，失敗輸出 Playwright trace），同步更新 `README.md`。
  - **驗證**：`typecheck` 0 錯、`npm test`（含 `check:tokens` 與更新後 `v2_overlay_clip_guard_test.mjs`）**127/127 PASS**、`vite build` 成功（已即時生效於 `:8770`）、隔離埠 `simulation_integration_test.mjs` **19/19 PASS**（含 5 例互動回歸）、正式 `:8770` `check:ui` **連續 2 次全綠 PASS**（桌機 `52/52`、手機 WebKit `10/10`、`axe` `10/10` 0 critical/serious 且 0 advisory、視覺基準 `4/4`、版面 `0` 失敗、`0` 錯誤）；`perf:gate` **6/7 PASS**（首屏 JS `647 KB <= 650 KB` / 0 KB Recharts、CLS `0.0015`、外殼保留 `13/13`、全屏閃爍 `0`、0 錯誤、WebKit 5 頁全過；僅側欄 1x 動畫於本機並行重載下測得 `collapse=60.0 fps / expand=57.5 fps`，差 1 幀 33.3ms、0 `jank50`，本輪首頁僅增 2 個 ARIA 屬性未改側欄且未放寬門檻）。未跑 Python `unittest`（零改動後端），未在實體 iPhone 實測，純前端與測試工具未經獨立驗收。

- **CatOS v2 全站卡片憲法統一（Wave 1–3）與前後端互動小 Bug 清零上線 `:8770`（2026-12-09，純前端＋`DESIGN.md`，零碰 `catos_lite/` 與 `catos/`，未重啟 `:8770`，未經獨立驗收）**：
  - **Wave 1 跨代止血與系統基座**：於 `src/v2/main.tsx` 與 `src/state/personalOsStore.ts` 封鎖 v2 模式下舊 `applyDomSettings()` 覆寫 `:root`（根治首頁 2.2 秒預載後 `--primary` 被污染回舊橘 `#f08a3e`）；`v2.css`／`v2ThemeStore.ts` 補齊 6 階字級（`text-t1..t5` 10.5–16px、`text-display` 24px）、`Inter Fallback` 度量校準、`--ok-soft`/`--bad-soft` 雙軌語意色與 `--v2-dim` 提亮至 WCAG AA；升級 `scripts/check-tokens.mjs` 同步攔截幽靈字級 `text-t6..t9`；抽離全站共用 `<V2CardHeader>`（`src/v2/components/cards/V2CardShell.tsx`，依拍板 Q1=A 鎖定 `h-[44px] px-5`／緊湊 `h-[36px] px-4`、無硬底線、`h3 text-t4 min-w-[4.5em]`）；`v2WorkspaceStore.ts` 新增跨卡全域隱私遮罩 `privacyMasked`；恢復 `V2Shell.tsx` 手機底欄 flex 佈局防 iOS 26 bug 297779；修正 `ChartLayersPopover` 手機背景過透與 `ModeCapsule`／`V2EnvDataScope`／`SystemSettingsContent` 雙軌系統燈號（台股紅漲綠跌下不反轉）。
  - **Wave 2 總覽七卡對齊與動態極端縮放清零**：全部 7 張總覽卡（`V2EquityCard`、`V2AllocationCard`、`V2StrategiesCard`、`PortfolioActivityCard`、`V2RiskGuardCard`、`V2MarketPulseCard`、`StrategyPipelineCard`）統一接入 `<V2CardHeader>` 與全域 `privacyMasked`；修正 257px 極限窄卡標題蒸發／策略卡 76px 折行／`逾上限` 直排與撞字（`@container`）／事件日誌怪異單字分頁；移除權益高卡 `mt-auto` 200px 黑洞與 Hover Tooltip 底部 32px 裁切；修通曝險切片鎖定與權益卡返回全帳戶同步解鎖；`AllocationStylePanel` 手機改貼底安全抽屜不飛 `(0,0)`；依拍板 Q2=A 保留 `BotAvatarBadge` 彩色微框、去頭像角重複綠點與去亮紫改琥珀金 `#DF9452`（含 `incident-feed.css` 與 `research-lab.tsx`）；清零總覽與績效頁中文誤套 `.v2-num`。
  - **Wave 3 彈窗、子頁細節與規範同步**：依拍板 Q3=A 禁止設定中心置中 Modal（`PersonalizationDrawer.tsx`）點暗幕誤關（保留 `Esc`/右上 `×` 與浮動小窗點外關閉）；修正 `SystemSettingsContent.tsx` 開啟前 300ms 閃現紅燈「未連線」改中性「檢測中…」；修正 `V2PerformancePage.tsx`（9 處）與 `shell.tsx` `PageHead`（1 處）全部 10 處幽靈 `text-t6` 為 `text-t5` 並加手機月曆大額簡寫；對齊 `instance-dialogs.tsx` 與研究發起彈窗為 v2 `.v2-modal-surface` 並升手機輸入框至 `>= 16px`；清理 `EmptyWorkspacePrompt` 與情報頁中文等寬；補齊 `TreeSplitter` `role="separator"` ARIA、`V2Sidebar` 分組標頭對比度與 `DESIGN.md` 同步。
  - **驗證**：`wiring_audit.py` 0 異常（1,501 檔）、`typecheck` 0 錯、`npm test`（含升級版 `check:tokens` 與新增 `v2_card_constitution_test.mjs`）**118/118 PASS**、`vite build` 成功（`main-BlfSsLg9.js` + `vendor-core`，已即時生效於 `:8770`）、隔離埠 `simulation_integration_test.mjs` **14/14 PASS**、正式 `:8770` `perf:gate` **7/7 PASS**（首屏 JS `644 KB` / 0 KB Recharts、冷開 CLS **`0.0019`**、外殼保留 `13/13`、全屏閃爍 `0`、側欄雙向 `60 fps`、WebKit 5 頁 0 溢位／0 小輸入框）、並完成 Chromium 桌機（`1440×900`）＋ WebKit 手機（`390×844`）雙引擎動態互動與截圖實測（`--primary` 無污染 `#D3B273`、4 卡齊高 `44px` 無底線且 0 處中文等寬、隱私眼 4 卡 0 筆 `$` 外洩、台股雙軌色實測不反轉、257px 窄卡零撞字、設定中心禁暗幕誤關且無紅閃、手機視圖抽屜貼底 `top=493/bottom=776` 不飛 `(0,0)`、圖層浮層實底不穿字、0 錯誤）。未重跑後端 Python `unittest`（零改動 `catos/` 與 `catos_lite/`），未在 iPhone 實體機實測，純前端未經獨立驗收。

- **CatOS v2 子頁頁首統一（移除舊偽終端眉標）、首屏 JS 與 CLS 壓回硬預算（`perf:gate` 7/7 PASS）及殘留檔清理上線 `:8770`（2026-12-09，純前端零碰 `catos_lite/` 與 `catos/`，未重啟 `:8770`，未經獨立驗收）**：
  - **子頁 `PageHead` 全面統一（`src/components/catos/shell.tsx`）**：移除舊式外層 `.panel` 盒子與橘底等寬偽終端大寫眉標（如 `MODULE / STRATEGY-CENTER`、`GUARDIAN // RISK-ENGINE`、`RESEARCH // BACKTEST`），一次將 9 個子頁收斂為與 `V2PerformancePage`／`V2IntelEnginePage` 同源的 Swiss Noir 簡潔 `h1`＋說明＋細底線頁首。
  - **首屏 JS 瘦身與 `perf:gate` 7/7 回歸全綠**：抽離 `src/v2/lib/overlay-palette.ts`（將 `17.5 KB` `CompareSymbolPicker` 移出首屏）、新增輕量觸發外殼 `src/v2/components/cards/ChartLayersTrigger.tsx`（將 `19.16 kB` `ChartLayersPopover` 按需懶載入並支援 hover/focus 預載）、移除 `vite.config.ts` 強制合併全站圖示之 `vendor-icons` chunk（讓子頁圖示回到各自 lazy chunk）、並自 `route-prefetch.ts` 的 `lightHotRoutes` 移除含 Recharts 之 `/risk`（延後空閒預載至 `3500ms`）；首屏 JS 由 `679 KB -> 639 KB`（`recharts=false`，傳輸 `195 KB`）。同時修正 `V2AllocationCard` 預設子彈列冷開 `my-auto` 垂直跳動、`V2EquityCard` 冷開預留日損進度槽高度並以 `useLayoutEffect`＋`isSidebarAnimating` 護欄消除首幀跳動與展開掉幀，將冷開 CLS 由 `0.0132 -> 0.0025`、側欄收合／展開鎖定雙 `60 fps`。
  - **清理 L12 與殘留檔（使用者明確授權）**：移除主倉未追蹤之 `.playwright-cli/`（13 個 12-08 舊檔）與 `DESIGN.md.done`，工作區歸零乾淨。
  - **驗證**：`wiring_audit.py` 0 異常（1,501 檔）、`typecheck` 0 錯、`npm test`（含 `check:tokens` 與新增守門測試）**113/113 PASS**、`vite build` 成功（`main-CY9HMTWY.js` + `vendor-core` 合計首屏 `639 KB`，已即時生效於 `:8770`）、正式 `:8770` `perf:gate` **7/7 PASS**（JS `639 KB` / 0 KB Recharts、CLS `0.0025`、外殼保留 `13/13`、全屏閃爍 `0`、側欄雙向 `60 fps`、0 console/HTTP/WebKit 錯、WebKit 5 頁 0 溢位／0 小輸入框）、隔離埠 `simulation_integration_test.mjs` **14/14 PASS**、並實機點測 `ChartLayersTrigger` 展開與截圖目檢新版 `PageHead`。未重跑後端 Python `unittest`（零改動後端），未在 iPhone 實體機實測，純前端未經獨立驗收。

- **CatOS v2 全站分頁計數統一（方案 1 · 靜音降階等寬數字 `<TabCount>`）與全前端分段控制收斂上線 `:8770`（2026-12-09，純前端零碰 `catos_lite/` 與 `catos/`，未重啟 `:8770`，未經獨立驗收）**：
  - **共用計數原語 `<TabCount>`（`src/v2/components/TabCount.tsx` + `src/v2/v2.css`）**：依使用者拍板之「方案 1」，全站分頁與篩選計數統一去括號、去香檳金底小方塊（零盒中盒），採獨立等寬 `tabular-nums` 且字級（`calc(10px * var(--v2-font-scale))`）與明度永遠比標籤低一階（一般數字一律冷灰、僅非零告警／異常亮 `--bad`／`--v2-warn`；告警分頁 `0` 隱藏、資料清單分頁 `0` 暗灰保留），覆蓋通知中心（`V2NotificationCenter.tsx`）、總覽策略持倉（`V2StrategiesCard.tsx`）、事件日誌（`card-header-tabs.tsx`、`portfolio-activity-card.tsx`、`unified-incident-activity-card.tsx`）、策略中心（`strategies.tsx`、`my-strategies-section.tsx`、`v0-bot-table.tsx`）、情報引擎（`IntelRadarSection.tsx`、`IntelCardsProofSection.tsx`）、圖表疊加（`CompareSymbolPicker.tsx`）、系統日誌（`logs.tsx`）與共用分頁元件（`cat-subtabs.tsx`、`instance-widgets.tsx`、`activity-panel.tsx`、`widget-gallery-drawer.tsx`）。
  - **全前端分段控制風格統一**：清查全站並將殘留之舊版 `rounded-full` 金底圓藥丸分頁、直角粗金框篩選器與手刻不等高切換器（`strategies.tsx`、`risk.tsx`、`intel-hub.tsx`、`logs.tsx`、`radar.tsx`、`pro-chart.tsx`、`ai-lab.tsx`、`research-lab.tsx`、`V2IntelEnginePage.tsx`、`V2PerformancePage.tsx`、`IntelRadarSection.tsx`、`IntelCardsProofSection.tsx`、`IntelOptionsLabSection.tsx`、`IntelOnchainMicroSection.tsx`、`live-intel-panels.tsx`、`backtest-underwater-chart.tsx`）全數收斂至標準 `.v2-seg` / `.v2-seg-btn` 軌道（選中中性微亮＋香檳金前導圖示、無焦點殘留金框），並同步更新 `DESIGN.md`。
  - **驗證**：`typecheck` 0 錯、`npm test`（含 `check:tokens` 與新增 `<TabCount>` 行為／全站守門測試）**112/112 PASS**、`vite build` 成功（`dist/assets/main-CcYr4yQe.js` `377.64 kB` / gzip `115.55 kB`，已即時生效於 `:8770`）、`wiring_audit.py` 0 異常（1,501 檔）、隔離埠 `simulation_integration_test.mjs` **14/14 PASS**、正式 `:8770` 桌機 Chromium（`1920×1080` 遍歷總覽／通知中心／策略中心／風控／情報引擎／行情雷達／專業圖表／績效／回測）＋手機 WebKit（`390×844`／`375×812`）雙引擎實拍目檢全過（0 錯／0 括號分頁／0 圓藥丸分頁／0 橫向溢位／0 小於 16px 輸入框）。未重跑後端 Python `unittest`（零改動後端），未在 iPhone 真機實測，純前端未經獨立驗收。

- **CatOS v2「曝險與配置」卡方案 A 語意多視圖＋機構級雙環（D1/D2/D3）上線 `:8770`（2026-12-09，純前端零碰 `catos_lite/` 與 `catos/`，未重啟 `:8770`，未經獨立驗收）**：
  - **四分頁依資料語意預設最適圖表（`allocation-style.ts` `catos_v2_allocation_style_v2`，各分頁獨立持久化）**：標頭改為 `幣種｜Bot｜多空｜矩陣` ＋ 按需懶載入之「視圖」浮層（`AllocationStylePopover.tsx`／`AllocationStylePanel.tsx` `7.45 kB`、Portal `z-[130]`），並將非首屏視圖拆至按需 `lazy()` chunk（`AllocationSecondaryViews.tsx` `14.44 kB`）：
    - **幣種（預設第 1 頁）**：開箱預設 **風控子彈儀錶列（Bullet）**（三段安全／注意／紅區灰帶＋單幣 `20%` 硬上限白線，逾限轉琥珀），右上可切 **機構雙環（D1/D2/D3）** 或 **權重×盈虧矩形圖（Treemap）**。
    - **Bot（第 2 頁）**：開箱預設 **目標×實倉雙環（D2，AG Charts 規範）**（內環核定配比×外環實際持倉）搭配使用者已定案三軸骨架（**頂部 KPI ＋ 髮絲底軌 ＋ 無持倉收至待機列**），右上可切 **額度子彈列** 或 **Bot 巢狀 Treemap**。
    - **多空（第 3 頁）**：開箱預設 **雙向多空曝險軸（Bloomberg PORT 風格）**（零軸左空右多＋對稱 `±20%` 單幣上限虛線），可切 **父子多空雙環（D1）**。
    - **矩陣（第 4 頁）**：**策略 × 幣種 交叉曝險矩陣**（一眼抓出多 Bot 同幣疊加超標，如 Polaris＋Atlas 雙空 BTC 達 `-22.7% ▲`）。
  - **去玩具化與雙環實證重構（`V2AllocationCard.tsx`／`AllocationChartViews.tsx`）**：全面移除高彩積木色、彩底藥丸徽章與霓虹發光，採單色金階鈦銀 `SWISS_PALETTE`（`#C8A96E` 領銜、無紫）與低飽和語意純文字；三款雙環嚴守中心孔 `>= 60%`、環間銳利切縫與等寬高正圓心按鈕（`D1` Unovis 父子對齊雙層環、`D2` AG Charts 目標×實倉對照雙環、`D3` ECharts 雙層光學切面襯環），Bot 頁圓心精簡為 `0.56x · 91%` 零截斷。
  - **驗證**：`typecheck` 0 錯、`npm test`（含 `check:tokens` 與更新 `v2_allocation_card_test.mjs`）**112/112 PASS**、`vite build` 成功（`dist/assets/main-G4bWcdyC.js` `388.95 kB` / gzip `118.61 kB`，`AllocationSecondaryViews` `14.44 kB` 與 `AllocationStylePanel` `7.45 kB` 均按需拆分，已即時生效於 `:8770`）、`wiring_audit.py` 0 異常（1,501 檔）、隔離埠 `simulation_integration_test.mjs` **14/14 PASS**、正式 `:8770` 桌機 Chromium（`1536×864`）＋手機 WebKit（`390×844`）雙引擎實拍目檢全過（4 分頁預設、Treemap、D1/D2 雙環、F5 持久化與重設全通，0 錯／0 橫向溢位／0 小於 16px 輸入框／圓心零截斷）。未重跑後端 Python `unittest`（零改動後端），未在實體 iPhone 真機實測，純前端未經獨立驗收。

- **CatOS v2 頂欄統一純圖示（移除「版面」文字外框）、設定齒輪移右上與可設定紅底數字通知徽章上線 `:8770`（2026-12-09，純前端零碰 `catos_lite/` 與 `catos/`，未重啟 `:8770`，未經獨立驗收）**：
  - **頂欄右側純圖示全面統一**：移除總覽「版面」文字標籤與外層膠囊框，將桌機右上「版面（`LayoutGrid`、`Alt+M`）」「設定中心（`Settings`、`Ctrl+,`）」「通知鈴鐺（`Bell`）」及手機搜尋鈕全面統一為 `18px / strokeWidth 1.75` 無框 `V2IconButton`（`32×32` 等高齊平，保留 Tooltip 與 `aria-label`），並移除 `V2Sidebar.tsx` 左下重複設定入口；手機維持底欄第 5 槽設定防窄螢幕擁擠。
  - **可設定 14px 迷你紅底數字徽章（方案 A）**：`v2WorkspaceStore.ts` 新增 `notificationBadgeScope`（持久化 `catos_v2_notif_badge_scope_v1`），預設 `critical`（僅對 Kill-Switch／日損鎖定／斷線／未保護／日結鏈異常顯示固定 `--bad` 珊瑚紅白字 `14px` 迷你角標、`9px` 等寬數字＋`1.5px` 純黑切邊，完整露出鈴鐺輪廓且不隨紅漲綠跌反轉；僅一般警告顯示低調琥珀微點），可於設定中心「守護與通知」分頁（含 1:1 樣式預覽，或從通知抽屜快捷齒輪直達）即時切換為 `alerts`（全部系統告警）或 `all`（告警＋`/api/intel-v2/cards` 開啟中市場異動卡數，逾 99 顯示 `99+`）；抽離 `systemAlerts.ts` 保持首屏零膨脹。
  - **驗證**：`typecheck` 0 錯、`npm test`（含 `check:tokens` 與純圖示／14px 迷你徽章／口徑一致回歸）**110/110 PASS**、`vite build` 成功、`wiring_audit.py` 0 異常（1,501 檔）、隔離埠 `simulation_integration_test.mjs` **14/14 PASS**（同日基線 `401c341e`），並完成正式 `:8770` 桌機 Chromium（`1920×1080`，實測徽章高 `14px`、三鈕同寬高對齊）＋手機 WebKit（`390×844`／`375×812`，0 溢位／0 錯／輸入框 `>= 16px`）互動與截圖目檢。未在 iPhone 真機實測，純前端未經獨立驗收。

- **CatOS v2 頂欄環境跨頁聯動（A2）、情報引擎 `intel-v2` 原生工作台（A3）與 12-09 稽核低優先細項（B 組 L1–L3／L6／L8／L10）合併上線 `:8770`（2026-12-09，純前端零碰 `catos_lite/` 與 `catos/`，未重啟 `:8770`，未經獨立驗收）**：
  - **A2 頂欄環境膠囊跨頁聯動**：新增 `src/v2/lib/env-scope.ts` 區分交易環境頁與共用唯讀頁；`ModeCapsule` 於 `/strategies`、`/risk`、`/strategy/:id` 與首頁／績效即時聯動（`/strategies` 切 `local` 自動開本機模擬盤、`live` 顯示實盤程式層硬鎖橫幅；`/risk` 切 `live` 自動開實盤檢核、切 `local`/`demo` 動態重排本機 R1 與 OKX 模擬盤組合風控上下主次且兩區常駐 DOM），於 `/backtest`、`/intel-hub`、`/intel-v2/*`、`/settings` 等共用頁改顯示唯讀作用域徽章（消除誤導性三段切換器），並支援帶著 `envMode` 跨頁進入時自動對齊初始分頁。
  - **A3 情報引擎 `intel-v2` 原生 V2 工作台**：新增按需載入之 `src/adapters/intel-v2-adapter.ts`、`src/v2/pages/V2IntelEnginePage.tsx` 及 5 個純 SVG 子模組（零 Recharts），完整覆蓋 17 條唯讀 `/api/intel-v2/*` 路由（全市場雷達＋五態市況與資金費光譜、SMF 矩陣、5m→4h 異動卡與不倖存者偏差勝率證明 `/proof`、Black-76／SABR 期權實驗室含二階 Greeks 曲面與到期損益避險試算、鏈上 ETF／巨鯨／Hyperliquid 分群／六所深度／幣安多空與 CVD／LIQ 4H 實證 Fail 誠實警示，並承接總經流動性與美股板塊輪動分頁）；通知中心與指令台直達 `/intel-v2/cards`、`/intel-v2/proof`、`/intel-v2/options`、`/intel-v2/onchain`。
  - **B 組 12-09 稽核低優先細項（`fix/v2-audit-low-items-20261209` 合併進 `main`，含後續拍板之 L7／L9 `ac57d093`）**：L1 精確 `BigInt` 持倉 `upl_usdt` 回退加總並正規化 `-0.00`；L2 有效槓桿僅計 `SWAP` 合約排除現貨；L3 日基準未知時顯示「基準未知 · 已消耗 —」／「日損耗 —」不再退回 `0%`；L6 掛載 `/copy` 鏈上鏡像延後占位頁（輸入框 `>= 16px`）；L7 於總覽「Bot策略持倉」卡補回單策略啟停鍵（`InstanceActions`，對話框按需懶載入且 `StopDialog` 防點暗幕誤關、`EnableDialog` 輸入框 `>= 16px`）；L8 Bot 名冊誠實標示為「本機檢視分組（僅儲存於瀏覽器，不建立真實交易 Bot）」；L9 維持 OKX 實盤分頁帶橫幅示範假資料並唯讀鎖定全部策略操作按鈕；L10 新增真實行為級回歸測試（`v2_audit_1209_low_items_test.mjs`、`v2_env_and_intel_test.mjs`）。僅留 **L12（清理主倉未追蹤 `.playwright-cli/`）** 待使用者拍板。
  - **交付驗證**：`typecheck` 0 錯、`npm test`（含 `check:tokens`）**96/96 PASS**、`vite build` 成功（`dist/assets/main-BiII_hYR.js` `347.00 kB` / gzip `107.46 kB`、`V2IntelEnginePage` `33.86 kB` 按需拆分，已即時生效於 `:8770`）、`wiring_audit.py` 0 異常（1,501 檔）、隔離埠 `simulation_integration_test.mjs` **14/14 PASS**、正式 `:8770` `perf:gate` **7/7 PASS**（首屏 JS `643 KB` / 0 KB Recharts、CLS `0.0027`、外殼保留 `13/13`、側欄雙向 `60 fps`、WebKit 5 頁 0 錯），並完成正式 `:8770` 桌機 Chromium（`1920×1080`）＋手機 WebKit（`390×844`）雙引擎 E2E（含 OKX 模擬盤 4 策略 7 啟停鍵與實盤示範模式 7/7 鎖定驗證；0 錯、0 溢位、0 小輸入框）。未在 iPhone 真機實測，純前端改動未經獨立驗收。

- **12-08 回歸稽核缺陷修補（2026-12-09，H1／H2 選 (a)、M1–M6 全修，零碰 `catos_lite/`）**：
  - **H1／H2 還原 12-03／12-04 策略獨立啟停邊界**：自 `/strategies` 移除 `e74ca874` 誤裝回之無確認字一鍵套用 4.0x 紅區預設分頁（「組合參數與核准」），並自 `/demo-bot` 移除誤裝回之 `<CorePortfolioDemoPanel />`（消除錯誤的「不會自動調倉」文案與「目前 1.0x」全域預設誤導顯示），舊 `"portfolio"` 分頁導向自動安全收斂回 `"catalog"`。
  - **M1–M4 總覽數據誠實呈現與錯誤防漏**：`V2EquityCard` 組合帳戶移除假 `Soft -5%` 線與文字，僅呈現實際 `disaster_daily_loss_pct`（缺值顯示「門檻未知」，絕不退回 `10%`）；掛單數改讀現行掛單 `pendingOrderCount`（不再將歷史累計 `orders_total_count` 標為現行委託）；`V2App` 全域 `Toaster` 還原 `duration={6000} richColors closeButton`；`instancesStore` 水合 `sessionStorage` 快照時保留 `fetchedAt` 時間戳，後端斷線（`pf.error` 有值，即使有舊快照）或快照超過 2 個輪詢週期（30 秒）未更新時，於 `V2EquityCard` 與 `V2StrategiesCard` 明確標示連線中斷與舊快照時間，絕不偽裝即時資料。
  - **M5／M6 文件紀錄如實更正**：更正下方兩處與事實不符之敘述（`b3ccdeb9` 曾改 `catos_lite/` 2 檔 `+4/-3` 事件呈現；00:37–00:40 重啟因 `dev-pause.lock` 未生效，SoakGuard 記錄到 1 次自動拉起與 1 次冷卻告警推播誤報）。

- **CatOS v2（Swiss Noir）雙分支融合、正式扶正上線 `:8770` 與關閉臨時 `:18890`（2026-12-09，前端＋外圍唯讀／HTTP 傳輸層；註：合併提交 `418b501d` 自身未改 `catos_lite/`，但 12-08 範圍內 `b3ccdeb9` 曾改 `catos_lite/` 2 檔 `+4/-3` 僅事件呈現、未動下單與風控邏輯）**：
  - **唯一正式前端定案**：將 `feat/ui-v2-swiss-noir`（`8f3bad11`，含 A2 浮島側欄預設、寶石語意色譜事件時間軸、頂欄去三橫桿＋「版面」文字標籤、通知告警中心對接 `/api/intel-v2/cards`、統一設定中心與唯讀 `/api/workspace/ops-status`）完整合併進 `main`（保留 `main` 的 GZip／`/assets/* immutable`／`/api/portfolio/instances` 弱 `ETag/304`、`sessionStorage` 0ms SWR、`G` 雙鍵與 `onPointerDown`）；`index.html` 與 `v2.html` 統一載入 `/src/v2/main.tsx`，正式扶正 v2 為 `http://127.0.0.1:8770/`唯一預設前端，並徹底關閉原臨時 `:18890` 唯讀預覽服。後續任何開發一律於 `main` 維護 v2，禁止再回頭修改舊版 v1 介面。
  - **V2 首屏深度瘦身與 CLS 打平**：將預設關閉的 `PersonalizationDrawer`、`V2CommandPalette`、`V2NotificationCenter`（抽離極輕量 `useNotificationAlertBadge.ts` 並動態載入次要守護 adapter）與 `V2AuditCard` 本機模擬分支全部改為按需 `lazy()`，`V2EnvDataScope` 動態載入 `showcase-instances`，並鎖定 `V2AllocationCard`（初值寬 490＋並排區 `min-h-[188px]`）與 `PortfolioActivityCard` 底欄（`min-h-[38px]`）高度，消除冷開跳動。
  - **切服實況與線上實證（更正：00:40 重啟非平滑）**：關閉 `:18890`（已驗未監聽），重啟常駐 `:8770` 至 PID `59200`（`restart_required: false`、`ui: "ready"`）；**如實註記**：00:37–00:40 重啟期間因 `outputs/core-portfolio/dev-pause.lock` 不存在（`--dev-pause` 未生效），SoakGuard 紀錄顯示於 00:37:37 自動拉起 1 次（PID `30796`，`autostart_history.jsonl:2`）、00:39:45 於 `--no-autostart` 下記錄 `server_unreachable`，並於 00:40:27 因 10 分鐘冷卻期觸發 1 次 `server_down_cooling_down` 冷卻告警（`notified=true` 推播手機誤報，`alerts.jsonl:11`），隨後 00:40:28 手動重啟為 PID `59200`（對交易無影響，權益曲線僅間隔 7 分 20 秒後恢復正常；**後續重啟必先執行 `--dev-pause 20` 並確認 `outputs/core-portfolio/dev-pause.lock` 檔案存在後再停服**）。實測 `/` 回傳 `v2-body` + CSP + `no-store`、`/assets/*` 回傳 `gzip` + `immutable`、`/api/workspace/ops-status` 回傳 `200 catos.ops-status.v1`、`/api/intel-v2/cards` 回傳 45 張異動卡、`/api/portfolio/instances` 由 `123,072 -> 28,503 bytes`（gzip）且帶 `If-None-Match` 回傳 `304`（0 bytes）；Tailscale 代理 `:18775` 正常轉發；`portfolio_soak_guard.py --once --no-notify --no-autostart` 回傳 `status: "ok"`、6/6 硬不變式全過（權益 `65,222 USDT`、三方向 `1.5x` 運行中、排程執行緒存活、`attestation_chain_ok: true`、`clean_streak_days: 3`、`findings: []`）。
  - **全套交付驗證**：全倉 Python `unittest` **`1,233 / 1,233 OK`**（0 fail；於含本機 `data/okx/` 之主倉 0 skip，不含 `data/okx/` 之 worktree 為 `skipped=1`）、`ruff check` 0 錯（註：合併提交 `418b501d` 自身未改 `catos_lite/`，但 12-08 全範圍 `98a84376..418b501d` 中 `b3ccdeb9` 曾改 `catos_lite/api.py` 與 `catos_lite/okx_demo_broker.py` 共 2 檔 `+4/-3` 僅事件呈現）；前端 `typecheck` 0 錯、`npm test`（含 `check:tokens` 與 12 支測試檔）**`73 / 73 PASS`**、`vite build` 成功（`dist/assets/main-Ca78RcDp.js` `327.85 kB` / gzip `101.79 kB`）、端到端隔離整合測試 `simulation_integration_test.mjs` **`14 / 14 PASS`**；正式 `:8770` 零負載 `perf:gate` **`7 / 7 PASS`**（首屏 JS `622 KB` / 傳輸 `189 KB` / 0 KB Recharts、FCP `216ms`、TBT `0ms`、CLS `0.0026`、F5 0ms SWR 瞬顯、外殼保留 `13/13`、側欄雙向 `60.0 fps`、`G->S`/`G->O` 通過、WebKit 5 頁與雙引擎 `0` 錯誤），並完成桌機 Chromium（`1536×864`）＋手機 WebKit（`390×844`）真機截圖目檢。未在 iPhone 真機實測。

- **前端速度、切換與動畫全面極速優化＋第一階段通用效能底座與外圍 HTTP 加速（2026-12-08，純前端＋`catos/workspace_api.py` 外圍 HTTP 層，該階段提交未動 `catos_lite/`、前端未重啟 `:8770` 即刻生效、後端外圍層待重啟生效）**：
  - **持久化外殼與瞬切路由**：`PersistentShell` 掛載至 `App.tsx` 頂層包住 `<RouterView>`，28 頁既有的 `<AppShell>` 自動偵測透傳（13/13 切頁外殼 100% 保留不重建）；`<Suspense>` 下沉至 `<main>` 內配頂部 2px `RoutePendingBar`＋React 19 `useTransition`，消滅切頁全螢幕「載入中…」閃白（`7/8 -> 0/13`）；`src/lib/route-prefetch.ts`（Hover/Focus/PointerDown 預載 JS chunk 與動態 `import()` 預載唯讀 API＋首頁閒置預載高頻輕量頁）；側欄主要導覽（`shell.tsx`）與 `CardHeaderTabs` 支援滑鼠主鍵 `onPointerDown` 指尖級瞬切（觸控維持 `onClick` 防捲動誤觸）；新增 `src/lib/keyboard-shortcuts.ts` 雙鍵直達快捷鍵（`G` 後 900ms 內接 `O` `/`、`S` `/strategies`、`C` `/pro-chart`、`R` `/radar`、`B` `/backtest`、`K` `/risk`，輸入框與對話框自動忽略，並於指令台提示）。
  - **首屏極致瘦身與 0ms 冷啟動瞬顯**：`showcase-mode.ts` 拆分為輕量旗標核心與按需動態載入之 `showcase-fixtures.ts`／`preview-pick-fixture.ts`／`showcase-instances.ts`；`route-prefetch.ts` 與 `overview-signals.ts` 子頁 adapter 全面改動態 `import()`（抽離 `api-error.ts`）；`layoutStore.ts`／`LayoutModeToolbar` 與多窗模式一併延遲載入；`instance-dialogs.tsx`（`@radix-ui/react-dialog`）與 `account-menu.tsx`（移除 `@radix-ui/react-dropdown-menu`／Floating UI）徹底脫離首屏；擴充 `swr-cache.ts` 與 `instancesStore.ts` 支援 `sessionStorage` 唯讀 SWR 鏡像（含 schema `v: 1`、250KB 上限、`QuotaExceededError` 自癒、寫入失效與預覽模式切換立即清除，F5 重整第 1 幀 0ms 瞬顯上次真實數據並背景強制校準換新，配合前端 `If-None-Match` 弱 ETag 協商）；修正 `account-equity-band.tsx`、`allocation-donut-card.tsx` 與 `globals.css` fallback 字體度量，將首屏冷開 CLS 由 `0.017` 打平至 `0.0038`（F5 熱重整 CLS `0`）。
  - **外圍 HTTP 傳輸加速（`catos/workspace_api.py`，該提交 `886cfe77` 未動 `catos_lite/`；12-08 全批 `catos_lite/` 僅 `b3ccdeb9` 改 2 檔 `+4/-3` 事件呈現）**：新增純 ASGI 外圍中介層 `_WorkspaceOuterAsgiMiddleware` 搭配 `GZipMiddleware(minimum_size=512)`；分流 `Cache-Control`（200 `/assets/*` 回傳 `public, max-age=31536000, immutable`；`/`、根靜態檔、404 與所有 `/api/*` 維持 `no-store, max-age=0`、`X-Content-Type-Options: nosniff` 與既有 CSP）；對唯讀 `GET /api/portfolio/instances`（及 `/api/lite/instances`）於壓縮前計算弱 `ETag` 並支援 RFC 9110 `If-None-Match -> 304 Not Modified` 零傳輸短路。**註：當時 `:8770` 未重啟**，前端 `dist/` 即時生效，後端 GZip／`immutable`／`304` 於 12-09 00:40 重啟後生效（00:37–00:40 重啟期間因未確認 `outputs/core-portfolio/dev-pause.lock` 存在，SoakGuard 記錄到 1 次自動拉起與 1 次冷卻誤報；後續重啟必先跑 `--dev-pause 20` 並確認 lock 檔存在再停服）。
  - **實機前後量化對比與效能回歸閘門（`scripts/perf-gate.mjs` / `npm run perf:gate`，`http://127.0.0.1:8770/`）**：首屏 JS `1,228 KB -> 754 KB（首輪）-> 578 KB`（較首輪前累計 `-52.9%`、本階段再砍 `-200 KB`；`index-D5uyjCXS.js` 降至 `290.4 kB` / gzip `88.2 kB`，0 KB Recharts）、FCP `316ms -> 240ms -> 228ms`、TBT `90ms -> 84ms`、首屏冷開 CLS `0.017 -> 0.0038`（熱重整 CLS `0`、`noLoadingFlash=true`）、13/13 切頁外殼 100% 保留、全屏閃爍 `0/13`、側欄 1x 收合／展開雙 `60.0 fps / 0 掉幀`、雙鍵 `G->S` / `G->O` 通過、0 console/HTTP/WebKit 錯誤、WebKit 5 頁手機檢查全過（7/7 硬預算 PASS）。
  - **驗證**：前端 `typecheck` 0 錯、`npm test` 52/52 PASS（含 `check:tokens` 與新增 `perf_foundation_test.mjs`）、`vite build` 成功、`perf:gate` 7/7 PASS、`simulation_integration_test.mjs`（隔離埠 `18872`/`18892`）14/14 PASS；後端 `test_workspace_http_accel.py`（含新開測試埠實測 wire `gzip` 與 `304`）及 `test_workspace_f1.py` 22/22 PASS、`test_simulation_workspace_api.py` 14/14 PASS、`ruff check` 0 錯。未在 iPhone 真機實測，純前端與外圍 HTTP 標頭層未經跨家獨立驗收。

- **情報引擎 intel-v2（Yaozi 取代 Phase 1＋2）、山頂資本三源與 LIQ 4H 實證（2026-12-07，`253a966e`～`51ed2311`，只讀公開 API、不下單，未動 `catos_lite/`，未經跨家獨立驗收）**：
  - 新模組：`catos/intel_radar.py`（五態市況、資金費光譜、OI／市值水位、關鍵價位距離、多窗主動買賣與 OI 變化、趨勢矩陣與相對 BTC 脫鉤、SMF 兩軸評分、5m→15m→1h→4h 異動卡與自適應出場、事後檢討、`/proof` 不倖存者偏差勝率）、`catos/options_lab.py`（DVOL、7D RV、IV−RV、等到期 ATM／25Δ RR／Fly、Black-76 二階 Greeks 曲面與 IV 平移壓測、SABR、偏斜 z 分數、避險與到期損益、8H 報告、六所深度、幣安多空比、CVD）、`catos/intel_sources_ext.py`（Hyperliquid 排行榜分群、BGeometrics 鯊魚／鯨魚、Farside ETF 流量）、`catos/intel_v2_api.py`（`/api/intel-v2/*` 共 17 條唯讀路由）。獨立 SQLite `data/intel_radar.sqlite3`（git 忽略），自己的 `threading.Lock`，不共用 `catos_lite` 的鎖。
  - 掃描器是獨立程序，不在 `:8770` 裡跑：Windows 排程 `CatOS-IntelRadar-Scan-5m`（`python -m catos.intel_radar install-task` 註冊，`pythonw` 無視窗、每 5 分鐘、`IgnoreNew`、單次上限 10 分鐘）。12-07 18:19 起用 `Interactive` 上線（只在使用者登入期間跑；這台 shell 沒有管理員權限，免登入要使用者點 UAC 後跑 `install-task --logon-type s4u`），實機兩輪 `LastTaskResult = 0`，含外部來源 43.6 秒、一般輪 12.0 秒，宇宙 1,068 檔 0 錯誤。日誌 `outputs/intel-radar/scan.log`（JSON 行，5 MB 輪替）。保留期限：觀測 10 天、掃描紀錄 3 天且只留最新 12 份完整 payload、期權快照 3 天、每小時期權結構與 LIQ 30 天、Hyperliquid 分群 90 天；`/proof` 的樣本在開卡滿 24 小時凍結進 `proof_samples`，不受觀測刪除影響。Hyperliquid 排行榜約 39 MB，分群改每 4 小時抓一次。
  - **`:8770` 當時沒有重啟**，`/api/intel-v2/*` 待重啟服務後出現（重啟前必先執行 `tools/portfolio_soak_guard.py --dev-pause 20` 並確認 `outputs/core-portfolio/dev-pause.lock` 存在後再停服，防止 SoakGuard 搶拉與冷卻誤報）；掃描器資料已經在累積。前端頁面還沒做。
  - **LIQ 4H 實證判定 Fail**（Binance 4H、樣本外、成本 0.30%、同時點換幣 MCPT）：LIQ ▲ 平均超額 +0.585% 但中位數 −0.359%、勝過大盤 45.4%、MCPT p = 0.787／0.816，是右偏報酬下平均數對中位數的假象；LIQ ▼ p = 0.665，加 7D 資金費篩選 p = 0.668。高資金費做空 p = 0.015，五項檢定 Bonferroni 後 0.075 不顯著且做空仍虧，只當「避免追多」的候選濾網。OI 歷史沒有免費來源，OI 篩選沒驗。工具 `tools/liq_research.py`。
  - 驗證：`tests/test_intel_v2.py` 33/33（Greeks 對數值微分、SABR 參數還原、證明凍結與倖存者偏差、保留期限、CLI 日誌、排程指令、隔離：不 import `catos_lite`、不連 `*.yalgo.io`）；後端完整 `unittest` 1,225 OK（skipped 1）；實網 smoke 宇宙 1,067 檔 8.1 秒 0 錯誤，Coinbase 深度 `URLError`（其餘五所正常）；`git diff origin/main -- catos_lite/` 0 位元組。完整報告在狀態 repo `CatOS/reports/2026-12-07-yaozi取代引擎交付與liq實證.md`。

- **iOS 26 底欄浮到畫面中間根治＋偏好彈窗、手機搜尋、個人資料重做（2026-12-07，`6accd6e7`，純前端，未動金流核心、未重啟 `:8770`，未經獨立驗收）**：
  - 根因：iOS 26 WebKit bug 297779（鍵盤收起或工具列伸縮後 `visualViewport.offsetTop` 殘留，`position: fixed` 底欄畫在畫面中間、頂欄被捲走；使用者截圖偏移約 335pt 等於鍵盤高）。改法：手機外層殼 `fixed inset-0 flex flex-col overflow-hidden`，`<main>` 是唯一捲動區，頂欄與底欄改成一般 flex 子元素（不再 fixed、拿掉 backdrop-filter），非輸入狀態殘留的視窗捲動自動歸零（`shell.tsx`）；`index.html` 加 `viewport-fit=cover`，`globals.css` 加 `--safe-top`／`--safe-bottom`；Toaster、卡片管理、偏好浮層改用安全區變數。
  - 重做：`personal-os-modal.tsx`（4 分頁外觀／看盤／個人資料／連線，單欄分組清單，拿掉假預覽卡、PRO 徽章、說教文案與頁籤捲軸）；`command-palette.tsx` 手機改全螢幕搜尋（輸入框＋取消、常用、分組功能格）；`account-menu.tsx`、`cat-avatar.tsx` 拿掉插畫預設頭貼、交易身分徽章與子帳戶別名，改「編輯個人資料」。
  - 驗證：WebKit `402×874`／`375×812` × 15 路由 × 捲動 0／350／800／1500／底與 11 種浮層，頂欄 top 0、底欄貼底、文件 0 捲動、0 橫向溢位、0 按鈕折行；桌機 `1920×1080`／`1536×730` 頂欄捲動後仍 top 0；`typecheck` 0 錯、`npm test` 48/48（含 `check:tokens`）、`build` 成功（`dist/assets/index-Dz5tUvGt.js`，Tailscale 網址已回新版）、`simulation_integration_test` 14/14、Python `unittest` 1,192 OK。**未在 iPhone 真機實測**（這台 Windows 沒有 iOS 模擬器），待使用者手機確認。剩首頁動態與策略參數摘要兩處刻意的行數截斷。
  - 整站重設計可操作樣品 10 版（2026-12-07，等使用者挑方向，可混搭）：https://claude.ai/code/artifact/e49199b9-b112-41eb-9cdb-7cd730bfcacb（私人）。Claude 4 版（OKX、幣安、BingX 使用習慣版＋自由發揮）＋ Gemini Neon 6 版（OKX 版 2、量化工作台、極簡監控、三秒看懂、瑞士私行、生命週期中樞）；原始檔在 `outputs/redesign-comps/`（git 忽略），共用 `:18775` 唯讀快照。已定案：主導覽 5 區（首頁、策略、研究、模擬盤、我的）、`/bots`／`/demo-bot` 併進策略詳情。正式前端要顯示的組合風控是 `catos_lite` 的參數（槓桿上限 3x、單幣方向 20%、日損 20% 告警並暫停新倉），不是單策略 Supervisor 的 1.0x／Soft 5%／Hard 10%；Neon 樣品原本抄錯，已改成讀快照。
  - 全站前端體檢與 4 個重設計方向（A 行動 App 基準版、B 策略即基金、C 量化工作台、D 極簡監控）頁面：https://claude.ai/code/artifact/39d1bc76-3d2a-43bf-8887-81e95787ec8b（私人）。主要缺口：底欄「模擬盤」指到已停止的單幣 Bot（`shell.tsx:165`）、三套 Bot 概念並存、沒有「研究 → 回測 → 核准 → 模擬盤」主流程、文案寫競品名（`ai-lab.tsx:206`、`research-lab.tsx:172`）、偽終端標籤、手機字級 10.5／11.5px、27 頁各自掛外殼、`use-mobile.tsx:6-18` 首幀判成桌機。
- **全站逐頁逐鈕地毯式驗收與高質感排版重整（2026-12-06 晚間，純前端＋測試改動，未觸碰 `catos/`／`catos_lite/` 金流核心，未重啟 `:8770` 即刻生效）**：
  - 全站 27 條路由（含 `/strategy/:id` 與 `?preview=pick`）於全新隔離資料根＋隔離埠（Fake OKX）與本機唯讀代理（`:18775` GET only，真實 14 天 OKX 模擬盤資料）完成桌機 `1920×1080`／筆電 `1536×730` Chromium 及手機 `402×874`／窄手機 `375×812` WebKit 雙引擎實測與逐張實拍肉眼複驗：112 頁次全站掃描 `0` console/page/HTTP>=400 錯誤、`0` 橫向溢位、`0` 直排折字、`0` 祖先容器裁切、`0` 手機小於 16px 輸入框、`0` 浮層越界；深度互動流程桌機 `33/33`、手機 `33/33`、窄手機 `32/32` 全過。
  - 核心修復：首頁策略實例展開列實寬收欄與 6/3/2 欄自適應（根治 `carry_3_spot_swap` 第 6 欄裁切直排與底部遮擋）；`/demo-bot`、`/bots`、`/risk`、`/account`、`/strategies`、`/optimization`、`/validation`、`/backtest`、`/bot-studio`、`/strategy/:id` 全面導入統一 `StatStrip` 與單一等高網格欄線（消除卡片炎、欄線錯位與英文裸碼，`stopReasonLabel()` 轉繁中白話）；修正 `ui/dialog.tsx` 單欄 `minmax(0,1fr)`、`max-h-[90dvh]` 與 `DatasetPicker`/`StrategyPicker` 換行（根治三大研究發起彈窗右框溢出與文字截斷）；修正 `DemoDeployDrawer` 展開後端 `1E+1` 為 `10%`；修正手機 `/ai-lab` 對帳日誌按鈕出界、`/derivatives`（Hyperliquid/CME）、`/research-lab`（極端事件）、`/strategies`（重播表）、`/optimization`（試驗矩陣）直排折字與 `/pro-chart` 手機工具列完整收斂；修正 `/live` 與 `/review` 過時文案。
  - 交付驗證全綠：`typecheck` 0 錯、`npm test`（含 `check:tokens` 與新增 `stopReasonLabel` 回歸測試）48/48、`npm run build` 成功（`dist/assets/index-DYdvbzJA.js` 已生效於 `:8770`）、`simulation_integration_test.mjs` 14/14 PASS、後端 `unittest` 1,192/1,192 OK。
  - **檢出 2 項非阻擋後端口徑改善（只回報未改後端）**：① `catos/pro_analytics.py:757-762` SMC 計畫價位以 `round(x, 4)` 取整未依合約 `tickSz` 對齊（`/ai-lab` 呈現 `59745.5319–60184.004`）；② `catos/demo_bot_control.py:636-638` 使用 `Decimal.normalize()` 導致 `hard_loss_pct` 序列化為科學記號 `"1E+1"`（前端已先行以純字串展開為 `10%`）。
- **看門狗 S4U 升級、雙模擬盤 10 步 E2E 與三大方向策略 4 年穩健性大考（2026-12-06，0 改動金流核心與前端；經 Claude Opus 5.5 `xhigh` 兩輪跨家唯讀獨立驗收 `PASS WITH OBSERVATIONS`，0 阻擋缺陷）**：
  - **跨家獨立驗收紀錄（Claude Opus 5.5 `xhigh`，`fs_guard` 唯讀驗證）**：
    - 第 1 輪（`reports/2026-12-06-ab-dual-sim-independent-acceptance.md`，git 忽略）抓出 1 項阻擋缺陷 **B1**（`--verify-chain` 呼叫寬鬆讀檔略過壞 JSON 行導致檔尾截斷／全亂碼回 `ok=True`），並獨立重跑穩健性大考確認非置換欄位 0 差異、100 個報告數字全吻合、0 前視偏差。
    - 修復 B1（`42bd14ae`：`inspect_attestation_chain` 嚴格逐行解析、`unparseable_lines` 計數、空檔標 `empty_no_evidence`）及 4 項觀察（`exec_slippage_bps` 只讀 `ref_px`、E2E Paper 第 8–14 天補 `max_qty_drift == 0`、Step 10 欄位改名 `http_get_only_no_order_mutation`、報告附註）後，第 2 輪窄範圍重驗（`reports/2026-12-06-ab-dual-sim-independent-recheck.md`，git 忽略）**PASS WITH OBSERVATIONS（0 阻擋缺陷）**：19 組 B1 變體全過、16/16 單元測試全過、純隔離 9/9 雙模擬盤 E2E 獨立實跑通過（3 項非阻擋觀察：非 UTF-8 二進位檔拋例外回 `rc=1`、人工加 UTF-8 BOM 判 `corrupted`、截斷後追加黏行仍會判斷鏈告警，均不構成假綠燈）。
  - **免登入 `S4U` 排程已落地實測**：經使用者 UAC 同意將 `CatOS-Portfolio-SoakGuard-10m` 升級為 `LogonType=S4U`、`RunLevel=Highest`，並實機觸發驗證 `LastTaskResult = 0`。
  - **10 步雙模擬盤同步端對端驗收（`tools/catos_e2e_accept.py`、`ffaeaf70`）**：實跑 `10/10 PASS`（1m17s，`outputs/catos-e2e-accept/latest.json`），同步覆蓋本機虛擬模擬盤 Paper 14 天全流程（4 策略含三幣收租 `10,000 -> 10,327.08 USDT`、硬殺冷重啟前後 0 差、一鍵全平歸零與重置）、隔離 OKX Demo 啟停／硬殺冷重啟接續＋平倉對帳 0 差，以及對正式 `:8770` 真實 OKX Demo 之 GET 查詢三方對帳 0 差。
  - **看門狗 A1–A3 補強（`tools/portfolio_soak_guard.py`、`tests/test_portfolio_soak_guard.py` 12/12 PASS）**：隔離空埠實機補驗真 `pythonw.exe` 跨進程自拉 CatOS 服務（通過 `catos.workspace.v1` 驗證）與拒殺非 CatOS 埠占用；`compute_implementation_shortfall` 補齊 `measured_after_fill_minutes`、`is_near_fill_window`（`<= 15m`）、`mark_gap_note` 與時間不變硬指標 `time_invariant_metrics`（及 `ref_px` 純滑價）；新增嚴格逐行 `--verify-chain` 與 `--install-task --logon-type interactive|s4u`，同步更新 `README.md` 與前端微調交接檔 `handoffs/2026-12-06-1230-frontend-polish.md`。
  - **三大方向策略純離線 4 年穩健性大考（`tools/strategy_robustness_audit.py`、`tests/test_robustness_audit.py` 4/4 PASS、報告 `docs/reports/2026-12-06-三大方向策略穩健性大考報告.md`）**：以本機真實 5 年 OKX 歸檔（對齊 `TREND_9_SWAPS` 避免 BNB 2022-12-23 上架截短 2023 年）覆蓋 `2022-12-05 ~ 2026-12-01`（`1,457` 日，另附 2024–2026 次期間對照），固定 `seed=42` 實跑四大考：① **MCPT 1,000 次置換**：現行方向三核（`31/30/30`、`1.0x`，4 年 `+62.21%`、Sharpe `1.047`、MDD `9.33%`）Circular Shift `p=0.0280`、5 日 Block `p=0.0480` 雙過 `p<0.05`（單策略各自 `0.088~0.171`，證實須靠低相關組合）；② **DSR（復用 `catos/research_overfit.py`）**：組合 `PSR vs 0 = 0.9824`，實證家族變異數下 `DSR(N=10/30/100) = 0.9093 / 0.8627 / 0.8076`（保守 Std `0.35` 下 `0.8408 / 0.7411 / 0.6273`），未過 `0.95` 故實盤必守微倉階梯放量；③ **4H／1D 延遲執行壓測**：晚 `4h` 保留 `98.7%`（Sharpe `1.033`）、晚 `24h` 保留 `91.7%`（`0.960`）、晚 `3d` 仍保留 `90.7%`，證實休眠或 OKX `50013` 延遲補跑幾乎零損耗；④ **Donchian 2D 參數高原（54 格）＋ CSCV PBO**：`100.0%` 全正報酬、`74.1%` 格點 `Sharpe >= 0.7`、中位數 `0.806`、鄰格均差 `0.086`、**PBO = `0.1286`**（`prob_oos_loss = 4.29%`），同時誠實揭露超長通道 `180/90`（`0.34`）、`240/120`（`0.46`）拖後腿、XSMOM 偏度 `-1.592`／峰度 `28.15` 左尾肥尾與 2025–2026 震盪／熊市衰退（留待 V2 研究，觀察期不改線上）。
- **模擬盤 14 天自動化守護、隔離 E2E 驗收束與收租疊加補測（2026-12-06，升級版走法 3 / `3+`，0 改動金流核心與前端，外圍工具與測試未經跨家獨立驗收）**：
  - **收租＋方向疊加 1 口截斷邊界補測**：於 `tests/test_catos_lite_instances.py` 新增 `CarryDirectionalOverlapQuantizationTests`（4/4 PASS），驗證同向／反向疊加均守住 `sum(shares) == owned_qty` 與整口不變式，並精確釘死靜態同儕下反號平倉留 1 口 `pending_run` 邊界。
  - **單鍵隔離完整流程驗收束（`tools/catos_e2e_accept.py`）**：全隔離暫存根＋隨機埠＋磁碟持久化 Fake OKX 實跑 `--notify-live` 通過 **`8/8 PASS`**（`outputs/catos-e2e-accept/latest.json`）：研究目錄、回測、參數高原優化、啟用兩策略與三方對帳 0 差、暫停／繼續／保留隔離、**硬殺進程冷重啟接續＋平倉對帳 0 差**、收租疊加回歸、以及真實 OmniKeep 手機告警送達（`telegram=1, web_push=2`）。
  - **外部自癒看門狗＋不可變日結憑證（`tools/portfolio_soak_guard.py`）**：零改金流核心，註冊並實測啟用 Windows 排程 `CatOS-Portfolio-SoakGuard-10m`（每 10 分鐘＋登入檢查，實機觸發退出碼 `0`）；支援 `outputs/core-portfolio/dev-pause.lock`（`--dev-pause N` / `--dev-resume`）防止前端微調重啟搶埠，避開 08:10–09:05 重試寬限窗並如實記錄休眠補跑延遲；每日核證 6 條硬不變式（含執行缺口 `avg_fee_bps <= 15 bps` 與追單率）寫入雜湊鏈 `outputs/core-portfolio/soak_attestations.jsonl`（今日 `2026-12-06` 6/6 PASS、`avg_fee_bps=5.00`、`delay_min=0.2`），達 12-08 連穩 3 日／1.5x 連穩 4 日／14 天達標時一次性推播手機（絕不自動升槓桿）。單元測試 `tests/test_portfolio_soak_guard.py` 7/7 PASS。
  - **進實盤（Live）前必做架構升級（走法 2，依 `pysystemtrade` / `Freqtrade` 業界實務）**：將 `PortfolioScheduler` 與 `:8770` Web UI 進程徹底解耦並加上跨進程單一寫入者交易鎖（含跨家獨立驗收）；若前端微調期間發生 `> 2` 次看門狗搶埠則提前執行。
**2026-12-04 8888 候選版整套搬上 8770 並逐頁逐鈕驗收**：巡檢清單與「無反應」逐項說明見 `8888-migration-button-audit.md`（已於整理文件時移除，git 歷史 `6da584b8` 之前可查）。總覽、帳戶頁與策略卡接上四大策略的真實組合帳本（`/api/portfolio/instances`），卡片標明「OKX 模擬盤 · 四大策略」。展示資料只出現在 `?preview=pick`，預覽模式下寫入防護會在本地擋下所有寫入，不送出網路。
- **帳本份額漂移＋執行層 E1／E2／R4-1／R4-2／R5-1／B6-1 修正（2026-12-06 第 7 輪跨家獨立驗收 PASS，已合併 `main` 並上線 `127.0.0.1:8770`）**：
  - 完成 E1（`frozen_targets` 全精度、`align_carry_pair_orders` 雙腿名目對齊、既有小倉保留）、E2（`no_buffer_insts` 停止平倉豁免緩衝帶、帳本納入停止平倉策略且未清零保留 `pending_run`）、R4-1（`execute_demo_rebalance` 回傳合約最小步長 `lot_steps`，`_shares_after_run` 以最大餘數法將策略份額整口化）、R4-2／S2／S3（`PortfolioScheduler` 分離 `daily_attempts`／`pending_attempts`、升級當天即時遷移舊計數器、同步故障退避 15 分鐘）、R5-1／B6-1（新增 `_incomplete_instruments` 並比對 `owned_total == expected_total` 判定 `pure_rounding`，僅於完整達成整口目標且有非平倉策略時將純取整殘差交給非平倉策略，部分成交／拒單／跳過則由平倉策略優先保留未成交缺口，場上僅剩平倉策略時不丟棄殘差）。
  - **跨家獨立驗收（Claude Opus 5.5 xhigh，第 7 輪極窄範圍 `27a4efa3` 唯讀 `fs_guard` 0 變動）**：**PASS（0 阻擋缺陷）**，62/62 實例測試、B6-1（P1–P4 與多餘數變體）、Maker-Chase 追價、多平倉策略、內部對沖 vs 真實 `below_min_trade`、真實引擎端到端 `r7_same_dir_e2e.py` 與 `r5_stuck_e2e`／`r5_fuzz_cnt` 全數通過。非阻擋觀察：① 舊版小數份額且全組合無運行策略時，平倉策略保留同號不足 1 口零頭以守住總和不變式（目前正式組合三方向策略均運行中）；② 未來重開收租（`carry_spot_pct > 0`）且與方向策略疊加同一永續時，carry 與方向各自截斷 vs 總和截斷之 1 口差異待驗證。
  - **交付前全套驗證**：全倉後端 `unittest discover` 1,172 項（1,170 一次過＋高負載下 2 項無關本次改動之子行程 5 秒逾時 `test_demo_bot_ops` 22/22 與 `test_supervisor` 14/14 獨立重跑皆 OK）、前端 `typecheck` 0 錯、`test`＋`check:tokens` 全過、`build` 成功、`simulation_integration_test.mjs` 14/14 PASS。
  - **2026-12-05 正式模擬盤 OKX ADL 對帳與恢復（已完成）**：唯讀查明 08:05 BTC 實倉歸零係 **OKX 模擬盤 ADL 自動減倉（`type=9, subType=127`，台北 `2026-12-04 15:55:08`，`ordId=4156337450699862017`／`billId=4156337450699862018`，平空 `0.2625 BTC @ 50178.84`，實現獲利 `+556.34287 USDT`）**；經使用者授權後，以 SQLite online backup 備份至 `outputs/core-portfolio/backup-before-adl-reconcile-20261205.sqlite3`、冪等補記 ADL 成交並清零各策略 BTC 份額，完成 `2026-12-05` 補跑調倉與 `dry_run` 預檢補結，現 4 檔持倉（BTC `-0.3059`、BNB `-11.05`、LINK `+513.03`、TRX `+24150`）與歸屬帳逐筆一致、0 未結委託、`next_run_at` 推進至 `2026-12-06 08:05`（台北）。
- GET /instances 新增唯讀欄位：當日基準、台北日、當日回撤、日損門檻、手續費合計、委託筆數。
- 已知未做：7777／8888／9999 舊建置仍轉發 `/api` 到 8770，而且沒有寫入防護（依指示保留）；手機上小於 44px 的既有共用元件沒改。

8770 正式介面已套用候選版用詞與狀態修正（`8888-ui-copy-review.md`）（已於整理文件時移除，git 歷史 `6da584b8` 之前可查）。總覽的持倉頁籤、卡片和明細共用同一批非零持倉，包含永續與現貨。永續顯示 Long／Short 與 USDT 持倉價值，現貨顯示 Spot 與帳戶提供的 USD 折值。本機 Bot 缺少估值時顯示「—」。個人化帳戶切換的互動原型另見下方。

## 現況

- **2026-12-27 總開關（草稿 #37，修正後待獨立重驗）**。中斷、紀錄矛盾、退版後再升級，可從風控中心備份並「復原並解除」。鎖檔寫入失敗改留停止標記，若完全無法寫入，只能鎖住收到指令的程序。見[操作、限制與退版](demo-spot-fee-and-kill.md)。Windows 隔離測試 39 項通過，含真實鎖檔、終止寫入程序、Worker 停機及 Paper 命令列。#35 另處理現貨扣費與 Paper 同秒測試的日期問題，未併入 #37。

2026-12-04 帳戶切換與工作區的互動預覽（`account-workspace-preview.html`）（已於整理文件時移除，git 歷史 `6da584b8` 之前可查）可直接用瀏覽器開啟。以虛構帳戶核對總覽、策略中心、交易紀錄、回測研究與設定的切換行為；正式入口與三個版本備份各自保留。

- **模擬盤階段（2026-12-03 使用者定案）**：四大策略組合 OKX Demo 首輪 48h 用 `demo_first_1x`（1.0x），無異常升 `demo_step_1_5x`（1.5x）、`steady`（2.0x）；完成條件是連續 14 天穩定運行、演練一次重啟接續與一次告警送達、成交逐筆與 OKX 對帳一致。啟動仍由使用者在介面確認；沒有組合專用金鑰檔時改用主線 Bot 的金鑰（12-03 使用者指示），主線 Bot 執行中才擋。介面沿用現有 `:8770`，不再做新入口候選稿。1.0x／1.5x 的組合回測數字未重算。
- **策略獨立啟停與自動調倉（2026-12-03，使用者「每個策略要視為獨立的策略」「按一次啟用就自動持續運行」）**：`catos_lite/demo_instances.py` 讓每個策略各自啟用、暫停、停止（停止可選保留或平掉該策略的份額），排程器每天台北 08:05 自動調倉，失敗每 15 分鐘重試、當日最多 4 次並告警；三幣收租預設關閉。介面依使用者「沿用 CatOS 原本的圖表與互動按鈕，不要全是字」改成總覽的「我的策略」區、帳戶頁與策略詳情頁（權益面積圖、各策略損益圖、曝險環圈、部位與活動卡、啟用／停止對話框）。
  - 12-03 晚間修三個問題：FastAPI 0.141 移除 `add_event_handler` 讓 8770 開不起來（改用 lifespan）；排程器停止時沒放開 `scheduler.lock`；OKX 模擬盤回 `50013 Systems are busy` 時，送單與查單都失敗，但單其實已成交（`mkrd1c5ff83e26db125eb6c` 賣 0.0131 BTC，成交紀錄與部位都對得上），對帳器卻永遠卡在 UNKNOWN。現在查單失敗或查不到時，改用掛單清單加 `/trade/fills` 交叉確認：成交量等於委託量就記 FILLED；送單滿 10 分鐘到 2 天內、不在掛單清單、成交頁未滿 100 筆，才依實際成交量記成終態（0 表示沒成交）；其餘照舊停下。這改動在執行路徑，Gemini Carbon（high）唯讀獨立驗收 PASS、0 阻擋缺陷（報告 `reports/2026-12-03-fills-reconcile-acceptance.md`，git 忽略）；觀察 1（停止逾時仍放鎖）與 3（掛單頁滿 100 筆不下結論）已修，觀察 2（掛單剛成交而成交紀錄延遲的窄窗，靠部位歸屬檢查擋下）、4（非 USDT 手續費折算）、5（終態防退回）留待後續。
  - 原本的保證是「UNKNOWN 一律要人工確認」，現在變成「OKX 的掛單清單與成交紀錄都證實時自動結案」，不再涵蓋的情況：OKX 掛單清單與成交紀錄同時延遲超過 10 分鐘。對帳後的部位歸屬檢查仍照舊，帳本與 OKX 部位不符就停下。
- v1 local-sim、研究線、工作包 B（Kill-Switch 與新風控預設）都已完成並合併進 `main`。
- **L2 調研三項落地（2026-12-02，未經獨立驗收，無改動 `catos/` 核心）**：
  - **Layer A 互補範例策略庫擴充與 `/strategies` 唯讀呈現**：`strategies/` 新增 3 個官方追蹤範例（`example-rsi-reversion`、`example-dual-thrust`、`example-vol-rebalance`，均通過載入、成交與重啟一致性測試）並更新 `.gitignore` 白名單；前端 `#/strategies` 新增「研究與官方範例策略庫（唯讀）」卡片與來源篩選（全部／範例與資料夾／內建研究），`127.0.0.1:8770` 已即時呈現 11 個策略（4 範例＋7 內建）。
  - **BTCDOM 五軸離線實證研究（維持 INVARIANTS P8 單合約底線）**：以 `tools/fetch_okx_multi_research.py` 抓齊 OKX 公開 11 檔（`BTC-USDT` 現貨＋10 檔 `USDT-SWAP`）4H 近 5 年 K 線（0 缺口）與 97.35%–99.42% 歷史資金費率至 `data/okx/btcdom-research/`（git 忽略），並以純 Decimal 引擎 `tools/btcdom_backtest.py` 跑完 11 組對照（`2022-04-01` 至 `2026-12-01`，10,230 根 4H）。實證結論：全期 Sharpe 僅 `0.036–0.339`、MDD `43.39%–89.95%`，正報酬主體（71%–89%）來自資金費套利，未達擴充核心為多合約的門檻，**維持 P8 單合約底線不變**。完整數據與反例見 `docs/reports/2026-12-02-btcdom-五軸實證研究報告.md` 與 `reports/btcdom-research-20261202/results.json`。
  - **開箱核心策略四大引擎 5 年真實數據大考（2026-12-02，未經獨立驗收，`tools/core_engines_eval.py`）**：於同份 OKX 11 檔 4H 近 5 年真實資料＋真實資金費率完成 14 組引擎＋7 組開箱套餐橫評（`docs/reports/2026-12-02-開箱核心策略五大引擎實證研究報告.md`、`reports/core-engines-20261202/results.json`，單元測試 `test_core_engines_eval.py` 8/8 PASS）：
    - **立刻零改核心可上線**：`E1a`（BTC 單幣 `tsmom-multi`，既有 `catos/research_daily.py`）4 年 `+69.28%`（CAGR `+14.38%`）、MDD `17.27%`、Sharpe `0.844`、4 年全正（2026 跌 `-30.4%` 仍賺 `+5.52%`），成本翻倍仍 `+61.46%`。
    - **最值得優先升級（層級 2 單幣現貨＋永續）**：`E2a`（BTC 現貨＋永續長駐資金費套利）4.67 年 5 年全正、月勝率 93.0%（4 年窗 95.8%）、MDD `0.17%–0.46%`、Sharpe `8.11–9.47`、與趨勢策略相關係數 `-0.014`；合併 `E1a` 成極簡雙核心 **`P6`** 4 年 `+48.89%`（CAGR `+10.69%`）、MDD `8.95%`、Sharpe `1.089`、4 年全正。
    - **次優先升級（層級 1 一帳戶多幣獨立 Bot）**：`E1f`（9 幣 Donchian 集成）9/9 全幣正報酬、MDD `10.49%`、Sharpe `1.098`；三核旗艦 **`P7`**（40% 套利 + 30% 9 幣 TSMOM + 30% 9 幣 Donchian）4 年 `+37.69%`、MDD 僅 `5.07%`、Sharpe `1.330`、Calmar `1.679`、4 年全正。
    - **封存／保留**：BTCDOM `O4` 雙腿退現金版 4.67 年虧 `-41.88%`／`-32.20%`（徹底結案）；10 幣 14D 跨截面動能 4.67 年 `+215.85%` 但相位與手續費敏感，已於下方「全週期、10 幣與 Maker 大考」補測 7 相位改良版。
  - **全週期 × 10 幣種 × Maker 限價微結構實證大考（2026-12-02，未經獨立驗收，`tools/full_matrix_backtest.py`、`tests/test_full_matrix_backtest.py` 6/6 PASS）**：完整報告 `docs/reports/2026-12-02-全週期多幣種與Maker實證大考報告.md`、原始 JSON `reports/full-matrix-20261202/results.json`、一頁精華分享頁 `outputs/exports/2026-12-02-策略實證結論.html`。關鍵結論：
    - **為何短週期不能無腦改 Maker**：OKX LV1 一般用戶 Maker 仍收 2 bps（負返傭門檻 VIP6+），連 100% 理想 Maker 在 5m/15m 仍有 7/8 策略虧錢、1H 6/8 虧錢；連 0% 免費手續費突破策略仍虧（5m Donchian `-12.8%`、15m `-36.4%`）；真實 Post-Only 限價單遇嚴重逆向選擇（15m/1H/4H 突破成交組 vs 踏空組後 5 根落差達 `-74` 至 `-293 bps`），4H 10 幣 Donchian 真實限價 `+23.8%` 反輸 Taker `+24.6%`，BTC 4H `dcm_fade` 純限價停損更卡倉爆倉（LIQ）。
    - **跨截面 7 相位每日交錯＋Maker-Chase 升級成功**：揭穿舊單相位星期運氣落差高達 214%–339%；抽乾運氣後 28D 淘汰（`+4.6%`），但 **14D 7 相位交錯＋Maker-Chase** 手續費砍 57%，4 年 `+84.89%`（Sharpe `0.73`、MDD `22.5%`）、4.67 年 `+155.32%`（Sharpe `0.90`）；Top3/Bot3 MDD 壓進 `19.2%`。
    - **BTC 套利與 10 幣資金費拆解＋5 幣真實雙腿現貨基差實測（Matrix E，`spot_carry_5coins.json`）**：補抓 `DOGE-USDT`、`LINK-USDT`、`ETH-USDT`、`XRP-USDT` 近 5 年現貨 4H（各 10,950 根、0 缺口）完成 5 幣完整雙腿（1x 現貨多＋1x 永續空，含基差、手續費與借貸息）實測：歷史最大 4H 正基差 `+39` 至 `+51 bps`（不構成爆倉主因）；**DOGE 雙腿 4 年 `+39.02%`（4.67 年 `+41.67%` 5 年全正、MDD `0.38%/1.23%`）居首**，LINK `+29.96%`、BTC `+29.34%`（MDD `0.16%`、Sharpe `9.70`）、XRP `+29.12%`、ETH `+27.55%`（ETH/XRP 在 2022 熊市倒貼 `-3.40%/-2.33%`）。**冠軍收租組合為「3 幣精選 BTC/DOGE/LINK（Maker-Chase）」**：4 年 `+32.77%`（MDD `0.26%`、Sharpe `9.39`）、4.67 年 `+34.06%`（5 年全正、Sharpe `7.98` 勝過單 BTC 與 5 幣全包）；長駐 10/10 勝開關版，2x 成本、3x 利率（年化 ~10.5%）與 0.80 折算／5% MMR 壓力皆 0 爆倉（DOGE 最低緩衝 `13.56%` 須守再平衡）；**BNB（`-7.9%`）、TRX（`-7.0%`）與 SOL（2022 倒貼 `-39.0%`）列收租黑名單**。
    - **4H Dual Thrust 黑馬審計**：10 幣 4 年帳面 `+107.83%`（8/10 勝），但參數鄰域對 `k` 極度尖峰敏感（`k=0.3` 崩至 `+2.94%`、`k=0.7` 崩至 `+13.46%`）且單幣 MDD 31%–65%，列 B 級觀察、不直接入主力。
  - **廢除 CatOS Lite 分叉、收斂回唯一正統 `CatOS`（`127.0.0.1:8770`）並預設搭載四大實證策略（2026-12-02，經 Claude Opus 5.5 `xhigh` 三輪跨家唯讀獨立驗收 `PASS WITH OBSERVATIONS`：0 P0 / 0 P1）**：
    - 依使用者明確更正（「不應該新創 CatOS Lite，要跟 CatOS 一模一樣的介面然後預設有這些策略」），刪除獨立 5 頁簡陋前端（`frontend/cat-os-vite/src/lite/**`、`lite.html`、`vite.config.lite.ts`、`start-lite.bat`），封存 GitHub 公開倉 `b40609/CatOS-Lite`（保留本機 `C:\dev\CatOS-Lite` 備份），並將 v3/Cut2 四大實證策略與全倉疊加引擎（`catos_lite/`：任意本金百分比制、三檔全倉疊加預設 `2.0x / 3.0x / 4.0x`、三幣現貨＋永續資金費收租＋方向三核單一寫入者拆帳對帳、雙向 30%／單幣 40% 現貨賣不掉硬壓測、共用 fail-closed Kill-Switch、`OkxDemoBroker` 寫前委託意圖與嚴格倉位歸屬對帳、專用子帳戶金鑰 `~/.catos/okx-demo-portfolio.json` 與主線單幣 Bot 同 `uid` 空倉雙重攔截、日損鎖存人工解除保留同日基準、70/30 零洩漏樣本內 3×3 參數高原優化、`strategies/` 白名單 AST＋sidecar 鎖＋雙跑冷重啟一致性核准）掛載至 `catos/workspace_api.py`（`/api/portfolio/*`，含跨站 `Origin`/`Sec-Fetch-Site` 攔截與測試暫存完全隔離）。
    - 跨家獨立驗收報告：`reports/2026-12-02-catos-unified-4core-v3-{acceptance,recheck,recheck3}.md`（第 1、2 輪抓出之外部倉位歸屬、主線單幣 Bot 同帳戶衝突、共用 Kill-Switch fail-closed、`/demo/rearm` 快照與保留同日基準、部分成交遇 `UNKNOWN` 保留成交量與預檢自動補查對帳等全數根治，22/22 攻擊測試通過；殘留觀察：送單逾時且從未抵達 OKX 之 `UNKNOWN` 維持保守阻斷需人工確認，以及 v3 三檔全倉疊加預設倍率 `2.0x / 3.0x / 4.0x` 待使用者正式拍板是否納為長期模擬盤基準）。
    - 正統 `CatOS` 七大核心頁面（`#/` 系統總覽、`#/strategies` 策略中心、`#/demo-bot` OKX 模擬盤、`#/bots` 本機模擬、`#/risk` 風控中心、`#/backtest` 歷史回測、`#/optimization` 參數優化）維持 100% 原生 `AppShell` 視覺與既有單策略研究相容性，開箱即預設呈現並驅動四大實證策略組合。
    - 3 個模擬盤排程（`CatOS-DemoBot-Guardian-5m`、`Autostart-5m`、`Run`）已由使用者寫入 `LogonType=S4U` 生效，依決策暫維持 `Disabled`，待新模擬盤正式啟動後對接啟用。
  - **P0 開箱核心策略落地與 P1 雙腿對沖設計提案（2026-12-02，未經獨立驗收）**：
    - **P0 `core-tsmom-1d` 落地（`strategies/core-tsmom-1d/`）**：有限視窗（366 根 1D UTC，60 日有限樣本標準差、零 EWMA）多尺度波動目標時序動能（30／91／365 日，25% 年化波動目標、硬限 45% 單幣曝險以對齊 CatOS `0.50x` 風控、20% 再平衡緩衝帶），新增兩份部署設定 `catos/deployment_profiles/core-tsmom-1d-btc-5k.json`（5 張／5,000 USDT）與 `core-tsmom-1d-btc-10k.json`（10 張／10,000 USDT），並納入 `.gitignore` 白名單與前端 `/strategies` 唯讀目錄（`127.0.0.1:8770/api/research/catalog` 已即時呈現 12 個策略）。
    - **1D UTC 週期與預熱翻頁擴充**：`strategy_approvals.TIMEFRAMES_MS`、`research_datasets.BAR_MS`、`okx_demo.DemoClient.BARS`（`86_400_000: "1Dutc"`）與前端 `research-strategies.ts` 補齊日線支援；`okx_demo.DemoClient.closed_candles` 保留 `limit <= 299` 原單頁路徑，對 `299 < limit <= 512` 以 `after` 游標往回翻頁（仍只呼既定白名單 `/api/v5/market/candles`，最多 4 頁；OKX 官方上限為最近 1,440 根，**12-02 切換前後完成模擬盤唯讀檢查，取得連續 366 根已收盤 UTC 日線**）；`local_sim_replay._observe_replay` 對日內 `<1D` 完全沿用 R4 台北 00:00 合成基準，對 `>=1D` 改採「當日首根已收盤觀測建立台北日基準（R1 語義）」（註：1D 重播每日僅 08:00 台北單一觀測點，不含盤中 1m，故盤中日損 Soft/Hard 保護須靠實跑 `demo_bot.py` 每分鐘盤中巡檢與 P6 10% 條件停損）。
    - **5 年真實 1D 隔離重播＋逐筆 0 誤差＋位元組重複性驗證**：以 OKX 5 年真實 BTC-USDT-SWAP 聚合 1,824 根 1D UTC K 線（366 預熱＋1,458 評估日）於隔離暫存根跑完 `5k`（284 腿／221 合併／63 反手，期末權益 `7734.806834` USDT，0 拒單，`fill_digest=dd23db88…`）與 `10k`（275 腿／209 合併／66 反手，期末權益 `15477.6150475` USDT，0 拒單，`fill_digest=d6e0e103…`），兩組 10/10 一致性檢查全過（誤差 0），且 `5k` 650 根重複重播 `compare_repeat` 位元組全數相同。
    - **P1 設計提案**：已產出 `docs/p1-spot-swap-carry-proposal.md`（層級 2 單幣現貨＋永續對沖執行層，採 R4 專用 `acctLv=3` 子帳戶＋獨立 `pair_state.sqlite3`、零 Virtual Lots、不改單合約帳本 schema 7），使用者已同意五項建議。階段 0 等專用子帳戶就緒後執行。
  - **驗證**：後端 `1054/1054 OK`（含新增 `test_okx_demo.ClosedCandlesPaginationTests` 與 `test_strategy_folder.OfficialExampleFoldersTests` 日線重播測試）、前端 `typecheck` 0 錯、`test` 36/36、`build` 成功（`dist/assets/index-BL2PhHvh.js`）、`simulation_integration_test` 14/14 PASS。
- **專業版即時公開行情與四大外網情報工作台落地（2026-12-02，使用者「2.同意所有建議與授權」「3.同意建議 可以開工」，純公開唯讀情報與前端介面，未經獨立驗收）**：
  - 後端新增 `catos/live_intel.py`（掛載至 `catos/workspace_api.py`，零金鑰、記憶體 TTL 快取、超時與降級保護，不碰憑證、帳本與下單），提供 6 組即時公開端點：`/api/pro/live/okx-market`、`/api/pro/live/candles`（5m–1D + 即時資金費率/OI，外網斷線自動降級本機歸檔）、`/api/pro/live/options`（Deribit + OKX OI，計算 GEX / Call Wall / Put Wall / Gamma Flip / Max Pain / PCR）、`/api/pro/live/hyperliquid`（235 檔鏈上永續 + OKX vs Hyperliquid 跨所費率套利）、`/api/pro/live/macro`（FRED 7 條流動性與利率序列循序抓取 + CFTC CME 比特幣期貨 156 週 COT）、`/api/pro/live/us-stocks`（Yahoo Finance 4 大指數、7 檔加密概念股、11 大板塊 RRG 輪動）。離線單元測試 `tests/test_live_intel.py` 5/5 PASS。
  - 前端串接：`#/pro-chart` 預設改走 OKX 即時公開行情（支援 `5m/15m/1H/4H/1D`、OI/成交額/結算倒數、一鍵切回本機歸檔、斷線誠實橘色降級條）；`#/radar` 支援 OKX 即時報價疊加與新增「OKX 全市場熱門 Top 20」分頁；`#/intel-hub` 升級為 4 大真實即時情報工作台（`live-intel-panels.tsx` 含 52 週淨流動性 SVG、26 週 COT 雙線圖、履約價雙向 GEX 條圖、跨所費率套利表、11 大板塊 RRG 四象限散點圖）＋既有「精簡版模組篩選器」。
  - 維運與清理（2026-12-02 核准執行）：實發 OmniKeep 端到端測試告警成功（`telegram=1, web_push=2`）；刪除無引用草稿 `frontend/cat-os-vite/public/palette-pick.html`（已核對與版控備份位元組一致）；清除 111 個舊 `outputs/workspace-w6/w8-fixture-test-*` 暫存測試夾；歸檔 54 個綁定已刪除暫存 DB 的孤兒測試鎖檔至 `outputs/cleanup-backup-20261202/orphan-locks/`（保留 43 個現存／正式鎖檔不動）；S4U 排程升級因非系統管理員權限須由使用者於管理員 PowerShell 執行一行指令。
  - 驗證：後端 `1077/1077 OK`（`454.2s`）、前端 `typecheck` 0 錯、`test` 39/39（含 `check:tokens`）、`build` 成功、`simulation_integration_test` 14/14 PASS、隔離埠真瀏覽器桌機 Chromium (`1280x800`) 與行動端 WebKit (`390x844`) 7 頁/分頁全過（0 console/page/HTTP 錯誤、橫向溢位 0px、手機輸入框 `>= 16px`）。`127.0.0.1:8770` 已平滑重啟上線（PID `9548`，`restart_required: false`），現場 BTC 日線 Bot（PID `9804`/`47208`，`c901dc07…`）零干擾。
- **M1 接 OKX 模擬盤**：程式完成、在模擬盤實測、獨立驗收通過（有觀察）。使用者 11-17 已核准正式設定並啟動正式 Bot，見下方「正式 Bot」。

| 步驟 | 內容 | 狀態與證據 |
| --- | --- | --- |
| 1 | 模擬盤用戶端、`demo status` | 完成。桌面金鑰檔第 2 組可用（子帳戶、讀取＋交易、net_mode）。讀到 5,000 USDT |
| 2 | `demo first-order` 開倉再平倉 | 完成。ordId 4105011010260422656／4105011044586606592，權益變化等於成交損益加手續費 |
| 3 | 策略 Bot `demo bot`，逐根 K 線經 Supervisor 下單 | 完成。11-16 用隔離核准跑 5m：買 1 張，ordId 4105099728749056000，12 筆成交全部入帳。11-17 修正後又跑一次：買 1 張，ordId 4105945336137371648 |
| 4 | Kill／Hard 在模擬盤平倉 | 完成。11-16 Kill 後 4 秒平倉（ordId 4105108293048061952）；11-17 修正後同樣 4 秒平倉（ordId 4105971616673157120，14 筆成交），部位 0 |

## 正式 Bot（2026-11-17 起）

- **2026-12-02 日線交接**。使用者核准 BTC 日線 5,000 USDT 設定（核准編號 `bf837041602b4ed2d46240b823f7c83a`）。15m Donchian 收到正常停止請求並以 `operator_stop_file` 空倉結束。停止前後分別核對舊帳本部位 0、未結清委託 0，OKX Demo 帳戶部位、掛單與條件單均為 0，權益 4961.139984730466 USDT。日線 run `c901dc07901d44218c4fc5d56153c64c` 於台北時間 10:34 完成 366 根日線預熱，`/api/workspace/demo-bot` 可查目前狀態。排程讀取新設定，`--dry-run` 實測回傳 `skip / already_running`，沿用 10% 保底停損。
- **2026-12-02 本機介面模擬盤核准與啟動落地（使用者「同意新增介面核准，CLI 保留給進階用戶」）**：
  - 後端新增 `catos/demo_bot_control.py`（`GET /api/workspace/demo-bot/deployable`、`POST /preflight`、`POST /approve-and-start`、`POST /runs/{run_id}/stop`、`POST /approvals/{approval_id}/revoke`），並於 `catos/strategy_approvals.py` 加上併發 sidecar `.lock` 檔案鎖（與 CLI 共用同一條雜湊鏈）及 `catos/demo_bot_view.py` 補上 `next_decision_at_ms`。
  - 前端新增 `demo-deploy-drawer.tsx` 與 `demo-bot-schedule.ts`，串接 `#/strategies`（每張可部署策略卡直開「啟用模擬盤」抽屜，核准清單支援介面撤銷）與 `#/demo-bot`（空狀態引導、啟用／切換策略、安全停止 Bot 不強制平倉，以及醒目顯示下一次策略判斷台北時間與倒數）。
  - 安全與防呆：限定 `127.0.0.1`、同源 Origin、`X-CatOS-Instance`／`X-CatOS-Build`、5 分鐘一次性 `preflight_token`、本人輸入「啟動模擬盤」確認字、送出前二次核對磁碟 sha256／核准狀態／Kill-Switch／運行中 Bot，代理仍不得代按（見 `AGENTS.md` 紅線與 P1）。
  - 跨家唯讀審查（Claude Opus 5.5 xhigh）：`PASS WITH OBSERVATIONS`（0 P0、2 P1、11 P2）；兩項 P1（前端改設定 180ms 視窗內舊憑證未清空、INVARIANTS P1 文案衝突）與 5 項關鍵 P2（沿用核准遭撤銷禁悄悄新建、預檢免取 OS 鎖、600ms debounce、停止／撤銷彈窗防誤點暗幕關閉、單策略預設失敗容錯）已全數修補並重驗通過；其餘 P2 觀察（如啟動 nonce 與 `run_in_threadpool` 細化）列為後續維護改善。

- **2026-11-27 04:22 台北已重開**：新 run `outputs/okx-demo-bot/16330199a3cc4766adaf18e39726a5f1`，沿用正式設定（15m、Donchian 192／48、1 張、`--disaster-stop 10%`），預熱 192 根完成、空倉運行中，每分鐘更新 `heartbeat.json`。重開前已以 `demo status` 唯讀確認模擬盤空倉、0 掛單、0 條件單。
- **前一個 run `d7a712eb…` 停擺紀錄**：2026-11-19 14:46 台北啟動，於 **2026-11-20 10:14** 台北因手動重開機（系統事件 1074；同日 14:20、14:22 又重開兩次）中斷，最後一根 K 線為 11-20 10:00（第 269 根，帳本空倉、0 筆成交）；11-27 新 run 啟動時已自動將其 `status.json` 標記為 `stopped`（`process_lost`）。測試 run `5ff76d05`（11-19 換回正式設定前以固定 tag 只減倉市價單平倉）帳本少記最後一筆平倉，不會再接續。
- 使用者本人核准：`approval_id=10d7846fe1adfef05a5e25825c7d884d`（15m、Donchian 192／48、1 張、本金 5000）。
- 第一筆成交是 P6 條件單在模擬盤的第一次實測：看 `events.jsonl` 的 `protection`／`protection_alert` 事件，並在 OKX 網頁核對條件單（觸發價、方向、整倉）。
- P6 模擬盤實測（2026-11-18 13:33，`python -m catos.cli demo protection-check`，紀錄 `reports/okx-demo-protection-check/1794979993705.json`）：等 Donchian 成交太慢，改成一次性實測。Bot 以 stop.request 停下（空倉），用 Bot 同一個轉接層開最小張數 0.01 張，均價 64820。結果：
  - 掛單：`order-algo` 回的欄位和程式照 SDK 寫的一致（`state`、`side`、`slTriggerPx`、`slTriggerPxType=mark`、`slOrdPx=-1`、`closeFraction=1`、`reduceOnly="true"`、`sz` 空字串、`tag` 保留），轉接層判定 LIVE、價格 58338 相符。
  - 改價：`amend-algos` 成功，algoId 與 algoClOrdId 不變，價格改到 57041.6。
  - 平倉後 OKX 自動撤掉整倉停損（第一次查就是 canceled）；`order-algo` 仍回這張單（code 0，不是 51603），`orders-algo-history` 的 canceled 也有；轉接層判定 CANCELED。結束時空倉、沒有條件單。
  - 觸發（2026-11-18，`demo protection-check --trigger`，紀錄 `reports/okx-demo-protection-check/1794980390196.json`）：把觸發價設在現價附近讓 OKX 觸發。`order-algo` 回 `effective`，`orders-algo-history` 的 effective 也有，轉接層判定 TRIGGERED，觸發後部位 0。觸發後 OKX 會把 `sz` 填上成交張數，所以「被改成部分張數」只看 `slOrdPx` 與 `closeFraction`。
  - 沒測到：觸發失敗、幾小時後的查詢結果、改單被拒。
- 獨立存活監看（Guardian）與唯讀核對（2026-11-27）：共用存活規則在 `catos/demo_bot_liveness.py`（`status.json` 逾兩根 K 線未更新判 `bars_stalled`、`heartbeat.json` 逾 5 分鐘未更新判 `process_lost`）。Windows 工作排程器 `CatOS-DemoBot-Guardian-5m` 以使用者帳號每 5 分鐘執行 `tools/demo_bot_guardian.py`，逾時或非人工停止就跳 Windows 本機通知並寫入 `outputs/demo-bot-guardian/alerts.jsonl` 與 `last_check.json`。另有 `.venv/Scripts/python.exe tools/demo_bot_watch.py`（依成交重算均價與停損價，已納入 `stalled` 判定與 `bars` 指紋；舊的每小時 T3 排程於 11-20 17:55 最後一次執行後已清空停用，不再由 AI 對話輪詢）。
- **告警接手機、自動接續、審查 P1 修補（2026-11-27，使用者核准 3A）**：用法與限制寫在 README「沒人看著的時候」。
  - Guardian 多看四件事：有部位但 OKX 上沒有已確認的保底停損超過 3 分鐘（新 Bot 看心跳裡的 `protection`，11-27 04:22 啟動的這個舊程序從 `events.jsonl` 推導）、人工停止但留倉（提醒一次）、不是最新資料夾但仍寫 running 的 run、自動接續排程超過 15 分鐘沒跑。Guardian 自己出錯（含 `catos` 匯入失敗）也會告警。
  - 告警管道：本機 Windows 通知＋OmniKeep（`tools/demo_bot_notify.py`，設定在 `~/.catos/owner-alert.json`）。2026-12-02 已依使用者核准實發端到端測試告警，回報 `omnikeep:line=0,telegram=1,web_push=2` 送達通過（CatOS 全程未讀 OmniKeep 設定或金鑰）。
  - 自動接續：`CatOS-DemoBot-Autostart-5m`（閘門）＋`CatOS-DemoBot-Run`（Bot 自己的排程）。只有程序不見、啟動沒跑起來、讀不到 OKX／K 線沒到這幾種才啟動，固定 `--disaster-stop 10%`；風控停機、Kill-Switch 與其他原因只告警。**實際由排程把 Bot 帶起來這條路還沒走過**（現場 Bot 一直活著，不能為了測試把它停掉）；走過的是閘門對現場判定「已在跑」、Bot 排程被手動觸發時同樣判定不啟動。
  - 開新的 run 沒寫 `--disaster-stop` 會拒絕啟動（`disaster_stop_required`），要 0 明寫 `0%`。
  - 現場 Bot（PID 44708，11-27 04:22 啟動）跑的是修補前的程式，這輪沒有重開它；心跳帶停損狀態、Kill 清倉不重入要等它下次重開才生效。
- 帳戶紀錄 `~/.catos/okx-demo-accounts/dfa73b44….json` 在 11-17 11:21 新建，之後的 run 沿用。
- 看狀態：讀 run 資料夾的 `status.json`、`heartbeat.json`、`events.jsonl`。停止：Ctrl+C（部位保留）、run 資料夾建 `stop.request`，或 `kill engage`（會平倉，之後要使用者解除）。
- 重新啟動：`.venv\Scripts\python.exe -m catos.cli demo bot --profile catos\deployment_profiles\core-tsmom-1d-btc-5k.json --disaster-stop 10%`。有部位時會接續同一個 run（限制見「已知缺口」）；接續時若未指定 `--disaster-stop` 會自動沿用 manifest 的比例，要撤掉須明示 `--disaster-stop 0%`；核准仍有效就不用重做。

## 模擬盤測試 Bot（2026-11-18）

- 使用者 11-18 要求不要等 192 根突破，改用測試設定 `catos/deployment_profiles/donchian-breakout-5m-4-2-test.json`（5m、Donchian 4／2、1 張；使用者核准 `fb96d4c18d067e102efcc88a57c3aed7`），`--disaster-stop 10%`。測試期間正式 Bot 停著。
- 實測通過的完整流程：開倉 → Bot 掛保底停損 → 出場 → OKX 自動撤停損、帳本清空（run `7a08ab81`）；反手：平空 → 開多 → 新停損 56440.26（賣出、mark），舊停損已撤，OKX 部位 1、均價 62711.4 與帳本一致（run `5ff76d05`，11-19 01:00 台北）。
- 測出並修好的問題：Futures 模式保證金率讀錯讓反手只平倉（見已知缺口「保證金率」）；出場成交的腿名稱標錯（`51ec30b3`）；反手只平倉時加記被哪道閘門擋（`3520f4b4`）。
- 11-19 已換回正式設定（見上節）。測試 run `5ff76d05` 共 23 筆成交、反手多次都正常。測試設定的核准 `fb96d4c1…` 已於 2026-11-23 由使用者撤銷（紀錄 `b3f5500f…`）。

## M1 獨立驗收（2026-11-17）

- 第一輪 FAIL：`reports/okx-demo-m1-acceptance-20261117/acceptance.md`。下單出口、UNKNOWN 不重送、成交入帳、憑證、Decimal 都通過。不通過的是四個缺陷：
  - D1：清倉途中讀取失敗一次就放棄，部位留著。
  - D2：Soft／Hard 鎖存與當日基準只存在單次 run，同日重啟就重設。
  - D3：沒看其他合約的部位。
  - D4：同一個帳戶可以同時跑兩個 Bot。
- 修正：
  - D1：讀 OKX 會退避重試，清倉中重試約 2 分鐘。
  - D2：帳戶紀錄放在 `~/.catos/okx-demo-accounts/`，存當日基準與 Soft 鎖存，重啟和換 output root 都沿用。紀錄遺失或損壞就拒絕啟動。Soft 只能由使用者用 `demo rearm` 解除。Hard 會寫入共用的 Kill-Switch 紀錄，來源是 `demo-bot`。
  - D3：讀整個帳戶，其他合約有部位或掛單就視為陌生部位。
  - D4：用 OKX uid 的檔案鎖，一個帳戶只能跑一個 Bot。
  - 另外依觀察補了幾項：有部位時每分鐘看一次帳戶；等 K 線期間也檢查 Kill；反手的第二腿被 Soft 擋下時以空倉繼續跑；只允許 BTC-USDT-SWAP；手續費不是 USDT 就不結清；清倉失敗時 CLI 回 2。
- 第二輪重驗 PASS（有觀察）：`reports/okx-demo-m1-acceptance-20261117/recheck.md`，D1～D4 都用驗收者自寫的情境重現過。這輪找到 N1（帳戶檔被刪除會當成首次建立）與 N2（帳戶檔跟著 output root 走），已依上面的方式修正。
- 第三輪重驗 PASS（有觀察）：`reports/okx-demo-m1-acceptance-20261117/recheck3.md`。N1、N2 修好，D1～D4 沒有回歸，沒有新缺陷。之後依觀察 O1～O4、O6 補了以下幾項，只有開發者自測：
  - 第一次寫帳戶紀錄失敗時不留下鎖檔。
  - 建 run 失敗會關掉 log。
  - 關閉 Supervisor 失敗時仍會釋放鎖。
  - Ctrl+C 後 `status.json` 寫成 stopped／interrupted。
  - 啟動被拒時附上處理提示。
- 還沒處理的觀察：
  - O5：任一帳戶檔損壞時，`demo rearm` 整個停下。
  - O7：少數啟動例外仍會印 traceback。這時鎖已釋放，也還沒下單。
- 驗證：後端整套與前端四項檢查見 commit 訊息。

## 代理決定（可推翻）

- 帳本沿用 local-sim 的資料庫結構與標籤，不改 schema；實際交易所記在 run 的 manifest。
- P1 核准涵蓋模擬盤 Bot，只認 2026-11-16 之後的核准。
- 錯過後補處理的 K 線只更新策略狀態，不下單。接續 run 也一樣：停下期間的 K 線只補進策略，只有最新收盤的那根可以下單（可能在收盤後最多 15 分鐘才執行）。
- 接續 run 最多補 299 根 K 線（OKX `market/candles` 一頁），更長就不接續，不新增 `history-candles` 端點。
- 接續時，使用者停機期間做的 `demo rearm` 也套用到接續的帳本（虧損仍超過 Soft 時不解除）；只認 run 停下之後的 rearm，沒有就維持鎖住並把帳戶紀錄補回（獨立驗收 E1）。
- Hard 寫入 Kill-Switch 紀錄、Soft 跨日也保持鎖住：原屬代理決定，2026-11-17 使用者確認保留。上實盤或加大張數前再談是否改成「隔天自動解除＋累計虧損上限」。
- 入金會掩蓋虧損：外部資金流在模擬盤階段不分類（使用者 11-16 第 3 題），模擬盤上不要入出金。

## 已知缺口

- 接續 run 的限制：帳戶紀錄只記最後一個 run，11-17 之前開的 run 沒有這筆紀錄，帶部位停下時仍要先平倉；接續的前置步驟（查舊委託、等舊委託期限）最壞約 2 分鐘不檢查 Kill-Switch，期間不送新單；Bot 停著時按 Kill 不會平倉；接續只比對張數，停機時手動平倉再開同樣張數分辨不出來；補進策略的 K 線上的反手或出場訊號不補做，部位要等下一個訊號才回到和策略一致；程序被直接殺掉後再接續，`fills.json` 會少算（帳本完整）；部位為 0 時若寫 Soft 到帳戶紀錄失敗，重開是新的 run，Soft 鎖住會遺失（同一天虧損仍超過 5% 時下一根會再鎖；重驗觀察 O1）；查不到結果的舊委託（OKX 回「不存在」）會讓接續停下，要手動處理；OKX 已空倉時可加 `--new-run` 開新 run（舊帳本保留、不結清）。
- 跨家第二意見（2026-11-18，Gemini 4 Hydrogen xhigh，P6 與反手只平倉各一份唯讀審查）：主控逐條核對後，有 3 條成立並已修（`tests/test_demo_bot.py` 的 `ReviewFixTests`）。獨立驗收（Claude Opus，`reports/gemini-review-fixes-acceptance-20261118/acceptance.md`）PASS，找到 D1（撤單後查一次查不到就停止輪詢）與觀察 O1、O2；Gemini 同時做的第二意見也找到 D1、O1，另外還有「對帳時第一次出現的告警沒寫事件」。這四項都已修，窄範圍重驗 PASS、沒有新發現（`recheck.md`）。當時正式 Bot 已於 11-18 13:24 重開用上這些修正：
  - 已結束的保底停損用 `order-algo` 查不到（51603）時，帳本會一直「待確認」、之後不能開倉。現在撤單與查詢時改查 `orders-algo-history`（使用者 11-18 授權）。只查每種狀態最近 100 筆。11-18 模擬盤實測（見下方「P6 模擬盤實測」）：平倉後 OKX 會自動撤掉條件單，已結束的條件單幾秒內 `order-algo` 仍查得到（code 0、state canceled），history 也查得到；幾小時後 `order-algo` 是否改回 51603 仍待驗證。
  - 部分成交後被撤：以前會直接停下、不記成交、不掛停損。現在記帳、對帳、掛停損之後才停下（`order_partially_filled:canceled`），重開會接續。
  - 改條件單被 OKX 拒絕（51xxx）時，以前會被當成「沒回應」，提示來回跳；現在單子還在就記成「被拒」、下次檢查重試。撤條件單遇到 51xxx（例如剛好已撤）改成接著查結果。
  - 核對後不成立：`closeFraction` 和 `reduceOnly` 並存會被拒（OKX 文件寫 net 模式必須帶 `reduceOnly=true`）；對帳拿帳本比帳本（`demo_bot.py` 先比對 OKX 列出的條件單）；接續時同一次呼叫撤舊單又掛新單、跳過對帳（第二步會因為還沒對帳被拒，下一次檢查會補上）；停損觸發的瞬間加倉（這份部署的目標只有 -1、0、+1）。
  - 當時成立但沒修的 6 個少見情況，11-18 使用者要求修（「做第 2 項、修那 6 個少見情況」），已修，測試在 `tests/test_demo_bot.py` 的 `RareCaseTests` 與 `tests/test_execution.py`。獨立驗收（Claude Opus，`reports/rare-cases-acceptance-20261118/acceptance.md`）FAIL 在 D1（見第 6 項），修好後窄範圍重驗 PASS（有觀察，`recheck.md`）。Gemini 第二意見（`gemini-second-opinion.md`）也找到 D1，另外找到 O4（見下），已修，窄範圍重驗 PASS（`recheck-o4.md`，21 個情境修前修後逐項相同）：
    1. 平倉單結果不明時停下、重開時 OKX 已空倉：以前開新 run，舊委託永遠沒結清。現在帳本有沒結清的委託就接續那個 run 先查清楚；不能接續（核准或設定改過、停太久、讀不到）就開新 run，並在新 run 寫 `previous_run_unsettled` 事件；啟動指令加 `--new-run` 可強制開新 run。
    2. 決策到送單之間風控改變（epoch 變了）：以前只減倉意圖一律作廢、Bot 停下。現在只要目前狀態仍核准這筆減倉、且不是 FLAT（FLAT 走清倉流程）就送出；加倉照舊作廢。測試時另外發現：Soft 剛好在反手決策後鎖住時，反手的平倉腿也被作廢、Bot 帶著部位停下；改成平倉腿照送、開倉腿照舊被擋（同 11-17「反手被擋時至少平倉」）。
    3. 條件單在 OKX 上被改成限價或部分張數：以前看不出來。現在看 `slOrdPx`／`closeFraction`，以及 live 狀態卻有 `sz`（驗收 O1；真實改單長什麼樣待驗證），被改過就記 `protection_altered`、視為未確認、禁止加倉，請使用者到 OKX 撤掉，Bot 下次檢查重掛。
    4. 只改觸發來源（價格不變）的改單：以前第一次查詢就當完成，現在要查到觸發來源也一致。
    5. OKX 回空的觸發來源：以前是程式錯誤，現在當成 OKX 預設的 last（請求端文件如此，回應端待驗證），會被改回 mark。
    6. 接續時新比例裝不上：以前該次檢查仍用舊比例掛或改單。第一版改成「不掛不改、之後再裝」，驗收 D1 指出空倉時 OKX 會自動撤掉停損，帳本就不擋加倉，反手會開出沒有停損的部位；改成和全新啟動一樣直接停下（`protection_config_failed`），部位與 OKX 上已確認的條件單都留著。
    - 驗收其他觀察：被改過的條件單使用者不撤，帳本一直「不確定」，空倉重開會被 `contract_not_flat_at_start` 擋（O3，維持；a7f89789 起只寫 `protection_altered`，不再另外顯示「OKX 沒回應」的告警）；反手決策後立刻變 FLAT 時 Bot 以 `dispatch_returned_nothing` 停下、不清倉，既有行為（O4）；`--new-run` 不讀舊帳本的 Soft 鎖住，只在當初寫帳戶紀錄失敗時有差（O5，維持，已寫進 `--new-run` 說明；另補上 `risk_flat` 的停下提示）；讀不到上一個 run 時改成寫 `previous_run_unreadable` 事件（O6，已改）。
    - Gemini O4（修之前就有）：接續時上一次 run 留著沒確認的停損請求，而且停機期間漏了 2 根以上 K 線時，兩步保護處理（先確認舊的、再撤掉或改掛）會讓帳本停在「待對帳」，補 K 線時 Bot 以 `failed` 結束（沒有下單）。改成看帳本有沒有被標記待對帳，而不是只比對前後有沒有停損（`ResumeProtectionMarkTests`）。Gemini O1 的 `pause` 狀態也算進「有張數＝被改」。
    - 重驗觀察 O7：已實測（11-18 17:00，`reports/okx-demo-protection-check/1794992422997.json`）。`orders-algo-pending` 列表裡整倉停損是 `sz` 空、`slOrdPx -1`、`closeFraction 1`，`altered_stop` 判定沒被改，不會誤報。protection-check 之後每次都記這份列表。
- 保底停損（P6）的限制：掛、改價、平倉後自動撤單、觸發（effective）已在模擬盤實測（上方「正式 Bot」的 P6 模擬盤實測）；觸發失敗沒有實測；OKX 觸發後 Bot 只停下，不把那筆平倉補記進帳本（使用者 11-17 選「停下並提示」）；陌生委託只查 SWAP 的四種條件類委託（conditional／oco／trigger／move_order_stop），冰山與時間加權委託沒查。
- 保底停損的其他限制：建立或撤單請求沒送到 OKX 時，帳本一直「不確定」，這個 run 之後都不加倉（出場與清倉不受影響），要等空倉重開，提示裡的「會繼續查」不會有結果；停損觸發但沒完全成交時 Bot 只停下說明、要使用者手動平倉（帳本已對不上，不判斷 Hard）；查詢故障期間觸發，停下原因會是 `position_mismatch`；條件單方向在 OKX 上被改時每次檢查都送改單（OKX 介面不能改方向，實際難遇到）；revision 用牆鐘，重啟時系統時鐘若倒退，run 會以錯誤結束（不多送東西）。
- 測試衛生：整套後端測試與前端整合測試均不再寫進真的 `~/.catos` 或 `outputs/`（2026-11-27 補齊 `integration_http_fixture.py` 的 `CATOS_LOCK_DIRECTORY`、`CATOS_STRATEGY_APPROVALS`、`CATOS_STRATEGY_HOME`、`replay_root` 與 `demo_bot_root` 暫存隔離，並將 `test_simulation_ui_w6/w8_fixture.py` 改用暫存目錄）。`~/.catos/local-simulation-locks` 在 11-18 整理後留 59 個、11-23 至 11-26 修復前整合測試另留下 36 個（共 95 個，舊歸檔在 `~/.catos/local-simulation-locks-archive-20261118/`）；正式 Bot 的鎖在同一個資料夾，不要整個刪。
- 唯讀的「模擬盤 Bot」頁（`#/demo-bot`，`956a9abb`，2026-11-23）已上線；啟停等控制操作待其餘頁面視覺定案後再接。
- 正式對帳的核心（`okx_readonly`、`okx_collection`、`account_report`、`reconciliation_gate`、`risk_period`）保留給實盤前的手續費與資金費分類，目前沒有接到執行中的路徑。
- 驗收觀察，沒有處理：
  - 送單請求最壞的耗時會超過 Supervisor 的 5 秒等待。超過時記成不確定，再查詢結清，結果仍正確。
  - 清倉單送出時遇到 503：2026-11-18 起 Kill／Hard 清倉的只減倉單帶 OKX `expTime`（送出前現讀 OKX 伺服器時間加 5 秒）。之後查不到時再讀一次 OKX 時間，超過期限 10 秒以上、再查一次仍查不到，才判定 OKX 沒收到，下一輪清倉送新單（`okx_demo_exchange.py`，`FlattenResendTests`）。策略平倉、反手、開倉加倉都不帶期限，狀態不明照舊停下。模擬盤實測過期請求回 `50036`、不處理，正常單第一次查詢就查得到（`reports/flatten-resend-20261118/`）。前提是 OKX 收下的單立刻查得到；不成立時會多送一張只減倉單，Bot 在下一輪清倉讀到部位對不上而停下（OKX 對超量只減倉單怎麼處理，待驗證）。獨立驗收第一輪 FAIL（D1 本機時鐘倒退會讓清倉單全被拒、D2 證明用本機時鐘、D3 證明也套用到策略平倉），修正後窄範圍重驗 PASS（有觀察，`recheck.md`）；重驗建議的「第二次查詢前才列出」測試已補。觀察：讀 OKX 時間很慢時會吃掉 Supervisor 的 5 秒等待，這張單就變成無法證明、照舊停下（O1）。
  - OKX 回報空的 tag：2026-11-18 起不接受（實測我們的單都會回 tag）。
  - 保證金率（2026-11-18，模擬盤測試 Bot 反手只平倉找到）：這個帳戶是 OKX Futures 模式（acctLv 2），帳戶層級 `mgnRatio` 是空的，保證金率只在 `details[].mgnRatio`；原本持倉時 `margin_ok` 一律 False、health 降級、反手只平倉。改成頂層沒有就讀 USDT 的 details（`cecbe729`）。實測持倉 1 張時 details 是 1758.55（倍數，權益 / 維持保證金約 1978），門檻 3 倍有意義。獨立驗收 PASS（有觀察，`reports/margin-ratio-20261118/`）。
  - 8770 服務：11-18 確認沒在跑，下次啟動就是看得懂 `demo-bot` 來源的新版。
- 策略資料夾（Agent 提交策略）：
  - 研究資料夾最多 200 次研究結果（`MAX_RUNS`），Agent 反覆試驗會用完，要由使用者清理，沒有清理指令。
  - 滾動驗證沒有「含累計試驗次數的 DSR」，只有優化有。
  - 重啟一致性檢查用合成資料：沒有成交的路徑檢查不到，結果會提示。它逐根比對「只看最近 lookback 根重建」與「看過全部歷史」的決策，但不模擬重建後繼續跑幾根，所以是上 Bot 前的必要條件，不是充分條件。
  - 已核准的資料夾策略被改或被刪，只有用那筆核准的 Bot 會停（不平倉）；要繼續就重新核准新版本。其他核准不受影響。
  - 重啟一致性最多花 15 秒逐根比對。update 很慢的策略比不完時，結果寫明比到第幾個，核准會被拒。實測每根重算 512 根均線的寫法 8.6 秒比完。
  - 試用者驗收（`reports/agent-strategy-acceptance-20261117/trial-user.md`）提出、還沒做的改善：
    - 買進持有基準加最大回撤與 Sharpe。
    - 送出後可以等待結果，不用輪詢。
    - 優化格點支援列出值，不只等差。
    - 部署設定的唯讀預檢指令。
    - `regime_rule` 依週期給預設值。
- 其他小缺口沿用舊清單：`docs/archive/next-steps-20261117.md`「已知小缺口」。

## 等使用者決定

- 模擬盤無人看守（2026-11-27）：
  - 重開機後沒人登入就不會接續也不會告警：三個排程都是「登入後才執行」。要改成未登入也跑（S4U，不存密碼）得用系統管理員權限註冊，代理在非提權下被拒（`存取被拒`）。要做的話由你在系統管理員 PowerShell 對三個排程各執行一次 `Set-ScheduledTask -TaskName <名稱> -Principal (New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U)`；S4U 下 Windows 通知跳不出來，只剩手機那條。
  - INVARIANTS P6 條文仍寫「預設 0% 表示不啟用」。程式現在是「開新的 run 沒寫比例就不啟動，0 要明寫」。建議把條文改成「每個 Bot 可獨立設定災難停損比例，0% 表示不啟用；開新的 run 必須明寫比例，沒寫不啟動」，要你拍板。
  - 要不要演練一次真的手機告警（會發一則測試訊息到你的 Telegram／Web Push）。
  - 2026-11-27 二次修補後的跨家複審 P2（R1–R5）與 F9 已修：接續與預熱階段的讀取退避也查 Kill-Switch（查到走既有 Kill 清倉）；Windows 工具輸出用 `errors="replace"` 讀；排程啟動失敗不再算成一次接續、只告警一次；`guardian_silent` 解除會通知手機；舊資料夾裡活著但沒停損或等 K 線的 Bot 不會被重複啟動；`gate_once` 不指定 `start` 時只對正式資料夾跑真的排程；舊 Bot 事件推導處理平倉後再進場與 `protection_altered`。F9 屬執行路徑，未經獨立驗收。
  - 沒做的審查項目：F6（讀取延遲 9 分鐘後仍照舊訊號下單；要區分「晚到的減倉照送、加倉不送」，動到下單路徑，需要方案與獨立驗收）、F10 前半（帶倉接續當下可能多一次「超過兩根 K 線沒更新」的告警）、F12 的 `git gc --prune=now`（清掉 `.git` 裡 cdp-profile 的殘留物件，屬刪除類）、F13（三處 `animate-pulse`）。
- 前端：
  - 2026-12-01 依 Sentrix 實機設計對標，完成 CatOS 全站高質感介面升級並直接部署至 `127.0.0.1:8770`（純介面改動、未經獨立驗收，待使用者目視確認）：
    - **字體與純黑微光色票系統**：全站改用 `IBM Plex Sans`＋`Noto Sans TC` 無襯線介面（修正舊版將 `JetBrains Mono` 置於 `body` 第一順位的等寬糊字問題），預設切換為 0 nit OLED 純黑畫布（`#000000`）＋深炭圓角卡片（`#0e0e11`、`12px` 圓角、`1px` 幽靈線）＋暖琥珀金輔色（保留 6 底座 × 8 輔色即時自選，`STORAGE_KEY` 升級 `v4` 並平滑遷移 `v3` 個人資料）。
    - **Sentrix 同款側邊欄與行動端導覽**：256px 展開態頂部放暖金漸層膠囊「專業圖表 ›」（直達 `/backtest`）、單行純中文導覽（移除雙語上下疊字）、分類群組（策略研究／交易執行）可獨立多開並以圓角主色描邊標示當前群組；底部固定區對齊 Sentrix 改為極簡「系統日誌／系統設定／CatOS 本機端 «」（徹底移除左下角個人檔案）；72px 窄欄態支援 Hover/Focus 浮出子選單；`< 768px` 手機版移除左側 56px 側欄，採 Sentrix 同款頂列＋底部毛玻璃 5 格導覽列＋總覽全寬垂直卡片流。
    - **1:1 重構頂列控制群與右上帳號光球**：頂列 56px 放圓角膠囊全域搜尋（`/` 與 `Ctrl+K`），右側收斂為**全站唯一雙段膠囊切換器**「`本機模擬 | OKX 模擬盤`」（移除重複模擬盤切換與會觸發 `mode_not_open` 的假 Live 下拉，並自動從殘留狀態恢復 `local`）、等高 36px 純淨無框線圖示群（版面、偏好齒輪浮層、真實事件通知鈴鐺），以及最右側 Sentrix 標誌性純淨漸層光球帳號選單（320px 分層面板、預設收合實例診斷資訊）。
    - **總覽 5 卡表頭與分頁膠囊**：移除卡片生硬灰底表頭條與硬框線，統一改為融合表頭（`h-10`）與 Sentrix 風格深黑圓角分段膠囊。
    - **前端預覽假資料模式與頂級金融 UX 內部重構（2026-12-01 第二輪）**：
      - 新增全域可切換「介面預覽假資料」開關（右上齒輪偏好浮層一鍵切換，持久化至 `localStorage`，亦可透過 `http://127.0.0.1:8770/#/?showcase=1` 直達；**預設關閉，零污染真實後端與整合測試**），開啟後頂列顯示「預覽假資料 · 切回即時 ×」單一誠實膠囊，完整覆蓋總覽多策略曲線、模擬盤價位梯與 14 日日曆、歷史回測 180 天曲線與月度收益熱力矩陣（全數指標數學自洽）。
      - 依頂尖金融終端 UX 原則全面重構卡片內部與總覽動線：導入「**精簡聚焦（Sentrix 黃金留白流式）｜多窗（自由分割樹）**」雙檢視與頂部一句話風控決策摘要條；消除全站嵌套方盒（去 KPI 硬框、去列外框、去按鈕雙色硬框、去整塊 `font-mono` 中文糊字）；權益卡升級大字無襯線 Hero 總資產、克制日損緩衝尺與跟隨游標的毛玻璃浮動 Tooltip；時間軸列高舒展至 34px 並維持架構 8 共用光軌與 7px 靜態實心點；同步拉齊 `/demo-bot` 與 `/backtest` 至 `rounded-2xl` 純黑風格並修正 390px 手機版頂列碰撞與權益圖高度。
      - 驗證（純前端自測、未經獨立驗收）：`typecheck` 0 錯、`npm test` 32/32 PASS（`check:tokens OK`）、`npm run build` 成功（`dist/assets/index-BcgukKUZ.js` 已於 `127.0.0.1:8770` 上線）、`simulation_integration_test.mjs` 14/14 PASS、Playwright Chromium（`1918×901`、`1280×800`）與 WebKit（`390×844`）實測 0 console/pageerror、0 橫向溢位、`/strategies` 輸入字級 16px。
    - **Sentrix 四維度深度對標與三項 CatOS 實戰落地（2026-12-01 第三輪）**：補測 Sentrix VIP 實機 `/chat`（結構化策略訊號卡）、`/copy/plan`、`/tool/btcdata`、`/research/compare`、`/coin/btc` 速度與浮動 AI 抽屜，產出全投資生態（CatOS 優先 × UAnalyze × OmniKeep）四維對標藍圖（`docs/reports/2026-12-01-sentrix-四維度全投資專案對標與優化藍圖.md`），並落地三項 CatOS 升級：① 新建 `strategy-signal-ruler-card.tsx`（對標並超越 Sentrix 訊號卡，內建兩層防標籤碰撞演算法修正 Sentrix `目標 2/3` 撞字缺陷）接進 `/demo-bot` 與 `/strategies` 計算器即時預覽；② 回測月度熱力矩陣支援點擊任一月份格子即時展開該月起訖權益、回撤與逐筆成交明細；③ `App.tsx`＋`vite.config.ts` 落地路由級 `React.lazy` 懶載入與圖表分包（主包 `1,627 kB -> 459 kB`、實測本機 `loadMs 202 ms / 5 API / avg 14 ms`）。驗證：`typecheck` 0 錯、`npm test` 33/33 PASS（含新增防碰撞測試與唯讀護欄）、`build` 3.08s 零 warning（`index-DWHNuM_t.js` 已於 `127.0.0.1:8770` 上線）、`simulation_integration_test.mjs` 14/14 PASS、桌機＋手機 WebKit 實拍全綠（純前端自測、未經獨立驗收）。
  - 2026-11-30 已完成之 v1 核心模組保留並跟隨新版色票：系統設定頁 OS 個人化面板、回測頁真實月度收益熱力矩陣與 `klinecharts@^10.1.1` 互動視圖、策略中心「策略四問」與五合一凱利計算器、模擬盤 Bot 唯讀「垂直關鍵價位梯」與「每日活動日曆」，總覽「待處理與事件審計」沿用架構 8 共用光軌＋7px 靜態實心點。
- 第 6 步（同幣種多策略）的做法草案，見封存檔。

## 工作順序（2026-11-17 使用者「按照你建議執行」）

1. 接續 run：Bot 停下時有部位，重開能接著跑。完成（2026-11-17）：獨立驗收 FAIL（E1：帳戶紀錄寫入失敗時接續會自動解除 Soft），修正後窄範圍重驗 PASS；報告 `reports/okx-demo-m1-acceptance-20261117/resume-acceptance.md`、`resume-recheck-e1.md`。只用假 OKX 測過，當時沒有在模擬盤實測接續（當時正式 Bot 在跑）。驗證：後端 `Ran 1005 tests`、`OK (skipped=11)`；前端 typecheck 0 錯誤、21 項通過、build 成功；整合測試 13 項 PASS。
2. 讓 Agent 提交策略：使用者 2026-11-17 回覆「完全同意你的所有建議」。完成（2026-11-17）。實作見 `docs/agent-strategy-submission-proposal.md` 末節「實作紀錄」，Agent 用法見 `strategies/README.md`。
   - 獨立驗收：第一次 FAIL，缺陷有三個：
     - D1：改已核准的資料夾，整份核准紀錄跟著失效。
     - D2：檢查沒有重現 Bot 的 `ready` 規則。
     - D3：重播比對讀的是資料夾的新版本。
   - 修正後窄範圍重驗 PASS；重驗提出的觀察 O-A～O-C 也已處理。
   - 另開一個 Agent 扮演試用者，只靠 README 和 MCP 走完「寫策略 → 檢查 → 4H 回測 → 優化 → 滾動驗證」。前 5 項摩擦裡，4 項已改成文件、錯誤訊息或 MCP `fields` 參數；部署設定預檢與其他建議列在上面「已知缺口」。
   - 報告都在 `reports/agent-strategy-acceptance-20261117/`。
   - 使用者還沒核准任何資料夾策略：核准、重播或上模擬盤由使用者本人做，步驟在 `strategies/README.md`。
   - 驗證（commit 6c2d2b8c）：後端 `Ran 1016 tests`、`OK`；前端 typecheck 0 錯誤、22 項通過、build 成功；整合測試 13 項 PASS。
   - 當時正式 Bot 已由使用者在 11-17 23:27 用 a5ee0b0c 重開，接續 run、新的核准檢查與 P6 都在用。
3. P6 交易所端保底停損：2026-11-17 使用者要求現在做，三題選建議（10%、觸發後停下並提示、啟動指令加 `--disaster-stop`）。程式與假 OKX 測試完成（`DisasterStopTests` 11 項）。獨立驗收第一次 FAIL（D1：停損沒確認時 Kill／Hard 不清倉），修正後窄範圍重驗 PASS（有觀察），重驗提出的兩則訊息問題（N1、N2）由開發者修好、只有自測；報告 `reports/p6-cleanup-acceptance-20261117/acceptance.md`、`recheck.md`。同一份驗收也驗了第 5 項的清理：通過。11-17 交付當下尚未在模擬盤實測，之後已於 2026-11-18 完成掛單、改價、撤單與觸發的模擬盤實測（見上方「正式 Bot」）；2026-11-27 另補上接續時未指定 `--disaster-stop` 自動沿用 manifest 比例的防呆（要撤須明示 `0%`）。帳本的保護狀態機原本在保護「暫時不一致」的瞬間把待送的加倉意圖永久作廢，會讓反手的開倉腿消失；改成只在決策與送單時檢查（兩處原本就有），屬帳本改動，列入驗收。
   - 2026-11-17 使用者對驗收觀察回覆「改」：反手被加倉閘門擋下時照樣平掉原部位，只拒絕反向開倉（`reversal_close_only`，改在 `risk.py`、`journal.py`、`execution.py`）。獨立驗收：風控核心正確（新舊版約 216 萬組輸入比對，沒有任何組合會加倉或穿越零點），但 FAIL 在 local-sim 重播不認得新判定（D1）；修好後窄範圍重驗 PASS（有觀察），重驗提出的「最後一根只平倉時一致性誤報通過」（N1）由開發者修好、只有自測。報告在 `reports/reversal-close-only-acceptance-20261117/`。使用者 rearm 之後下一根才開反向倉，開倉價和研究回測不同（驗收觀察 O3）。
4. Bot 的介面：唯讀頁已於 2026-11-23 上線（`956a9abb`）；啟停等控制操作等其餘頁面視覺定案後再接。
5. 拆掉九月模組：2026-11-17 使用者要求做。刪掉 Demo 連線（`okx_http`、`demo_collection`）、帳本綁定（`demo_ledger_*`）、E0 對帳流程（`demo_reconciliation`、`demo_production_inputs`）、一次性交易授權（`trade_authorization` 與 Supervisor／execution 裡的授權碼）、兩個 tools 與對應測試，約 6,600 行；正式對帳核心保留（見已知缺口）。資料庫結構不變。
