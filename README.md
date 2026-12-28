# CatOS

> **試用草稿 · 本機虛擬帳戶＋OKX 模擬盤**
>
> 請在 Windows 的全新本機資料夾解壓縮，避開雲端同步目錄與既有 CatOS 安裝。先安裝 Python 3.11 以上及 Node.js 22.12 以上（含 npm），雙擊 `start.bat`。第一次需要網路下載套件，完成後會自動開啟 [本機首頁](http://127.0.0.1:8876/)。本機練習不需要帳戶或金鑰。
>
> 帳戶從 1,000 USDT 開始。按「模擬下一天」推進固定合成行情，共 31 天。前 389 天用來計算指標。預設啟用 3 個策略。要試 4 個策略，請在第 1 天開始前勾選三幣資金費。公開行情需要網路，與本局損益無關。
>
> 「停止」保留持倉，解除時須輸入原因與確認字。若畫面顯示寫入失敗，停止狀態尚未確認，請檢查磁碟後重啟。關閉視窗會保留進度。隨時按「重新開始」並確認，即可回到第 1 天開始前，權益為 1,000 USDT。舊局保留在同一安裝資料夾的 `trial-v1/<局號>/`，可從「舊局紀錄」查看持倉、成交及損益。
>
> **要連 OKX 模擬盤**，請先看[試用步驟與限制](docs/okx-demo-trial.md)。使用全新、空白的專用模擬帳戶。每張單帶維護者 Builder Code `41cb53c54d6dABDE`，利益說明見[分潤揭露](docs/builder-code.md)。只用假交易所驗證過，未驗實際私人 API。
>
> 進入「OKX 模擬盤」，自行填一組模擬 API 資料，勾選確認整個帳戶專用，按「確認並啟用專用帳戶」。全平會一起平掉手動開的單向 USDT 永續部位，包含逐倉。確認已綁定正確帳戶後，再按「只試最小一筆」預覽 BTC 合約、張數及估算金額。預覽不送單。確認後才會試買，核實成交後嘗試只減倉平掉。請先在 OKX 確認部位和未結委託都為零，且 CatOS 沒有待查或鎖定提示，再按「啟動三個方向策略」，輸入「啟動模擬盤」。只送三個策略抵銷後的差額，收租僅在本機練習。關閉網頁不會停止交易，關閉服務會停止監控並可能留倉。
>
> **收到拒單也請勿重送。** 請依畫面上的合約與委託編號到 OKX 模擬盤核對，再按「重新核對」。未核實的開倉單不阻擋按最新部位全平。平倉單結果不明時不重送。黃色「待確認」可能一直保留，請勿當作全平完成。

<details>
<summary>舊主線開發文件（請勿依此設定試用版的埠、憑證、排程或交易）</summary>


## 主線版說明

給用 AI Agent（Claude Code、Codex 等）輔助開發策略的量化交易者：在自己電腦上把交易想法做成策略，用回測與滾動驗證檢查它扣掉成本後還剩多少，再放進受風控約束的模擬執行裡跑。全程只連 `127.0.0.1`。

> **使用前先知道**
>
> - **不保證獲利，可能賠光投入的資金。** 目前只能跑模擬，沒有實盤；模擬與回測的結果不代表未來績效。見[風險](#風險)與 [`docs/risk-disclosure.md`](docs/risk-disclosure.md)。
> - **維護者有金錢利益。** 送到 OKX 的每張委託都帶維護者的 Builder Code，OKX 會依它把部分手續費分給維護者。見 [`docs/builder-code.md`](docs/builder-code.md)。
> - **AI 代理要先問過你**才能核准、啟停、調倉、平倉、解鎖或 push。見 [`docs/using-ai-agents.md`](docs/using-ai-agents.md)。

![歷史回測頁：成本拆解與往返交易統計](docs/images/backtest.png)

目前能做的：

- **研究**：已收盤 K 線的 Decimal 回測、參數優化與滾動驗證（walk-forward）。結果都附成本拆解、買進持有基準與過擬合檢查（DSR、PSR、PBO）。
- **Agent 介面**：研究功能有 stdio MCP（`catos.research_mcp`），Agent 可以查策略目錄、送回測與優化、讀結果與報告。
- **模擬執行**：Supervisor／Worker／風控／帳本在本機假交易所跑完整的「策略 → 意圖 → 風控 → 成交 → 帳務」流程。行情是固定的合成 K 線，用途是驗證這條管線，不是紙上交易。

- **OKX 模擬盤**：核准過的策略在 OKX 模擬盤上逐根 K 線自己下單，Kill-Switch 與 Hard 日損會平倉（見「OKX 模擬盤」）。每張委託都帶維護者的 Builder Code，說明在「[OKX 模擬盤](#okx-模擬盤)」一節開頭。

還不能做的：實盤下單（維持程式層硬鎖）、在介面上直接編輯或上傳策略程式碼（請透過本機 `strategies/` 資料夾或 MCP 提交）。多策略多合約全倉組合（`catos_lite`）與本機介面核准並啟動模擬盤 Bot 均已上線；早期 v1 邊界說明見「[v1 不包含](#v1-不包含)」。

## 風險

完整說明見 [`docs/risk-disclosure.md`](docs/risk-disclosure.md)。最重要的幾點：

- **合約會放大虧損**，不利的行情可能很快觸發強制平倉。停損觸發後以市價成交，實際虧損可能超過設定。
- **倍率**：新安裝預設 `1.0x`。Paper 與組合設定最高可調到 `5.0x`，OKX 模擬盤的每個策略最高 `3.0x`。歷史回測的最大回撤在 `2.0x` 是 22.83%、`4.0x` 是 43.21%，未來可以更差。
- **本機 Paper** 在調倉前或整輪成交後碰到第一條日損線（新安裝預設虧 `10%`），就嘗試全部平倉，當天停止。一次推進多日也會立刻停下。全平成功後，台北時間隔天 00:00 起可再推進。若顯示「全平失敗」，請核對列出的商品和數量，報價恢復後到「風控中心」按「Paper 全平清倉」重試。殘倉沒清完，隔天仍會擋下調倉。
- **OKX 模擬盤** 四大策略組合新安裝預設虧 `10%` 停止新增、虧 `15%` 全平（進階檔位為 `20%`／`30%`、`4.0x` 為 `25%`／`35%`，既有安裝維持原設定）；單幣 Bot 是 `5%` 與 `10%`。這些是觸發點，不是虧損上限。
- **模擬盤不等於實盤**：成交、滑價、手續費與極端行情都不同，模擬盤賺錢不代表實盤也會賺。

## 快速開始

第一次試用 v0.5.0-beta.1 只需 Windows、[Git](https://git-scm.com/downloads/win)、[Python 3.11 以上](https://www.python.org/downloads/windows/) 和 [Node.js](https://nodejs.org/)（22.12.0 以上，建議 LTS，含 npm）。**不用 OKX 帳戶、金鑰或歷史行情。** 安裝後在本機非雲端同步的資料夾開啟 PowerShell，逐行確認：

```bat
git --version
py -3 --version
node --version
npm.cmd --version
```

如果找不到 `py`，改試 `python --version`。缺哪一項就先安裝，再重開 PowerShell。確認版本後逐行執行：

```powershell
git clone https://github.com/b40609/CatOS.git
cd CatOS
.\start.bat
```

（上述為 PowerShell 寫法；若使用傳統命令提示字元 CMD，可直接輸入 `start.bat`。）

第一次執行會建立 `.venv`、安裝套件、建置介面，然後開啟 `http://127.0.0.1:8770/`；我們實測約 7 分鐘，網路慢會更久，視窗會顯示每一步的進度，不要關掉它。之後只會啟動服務。在視窗按 Ctrl+C 停止。

8770 被別的程式占用時，換一個埠：`.\start.bat -Port 8771`（下文的 8770 都換成你選的埠；這只能避開其他程式占用，一台電腦仍只能跑一份 CatOS）。

若出現 `pip install failed` 或 `npm ci failed`，往上看錯誤訊息。斷網也可能顯示找不到套件版本，恢復連線後重跑 `.\start.bat` 即可。

### 第一次試跑本機模擬（免金鑰）

1. 首頁「帳戶總覽」預設是「OKX 模擬」，沒有帳戶時顯示「未取得」很正常。按頂端「虛擬」→「管理本機模擬 Bot」，或到「策略中心」→「本機模擬盤」。不用先做帳戶設定。
2. 在「我的 Bot」下方按「啟動新 run」。手機寬度可往下捲，或在表格向左滑找到操作鍵。內建 SMA 會用合成行情跑一小段，從「啟動中」變成「運行中」，再自動變成「已完成」。看「當前部位」「期間損益」和明細的「已實現 / 未實現」，跑完可能已是空倉。
3. 想提早停就按「停止 run」。結束後在啟動視窗按 Ctrl+C，再執行 `.\start.bat`，回到同一頁可看上次結果。再按啟動會開新的一次。內建 Bot 固定一個，沒有移除鍵。
4. 想試四大策略，改用同頁下方的「推進 1 日調倉」。這是另一個手動推進的本機 Paper 帳戶，按一次模擬一天，不會持續跑。**沒下載行情會用內建樣本，進度會保留，畫面沒有重設鍵。** 想用真實行情請先完成下節，再第一次推進。已經推進過的處理方式見[已知限制](docs/known-issues.md)。

在「設定中心」→「連線與環境」可查版本、行情來源、風險與 Builder Code。「風控基準」分開列出組合與單幣 Bot 的門檻。只試用本機模擬到這裡即可。若要移除這次全新試裝，先停止服務並備份要留的資料，再移除這次下載的 CatOS 資料夾。不要刪共用的使用者設定或其他安裝。

### 升級後 Paper 提示「無法確認行情」

有持倉時，CatOS 會先核對上次的行情。舊帳本沒記錄歷史行情的資料夾，需要你指定原位置。核對不過時會保留持倉，暫停估值、推進及平倉。不要重設帳戶。

停止這份 CatOS，在同一個 PowerShell 視窗把下方路徑換成原本放各幣種子資料夾的位置，再啟動。原本用內建樣本的話，改填一個空資料夾。

```powershell
$env:CATOS_LITE_DATA_DIR = 'D:\原本的安裝\data\okx\btcdom-research'
.\start.bat
```

這個設定只在該視窗有效。若日期或價格仍對不上，請找回原來那份行情檔再試。

### 選用：下載四大策略歷史行情

**啟用 OKX 模擬盤四大策略組合前才必須下載**（只連 OKX 公開端點，不用金鑰）。在 CatOS 資料夾另開 PowerShell 執行下列命令，等到看到 `DONE`。中途斷線可重跑同一行，[續傳限制](docs/selfhost-install.md)見安裝說明。

```powershell
.venv\Scripts\python.exe -B tools\fetch_okx_multi_research.py --output-dir data\okx\btcdom-research --days 1825 --spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume
```

沒有完整真實行情時，策略中心預覽不會顯示合成部位與保證金，也會擋下啟用。**下載完成後請關閉原本視窗並重新執行 `.\start.bat` 重新啟動 CatOS**，新下載的行情才會生效（本版不做行情熱重載）。

裝在自己電腦的完整步驟（金鑰放哪、組合的歷史資料怎麼補、排程怎麼裝、如何更新、目前的限制）見 [`docs/selfhost-install.md`](docs/selfhost-install.md)，已知限制與下一版待辦見 [`docs/known-issues.md`](docs/known-issues.md)。裝完可以跑一次唯讀自檢，看這台電腦還缺什麼：`.venv\Scripts\python.exe -B tools\selfhost_doctor.py`。

也可以在「歷史回測」頁用內建的合成資料跑一次 SMA，到「滾動驗證」頁看各窗樣本外結果。

### 內建四大預設策略與全倉疊加組合（免金鑰即刻體驗）

啟動 `.\start.bat` 開啟 `http://127.0.0.1:8770/` 後，正統 CatOS 介面（系統總覽、策略中心、本機模擬、OKX 模擬盤、風控中心、回測與參數優化）內建四大預設策略（歷史回測不代表未來績效）。方向倍率預設 `1.0x`，要不要調高由你決定（「策略中心」有 `1.5x`、`2.0x`、`3.0x`、`4.0x` 檔位與最高 `5.0x` 的滑桿，OKX 模擬盤的每個策略最高 `3.0x`；倍率越高，回檔也越大）：

- **三幣現貨＋永續資金費收租（`BTC / DOGE / LINK`）**：新安裝預設關閉（`0%`，原 `10%` 留在全倉 USDT 現金池，可自行開啟疊加與 `Maker-Chase`、跳漲成對縮倉保護）。
- **方向三核（共享全倉 USDT 活水池）**：`BTC 日線多尺度動能 TSMOM` ＋ `九幣日線 Donchian 9 週期集成` ＋ `十幣 14D 七相位跨截面動能`（單一寫入者虛擬拆帳與合併實倉對帳）。
- **免金鑰 Paper 與 OKX 模擬盤**：無須金鑰即可在「本機模擬盤」頁手動推進 Paper 對帳。備妥獨立模擬盤子帳戶金鑰（存於 `~/.catos/okx-demo-portfolio.json`；沒有這個檔時會改用單幣 Bot 的金鑰，兩邊就在同一個帳戶，不能同時跑）後，可直接在「OKX 模擬盤」頁預檢、Dry-Run 並由你本人輸入確認字執行調倉。架構與壓測細節見 [`docs/catos-lite-blueprint.md`](docs/catos-lite-blueprint.md)。

![滾動驗證頁：各窗樣本外結果](docs/images/validation.png)

### 接上 AI Agent

CatOS 啟動後，把這個 stdio MCP 伺服器加進你的 Agent，工作目錄設為 repo 根目錄。以常見的 `mcpServers` 設定格式為例（設定檔位置依各 Agent 的文件）：

```json
{
  "mcpServers": {
    "catos-research": {
      "command": ".venv/Scripts/python.exe",
      "args": ["-B", "-m", "catos.research_mcp"]
    }
  }
}
```

工具有 `research_catalog`、`research_check_strategy`、`research_list_runs`、`research_submit_backtest`、`research_submit_optimization`、`research_submit_validation`、`research_get_run`、`research_get_result`、`research_get_report`。它預設連本機 8770（CatOS 換了埠，就用 `--port` 指定同一個埠，例如 `"args": ["-B", "-m", "catos.research_mcp", "--port", "18770"]`），和網頁介面共用同一個研究服務，同一時間只跑一個任務。

### 讓 Agent 寫策略

Agent 把策略寫進 `strategies/<id>/`，放 `strategy.json` 與 `strategy.py` 兩個檔，格式與規則見 [`strategies/README.md`](strategies/README.md)，可以照 `strategies/example-sma-cross/` 複製。

- **流程**：`research_catalog` 會列出新策略與它的 sha256；寫錯時會寫明哪裡錯。接著用 `research_check_strategy` 試跑，再送回測、優化、滾動驗證。
- **不用重啟**：這些步驟都不必重啟 CatOS，也不需要核准。
- **試驗次數**：每份結果都附 `trial_log`，是這個策略累計試過幾組參數。優化結果會用這個數字另外算一次 DSR。
- **上 Bot**：要你本人在終端機執行 `python -m catos.cli strategy approve`。核准前會先跑重啟一致性檢查，不通過就不能核准。
- **版本控制**：`strategies/` 只追蹤說明和範例，你自己的策略不會被推上 GitHub。

## 現況

以下只寫實際存在並經驗證的能力。v1 已於 2026-11-04 通過正式獨立驗收（`reports/v1-acceptance-20261104/acceptance.md`）。下一步與候選工作包見 `docs/next-steps.md`。

## v1 範圍

這張表以 2026-11-04 驗收的單策略 v1 為主，後來補上了 OKX 模擬盤與研究的更新。四大策略組合不在表內，見上面的「內建四大預設策略與全倉疊加組合」。

| 項目 | v1 實況 |
| --- | --- |
| 執行環境 | 僅 local-sim：`catos/fake_exchange.py` 合成撮合，固定模板 8 根＋2 根預熱的合成 15m K 線 |
| 策略 | Bot 只有一個登錄策略 `sma-trend`／`sma-parameters-v1`（SMA 長／平），由 `catos/research_artifacts/*.json` manifest 驅動：`catos/strategy_registry.py` 只接受 `approval_state == "approved"`，載入前核對 `source_files` 的 sha256，不符即拒絕，不退回預設策略。研究另有 `donchian-breakout`／`donchian-parameters-v1`（Donchian 通道突破，多／空），以及 2026-11-06 預先登錄的三個日線策略（`catos/research_daily.py`：`donchian-ensemble` Donchian 多週期集成、`tsmom-multi` 時間序列動能、`dcm-daily` DCM 日線版）、2026-11-07 預先登錄的兩個短週期策略（`catos/research_intraday.py`：`dcm-fade` DCM 假突破反轉、`dcm-pullback` DCM 突破後回踩），manifest 都在 Worker 不讀的 `catos/research_only_artifacts/`。2026-11-12 起（第 2 步）研究策略只有在使用者以 CLI 逐一核准部署設定後，才能在 local-sim Bot 上跑歷史重播；可核准的是 Donchian，以及通過重啟一致性檢查的 `strategies/` 資料夾策略（2026-11-17，見上面「讓 Agent 寫策略」）；其餘內建研究策略 Bot 仍選不到。見 `docs/step2-research-to-bot.md` |
| Bot | 單一 Bot `sim-control-sma`，單合約獨佔（`BTC-USDT-SWAP`，`cross`＋`net_mode`），單槽控制面 |
| OKX | 模擬盤（2026-11-16，只連 Demo）：用戶端與 `demo status`／`demo first-order` 在 `catos/okx_demo.py`，策略 Bot `demo bot` 在 `catos/demo_bot.py`，經 Supervisor 與 `catos/okx_demo_exchange.py` 下單；見「OKX 模擬盤」。另保留正式對帳的核心（`catos/okx_readonly.py`、`okx_collection.py`、`account_report.py`、`reconciliation_gate.py`、`risk_period.py`：帳單收集、分類與 R1 風控期間，實盤前補手續費與資金費分類時用；目前沒有接到任何執行中的路徑），九月的 Demo 連線、帳本綁定與一次性交易授權已在 2026-11-17 刪除（git 有歷史）；研究資料抓取工具 `tools/fetch_okx_candles.py`（三個公開端點，加上部位檔位端點、只限 BTC-USDT-SWAP；不用金鑰）。**沒有** Live 連線，也沒有帳戶設定修改路徑 |
| 研究資料 | 內建 96 根合成資料集，加上經授權抓取的 OKX 公開歷史資料（已收盤 K 線、實際資金費率、合約規格），存在本機 `data/okx/`（git 忽略）。研究端只接受 manifest 雜湊相符、無缺口的資料集，不符即拒絕；資金費必須連續到最後一根，可以晚於第一根開始（OKX 只保留約 3 個月），這時結果會明示之前未計資金費，並另列固定費率的假設情境。回測、優化與滾動驗證都有成本拆解（價格損益、手續費、滑價、資金費、每邊兩平成本）與買進持有基準（`catos/research_costs.py`）。回測、優化與滾動驗證都可選上述七個研究策略與資料集；回測另有往返交易統計（勝率、賺賠比、獲利因子、期望值，`catos/research_trades.py`）；單次回測上限 60,000 根，報告的權益圖抽樣、成交明細最多列 400 筆（完整的在 result.json）；OKX 資料集在本機有部位檔位快照時預設套用單合約全倉的保證金與強平模型（每根 K 線以最不利價檢查，強平後權益歸 0、停止交易；擴大部位時檢查初始保證金，不足拒單），結果標示是否啟用與檔位 sha256，見 `docs/research-margin-model.md`；合成資料集與沒有檔位快照時不套用並寫明原因；被強平或權益跌破 0 的執行標成爆倉，不算 Sharpe 等比率統計；優化結果附過擬合檢查（DSR、PSR、PBO，`catos/research_overfit.py`），滾動驗證附邊界選參統計，研究優化在格點點數 ≤ n_trials 時窮舉；滾動驗證結果 v2 不保存逐根明細，在 8,640 根上約 0.6 MB。見 `docs/research-real-data-plan.md` |
| 風控 | R1 台北日固定基準、Soft／Hard 日損鎖存（預設 5%／10%）、有效槓桿與單幣曝險預算（預設 1.0x／50%，即單幣 0.5 倍權益；2026-11-14 前是 3.0x／50%、10%／20%）、Kill-Switch 總開關（見下）、P6 災難停損設定；`risk.Snapshot` 的事實旗標預設 fail-closed（未宣告即視為未知） |
| HTTP | 研究 API、local-sim 控制面投影與 Kill-Switch（觸發／解除，見 `docs/wp-b-kill-switch-proposal.md`）；**沒有**門檻修改與單一 Bot re-arm 的 HTTP（延到接 OKX Demo 的工作包） |
| 前端 | 戰情台、實例監控、風控中心、策略中心、系統日誌與側欄狀態列讀取控制面真資料；回測／優化／滾動驗證頁接研究 HTTP；設定頁讀取服務版本；策略覆盤頁標示「v1 未啟用」。建置後由後端在 8770 直接提供 |

## 平台與環境需求

- **作業系統**：只支援 Windows。帳戶鎖等核心程式有 POSIX 的寫法，可以在 Linux、macOS 跑部分隔離測試；但一鍵啟動（`start.bat`）、排程與安裝自檢只支援 Windows，整套安裝在 macOS、Linux 上沒有驗證過，請當作不支援。
- **Python**：3.11 以上；本文件的驗證使用 `.venv`（2026-11-11：Python 3.14.6；2026-11-04：3.12.10）。執行與儲存底座只有 Python 與 SQLite（WAL），不使用 Docker、PostgreSQL、Redis。
- **Node.js**：建置與開發介面需 22.12.0 以上（`package-lock.json` 中的 `@axe-core/playwright` 要求）。執行已建置的介面不需要 Node.js。
- **換行與策略雜湊**：策略製品的 sha256 直接算在檔案位元組上，`.gitattributes` 已固定所有文字檔為 LF。Windows 使用者請設 `git config core.autocrlf false`（本 repo 已含 `.gitattributes`，兩者擇一即可）；若工作樹被轉成 CRLF，`research_catalog`／`strategy_registry` 會以 `artifact_hash_mismatch` 拒絕載入策略，測試也會失敗。

## 手動安裝與啟動

`start.bat`（一鍵安裝）與下面的手動安裝**擇一**即可。手動裝完請直接用下表的 `.venv\Scripts\python.exe -B -m catos.workspace_api` 啟動；若改跑 `start.bat`，它會先核對已裝套件與鎖定檔（`requirements-lock.txt`、`package-lock.json`），版本完全相符就跳過重裝，有任何缺漏或不符才重新安裝。照這裡手動裝完，也可以用 `tools\selfhost_doctor.py` 自檢。

後端（repo 根目錄）：

```bash
python -m venv .venv
```

```bash
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
```

`requirements-lock.txt` 鎖定了所有直接與間接套件版本（由 `requirements-http.txt`／`requirements-research.txt` 產生，包含 optuna、mcp 與 `tzdata`；`tzdata` 是 Windows 上 `Asia/Taipei` 時區的必要套件）。

介面（建置到 `frontend/cat-os-vite/dist`，不進版控）：

```bash
npm --prefix frontend/cat-os-vite ci
```

```bash
npm --prefix frontend/cat-os-vite run build
```

| 服務 | 埠 | 指令 |
| --- | --- | --- |
| CatOS（介面＋研究 API＋local-sim 控制面） | `127.0.0.1:8770` | `.venv\Scripts\python.exe -B -m catos.workspace_api`（換埠加 `--port 8771`） |
| 前端 Vite 開發伺服器（改前端時用，熱更新，代理到 8770） | `127.0.0.1:8890` | `npm --prefix frontend/cat-os-vite run dev` |
| 整合測試隔離埠 | `18870`／`18890` | 由 `frontend/cat-os-vite/tests/simulation_integration_test.mjs` 自行啟停，不碰 8770／8890 |

FastAPI 只綁定 `127.0.0.1`。介面尚未建置時，8770 的首頁會回 503 並說明怎麼建置，API 照常可用。`start-laptop-dev.bat`（呼叫 `scripts/start-laptop-dev.ps1`）是前端開發用：核對 8890 的前端身分並在未啟動時以 Vite 啟動後開瀏覽器，遇到不明 owner 不接管；該腳本本輪未執行驗證。

## OKX 模擬盤

2026-11-16 起可以連 OKX 模擬盤（Demo），程式只連模擬盤：每個請求都帶模擬盤標記，沒有實盤模式。能讀餘額、部位與掛單，用一張最小單驗證下單與平倉，並讓核准過的策略在模擬盤上逐根 K 線自己跑。

**訂單帶有 Builder Code**

CatOS 送到 OKX 的每一張委託（開倉、平倉、保底停損）都固定帶 `tag: 41cb53c54d6dABDE`。這是維護者在 OKX 的 Builder Code：OKX 用它認出訂單來自 CatOS，並把部分交易手續費分潤給維護者。

- 程式沒有關閉它的開關。不想帶這個碼，就不要用 CatOS 接 OKX。
- 目前的版本只連模擬盤，用的是模擬資金，不會有真實手續費。
- 計算方式與對你手續費的影響由 OKX 決定，以官方說明為準：[OKX AI Builder Program](https://www.okx.com/en-gb/help/ai-builder-program-integration-guide)。

**一次性設定：建立模擬盤金鑰**

1. 登入 OKX 網頁，切到「模擬交易」，在 API 管理裡建立一把新的 API 金鑰。
2. 權限勾「讀取」和「交易」，**不要勾「提幣」**。密碼（passphrase）自己設一組記下來。
3. 在模擬交易的設定裡，持倉模式選「單向持倉」，帳戶模式選「單幣種保證金」。四大策略組合只接受這個模式；只跑單幣 Bot 時，「跨幣種保證金」也可以。
4. 在 `%USERPROFILE%\.catos\` 建立 `okx-demo.json`（資料夾不存在就自己建），內容照下面填，存成 UTF-8（若用記事本存檔，存檔類型請選「所有檔案」，避免變成 `okx-demo.json.txt`）：

```json
{"api_key": "金鑰", "secret": "密鑰", "passphrase": "你設的密碼"}
```

程式找金鑰的順序：環境變數 `CATOS_OKX_DEMO_CREDENTIALS` 指定的路徑 → `~/.catos/okx-demo.json`。桌面的 `OKX_API.txt` 從 2026-12-22 起不再讀取，以前放在那裡的請自己搬到 `~/.catos/okx-demo.json`（內容不用改）。檔案也接受有標籤的文字檔（`apikey = …`、`secretkey = …`、`passphrase = …`，標題、ip 等其他行略過）；檔內有多組時，程式逐組問 OKX，剛好一組可用才採用，否則停下要你只留一組。不要把實盤金鑰放進這個檔。

**檢查連線**

```bash
.venv/Scripts/python.exe -m catos.cli demo status
```

會印出模擬盤的總權益、USDT 可用、部位與掛單，以及帳戶設定能不能下單；數字應和 OKX 網頁上的模擬盤一致。出現 `50101` 表示用到了實盤金鑰，`50111`／`50113` 表示金鑰或密碼填錯。

**`demo` 的子指令**

`demo --help` 會列出全部五個，各自加 `--help` 看參數：

| 指令 | 做什麼 | 會不會送單 |
| --- | --- | --- |
| `demo status` | 讀餘額、部位與掛單 | 不會 |
| `demo first-order` | 買進最小張數再平掉 | 會 |
| `demo bot --profile <檔案> --disaster-stop 10%` | 啟動單幣 Bot | 會 |
| `demo rearm --reason "原因"` | 解除單幣 Bot 的 Soft 日損鎖定 | 不會，但會恢復加倉 |
| `demo protection-check` | 用最小單實測保底停損 | 會 |

**第一張單**

```bash
.venv/Scripts/python.exe -m catos.cli demo first-order
```

在 BTC-USDT-SWAP（M1 只做這個合約）市價買進最小張數（0.01 張，約 0.0001 BTC），核對 OKX 的部位，再用「只減倉」賣出平掉，核對部位歸零、USDT 權益的變化等於成交損益加手續費。開始前這個合約有部位或掛單就不動手；中途出錯就停、不重送，已開的部位會試一次平倉，並告訴你要不要去 OKX 網頁確認。

**策略在模擬盤上跑（Bot）**

回測與研究可直接使用策略。第一次把一份部署設定放上模擬盤時才需要本人核准，策略版本、程式內容或部署設定變動時要重新核准；同一份有效核准在下次啟動時可沿用。已啟動的 BTC 日線 Bot 每天在台北時間 08:00 收盤後判斷一次，平時空倉等待也是正常狀態。

- **在介面完成（建議）**：開啟 `http://127.0.0.1:8770/`，前往「策略中心」或「模擬盤 Bot」點擊「啟用模擬盤」。畫面會用白話列出策略行為、模擬金規模、出場規則與風控底線，並自動核對版本雜湊、資料夾策略重啟一致性、Kill-Switch 與 OKX 模擬盤部位／掛單／條件單；全部綠燈後由你本人輸入「啟動模擬盤」即可一鍵核准並啟動，啟動後同一畫面即時顯示運行狀態、目前部位與下一次策略判斷時間（亦支援介面正常停止與撤銷核准）。程式不會自動代填確認；AI 代理要先問過你、得到你明確同意才能代填（規則在 `AGENTS.md`「先問再做」）。
- **進階用戶（CLI 保留）**：也可在終端機以同一份雜湊鏈核准檔（`outputs/strategy-approvals/approvals.jsonl`）手動操作（2026-11-16 之前的核准只涵蓋本機重播，不算數）：

1. 核准一份部署設定（目前排程接續的是 BTC 日線策略的 5,000 USDT 設定）：

```bash
.venv/Scripts/python.exe -m catos.cli strategy approve --strategy core-tsmom-1d --version v1 --sha256 afabb68902fcdad88200cf1012b669e4f17f113106dd8b0482936b387061158c --profile catos/deployment_profiles/core-tsmom-1d-btc-5k.json
```

2. 啟動（前景執行，視窗要開著；在你 `git clone` 下來的 CatOS 資料夾執行，才會用到你的正式核准與 Kill-Switch）：

```bash
.venv/Scripts/python.exe -m catos.cli demo bot --profile catos/deployment_profiles/core-tsmom-1d-btc-5k.json --disaster-stop 10%
```

- 啟動前整個模擬盤帳戶要沒有掛單（包含其他合約）、其他合約沒有部位，否則不啟動。同一個 OKX 帳戶同時只能跑一個 Bot。
- BTC-USDT-SWAP 有部位時會**接續**上一次的 run（帳戶紀錄記著最後一個 run 的資料夾）：那個 run 的帳本必須剛好擁有這個部位（只比對張數：停機時有人在 OKX 手動平倉再開同樣張數，分辨不出來），而且核准、策略設定、風控門檻都沒變，否則不啟動、不接管。接續時先查清狀態不明的委託、補完沒處理完的那根 K 線；上一次決定了但沒送出的委託等過期限後結束、不送出。停下期間錯過的 K 線依序補進策略，只有最新收盤的那根可以下單。停超過 299 根 K 線（15 分鐘線約 3 天）不接續。補進策略的那幾根若有反手或出場訊號，不會補做，部位要等下一個訊號才和策略一致。接續的前置步驟最壞約 2 分鐘不檢查 Kill-Switch（這段時間不送新單）。帳本裡的 Soft 鎖住只有你在停機後做過 `demo rearm` 才會解除。
- 先抓最近的已收盤 K 線預熱，之後每根收盤做一次決策；有交易就經 Supervisor 用市價單送出，成交後核對 OKX 部位與帳本一致。
- 每天（台北時間）第一次讀到的權益是當天的虧損基準，記在 `~/.catos/okx-demo-accounts/`（每個 OKX 帳戶一份，同一天重啟或換 `--output-root` 都沿用；這份紀錄不見或壞掉時 Bot 拒絕啟動，要重來只能由你本人連同旁邊的 `.lock` 一起刪掉）。有部位時每分鐘看一次帳戶，不必等 K 線收盤。
- 虧 5%（Soft）：停止加倉，只能減倉；策略要反手時只平掉原部位、不開反向（保底停損還沒確認、曝險額度不夠時也一樣）。重啟、跨日都不會自己解除，要你本人執行 `.venv/Scripts/python.exe -m catos.cli demo rearm --reason "原因"` 並輸入「解除」。
- 虧 10%（Hard）：自動清倉並停止，同時觸發 Kill-Switch（紀錄的來源是「模擬盤 Bot」），解除前任何 run 都不能啟動。
- Kill-Switch（介面右上角或 `python -m catos.cli kill engage --reason "原因"`）：Bot 在 1 秒內鎖住，用只減倉的市價單平倉到 0 再停止。清倉途中讀 OKX 失敗會重試約 2 分鐘；還是失敗就停下、結束碼 2，並提示你到 OKX 網頁手動平倉。清倉單送出時遇到網路錯誤：每張只減倉單都帶 OKX 的請求期限（`expTime`，伺服器時間 5 秒），過了期限再 10 秒還查不到，就證明 OKX 沒收到，Bot 再送一張新的只減倉單；讀不到 OKX 伺服器時間、或程式重啟後無法證明時，照舊停下、不重送。開倉與加倉的單狀態不明時一律停下、不重送。**Bot 停著時按 Kill 不會平倉**，要自己到 OKX 網頁平倉。
- 部位對不上、帳戶出現別的部位或掛單、委託狀態不明、K 線斷掉都會停下並寫明原因，不重送、不接管。讀 OKX 短暫失敗會先退避重試幾次。
- Ctrl+C 或在紀錄資料夾建立 `stop.request`：停止，**部位留著不平**；用同一個指令重開會接續。
- 紀錄在 `outputs/okx-demo-bot/<run_id>/`：`events.jsonl`（每根 K 線、成交、風控）、`status.json`、`fills.json`、帳本 `state.sqlite3`；接續的 run 寫在同一個資料夾，`manifest.json` 的 `resumes` 記每次接續。
- `--disaster-stop 10%`（保底停損，P6；開新的 run 一定要寫，沒寫不啟動，確定不掛就明寫 `0%`；沒有 `%` 的小數如 `0.1` 會被拒絕，避免把 10% 寫成 0.1%）：每次有部位，Bot 都在 OKX 掛一張條件單，價格從進場均價反向 10% 時（標記價格觸發），由 OKX 以市價把整個部位平掉。電腦當機、斷線時它照樣有效。加倉、反手、平倉時跟著改價或撤掉；OKX 確認掛上之前不加倉。OKX 觸發之後 Bot 停下並寫明原因；通常 OKX 那時已經空倉，用同一個指令重開是新的 run。停損單沒有完全成交、OKX 還有部位時，Bot 會說明，要你到 OKX 網頁手動平倉（帳本已對不上，Bot 不替你下單）。確認前停損狀態不明時只擋加倉，出場與 Kill／Hard 清倉照常。接續時若沒寫 `--disaster-stop` 會自動沿用上一次 run 記錄的比例，要撤掉必須明寫 `--disaster-stop 0%`。
- 帳戶裡有不是 Bot 掛的條件單、止盈止損、計畫或追蹤委託，一律當成陌生委託：不啟動，或在跑的 Bot 停下。
- 本機介面已提供「啟用模擬盤／停止 Bot／撤銷核准」流程，並與 CLI 共用同一份雜湊鏈核准檔（加併發檔案鎖）。

**沒人看著的時候：監看、告警、自動接續**（Windows 工作排程器；排程用你的帳號，預設登入後才會跑）

| 排程 | 做什麼 |
| --- | --- |
| `CatOS-DemoBot-Guardian-5m` | 每 5 分鐘執行 `tools/demo_bot_guardian.py`，只讀 run 資料夾，不連 OKX、不啟動也不停止 Bot。回報：寫 running 但超過兩根 K 線沒更新或心跳停了；不是你要它停的停止；有部位但 OKX 上沒有已確認的保底停損超過 3 分鐘；你要它停但部位還留著（提醒一次）；自動接續的排程超過 15 分鐘沒跑 |
| `CatOS-DemoBot-Autostart-5m` | 每 5 分鐘執行 `tools/demo_bot_autostart.py`（閘門），只讀 run 資料夾與 Kill-Switch 紀錄。程序不見（重開機、當機）、啟動沒跑起來、或因讀不到 OKX／K 線沒到而停下 → 啟動下面那個排程。風控停機（`risk_flat`、`manual_kill`、清倉失敗）、其他任何停止原因、程式錯誤、Kill-Switch 觸發或讀不到、上一次不是正式設定、24 小時超過 3 次 → 不重開，只告警。你要它停的、還活著的 → 不動。也監看 Guardian 有沒有在跑 |
| `CatOS-DemoBot-Run` | 沒有觸發器，由閘門（或你手動 `schtasks /Run /TN CatOS-DemoBot-Run`）啟動。再判一次，然後執行 `demo bot --profile catos/deployment_profiles/core-tsmom-1d-btc-5k.json --disaster-stop 10%`（設定檔與 10% 寫死在工具裡），輸出逐行寫進 `outputs/demo-bot-guardian/bot-output.log` |
| `CatOS-Portfolio-SoakGuard-10m` | 每 10 分鐘以 `pythonw.exe` 執行 `tools/portfolio_soak_guard.py --once`，只讀檢查 `127.0.0.1:8770` 四大策略組合模擬盤的 6 項硬不變式（含三方對帳 0 差、手續費 bps 與成交時間窗監測）、寫入雜湊鏈日結憑證 `outputs/core-portfolio/soak_attestations.jsonl`，在 `:8770` 異常中斷且埠未遭不明進程占用時自動拉起（24h 上限 3 次、冷卻 10 分鐘），並在連穩達標時推播通知由使用者拍板升級倍率（不自動升倍率） |
| `CatOS-Shadow-ArchiveUpdate` | 每 30 分鐘以 `pythonw.exe` 執行 `tools/shadow_archive_update.py --daily`，把影子跟跑用的歷史行情 `data/okx/btcdom-research` 補到最新：10 檔永續的 4H K 線與資金費，加上已存在的現貨 K 線。只用 OKX 兩個公開端點，不用金鑰、不下單、不碰影子帳本。當天已補齊就不發請求；資料不完整就整批不寫，下一輪重試；超過 2 小時仍補不上，或既有檔案對不上時告警。紀錄在 `outputs/shadow-archive-update/` |
| `CatOS-Shadow-DailyTick` | 每 30 分鐘以 `pythonw.exe` 執行 `tools/shadow_daily_tick.py --daily`。歷史行情補到當天 00:00 UTC 後，每個影子槽位記一次帳，之後當天不再動作。只寫影子帳本 `outputs/core-portfolio/shadow_follow.sqlite3`，價格用 OKX 公開報價，不用金鑰、不下單。超過 3 小時還沒記到帳就告警。紀錄在 `outputs/shadow-daily-tick/` |

- **組合模擬盤看門狗常用指令**：
  - 開發或重啟 `:8770` 前先上維護暫停鎖（避免與看門狗撞埠），重啟完成後解除：
    ```bash
    .venv/Scripts/python.exe -B tools/portfolio_soak_guard.py --dev-pause 20
    .venv/Scripts/python.exe -B tools/portfolio_soak_guard.py --dev-resume
    ```
  - 校驗日結憑證雜湊鏈完整性：`tools/portfolio_soak_guard.py --verify-chain`
  - 註冊或升級排程（一般權限 `interactive`，或於系統管理員 PowerShell 升級免登入 `s4u`）：`tools/portfolio_soak_guard.py --install-task --logon-type interactive|s4u`
- **影子跟跑歷史行情與每日記帳**：
  - 立刻補到最新已收盤的 4H K 線：`tools/shadow_archive_update.py`；今天還沒記帳的槽位立刻記一次：`tools/shadow_daily_tick.py`
  - 註冊排程：兩支工具各執行一次 `--install-task --logon-type interactive|s4u`（`s4u` 要在系統管理員 PowerShell 執行；加 `--print-only` 只印指令）
- **隔離雙模擬盤端對端驗收與離線穩健性大考**（零干擾 `:8770`、零改金流核心）：
  - 10 步雙模擬盤同步端對端驗收（研究→回測→優化→隔離 OKX Demo 啟用對帳→虛擬模擬盤 Paper 14 天步進→雙模式硬殺冷重啟接續＋全平重置→收租疊加回歸→告警→真實 `:8770` 唯讀三方對帳）：`.venv/Scripts/python.exe -B tools/catos_e2e_accept.py`（加 `--notify-live` 實發一則測試告警、`--skip-live-demo-check` 供純離線環境）
  - 三大方向策略離線穩健性大考（MCPT 1,000 次置換、DSR、4H/1D 延遲執行壓測、Donchian 2D 參數高原與 CSCV PBO）：`.venv/Scripts/python.exe -B tools/strategy_robustness_audit.py --perms 1000 --seed 42`

- 告警先跳這台電腦的 Windows 通知；`~/.catos/owner-alert.json` 存在時再經 OmniKeep 發到手機（Telegram／Web Push／LINE，看你在 OmniKeep 設了哪些）。內容是 `{"omnikeep_root": "<OmniKeep 資料夾>", "python": "<OmniKeep 用的 python.exe>"}`。CatOS 用那個 Python 在子行程呼叫 OmniKeep 的 `app.owner_alert.send`，只取回各管道送達幾則，不讀 OmniKeep 的設定或金鑰。OmniKeep 不在、失敗或沒有任何管道送達：記下原因，本機通知照發，之後每 5 分鐘補送（約一小時後改等 6 小時重發）。同一個問題 6 小時重發一次，解除時手機收到一則「狀況解除」。
- 紀錄在 `outputs/demo-bot-guardian/`：`last_check.json`、`alerts.jsonl`（Guardian）、`autostart_check.json`、`autostart.jsonl`（閘門與每次啟動）、`errors.log`（兩支工具自己出錯；出錯也會告警）。模擬盤頁在監看超過 15 分鐘沒跑、或帶倉無停損時會標出來。
- 關掉自動接續：建立 `outputs/demo-bot-guardian/autostart.disabled`（內容不拘）。
- 限制：排程是「登入後才執行」，電腦重開機後要有人登入 Windows 才會接續與告警（不存密碼的 S4U 排程要系統管理員權限才能註冊，見 `docs/next-steps.md`）；電腦關機或兩個排程同時被移除時沒有任何東西會通知你；勿擾模式與鎖定畫面下 Windows 通知不一定看得到，所以才接手機。

## 研究資料

資料要自己抓，只呼叫 OKX 三個公開端點，不用金鑰。由 AI 代理代抓時，要先問過你（`AGENTS.md`「先問再做」）。下面以 BTC-USDT-SWAP、15m、90 天為例。另一台機器要用同一份資料時，以 `--end-ms` 重抓同一區間；資料集 id 相同，`candles.csv` 與 `funding.csv` 的雜湊應一致（`instrument.json` 可能因 OKX 更新欄位而不同）：

```bash
.venv/Scripts/python.exe -B tools/fetch_okx_candles.py --inst-id BTC-USDT-SWAP --bar 15m --days 90 --end-ms 1793764800000
```

工具每次請求至少間隔 0.25 秒、單次最多 150 次請求，遇到缺口、未收盤 K 線、分頁行為不符或資金費在結束前中斷就停止，不寫入任何檔案；`--days` 上限 1,830。範圍超過單次 150 次請求時用 `--resume` 分多次接續（`--max-requests` 至少 8；進度暫存在 `data/okx/.staging/`，每次抓完 K 線就先存，最後一次才寫入資料集）。

滾動驗證（walk-forward）可直接用這份資料：前端「滾動驗證」頁（`#/validation`）或 POST `/api/research/validations`。結果 schema 是 `catos.research.validation-result.v2`：逐根環境標籤改為各環境的 K 線數，逐根歸屬只留各環境彙總，各窗樣本外權益曲線超過上限時取樣，`data/okx` 的檔案在來源快照裡只記路徑與 sha256；績效與分環境合計仍以全部 K 線計算。送出時另檢查計算量 `windows × (候選數 × (warmup + train) + warmup + test) <= 250,000`，環境分類的回看根數上限 512，避免超過 30 秒逾時。本機以研究服務實測（6 窗、4 個候選、train 2000／test 1000）：4.35 秒，result.json 599,573 bytes（上一個工作包量測；之後來源快照內嵌的引擎原始碼變大，同一請求的 result.json 會略大，結果本體相同）。欄位見 `docs/research-validation-api.md`，方案比較與更多量測見 `docs/research-real-data-plan.md`。

第二個策略 Donchian 通道突破（`donchian-breakout`，2026-11-04 使用者選定）：收盤突破前 `entry_bars` 根的最高價做多、跌破最低價做空，收盤跌破／突破前 `exit_bars` 根的反向極值就平倉。`entry_bars` 2～960、`exit_bars` 1～959 且須小於 `entry_bars`，預熱至少涵蓋最高的 `entry_bars`。三個研究頁的送出對話框都可選策略。研究服務實測 12 格點（entry 96~384/96 × exit 24~72/24）、train 2000／test 1000／6 窗：4.85 秒，result.json 556,397 bytes。和 SMA 同計畫比較，成交從 582 筆降到 55 筆、淨損從 338.51 降到 58.52 USDT，但扣成本前的價格損益仍為負，6 窗 2 窗為正。比較與量測見 `docs/research-real-data-plan.md` 的「第二個策略」。

## 測試

後端測試分為**日常快測試組**（每次 push / PR CI 執行，目標 3 分鐘內完成，涵蓋核心邏輯、風控、帳務、研究、錢路徑性質測試與自裝檢查，不使用 `.skip` 跳過測試）與**完整套件**（含 16 支長時多日歷史重播與多子行程整合測試，歸入每日夜間 CI 與交付前完整驗證）：

後端快測試組（日常開發與 PR 驗證；加 `--list` 可檢視快／慢分層明細，加 `--slow-only` 可單獨補跑慢測試組）：

```bash
.venv/Scripts/python.exe -B tools/run_fast_tests.py
```

後端完整套件（全倉快＋慢測試，單行程約 25～30 分鐘）：

```bash
.venv/Scripts/python.exe -B -m unittest discover -s tests -p "test_*.py"
```

Python 靜態檢查（設定檔 `ruff.toml`）：

```bash
uvx ruff check <修改或新增的.py檔>
```

後端示範回測（純標準函式庫，印出合成 SMA 回測 JSON）：

```bash
.venv/Scripts/python.exe -B -m examples.closed_bar_demo
```

前端型別檢查、單元測試與建置：

```bash
npm --prefix frontend/cat-os-vite run typecheck
```

```bash
npm --prefix frontend/cat-os-vite test
```

```bash
npm --prefix frontend/cat-os-vite run build
```

端到端整合測試（以 `.venv` 的 Python 在 18870 起真實 local-sim 後端、18890 起 Vite proxy，用 headless Chrome 讀戰情台、實例監控、風控中心、系統日誌、策略中心與策略覆盤頁，驗證 Decimal 字串、無 NaN 與無展示假值；最後經代理送出一次合成資料的 SMA 滾動驗證、一次 Donchian 回測與一次 Donchian 滾動驗證，讀回測頁與滾動驗證頁核對參數、報酬與各窗淨損益）：

```bash
node frontend/cat-os-vite/tests/simulation_integration_test.mjs
```

同一指令也會以 Playwright Chromium 拖曳卡片分隔線、關閉與加回頁籤，並以手機寬度的 WebKit 開啟曝險與圖層面板、捲到頁底。互動案例失敗時，終端會印出對應的 Playwright trace 路徑。前端須可載入 Playwright（也可用 `PW_PATH` 指定模組路徑），並用相同版本的 Playwright 執行 `playwright install chromium webkit` 安裝瀏覽器。

需要本機可用的 Chrome／Edge headless 與已建好的 `.venv`。Chrome 156（本機 156.0.8078.80 實測）的 `--dump-dom` 輸出空白，請用 `npx playwright install --only-shell chromium` 安裝 Playwright 的 `chrome-headless-shell`；測試會自動找 `%LOCALAPPDATA%\ms-playwright` 下的版本，也可用環境變數 `CATOS_CHROME` 指定路徑；截圖預設寫到系統暫存目錄的 `catos-screens`，可用 `CATOS_SCREENS` 覆寫。`frontend/cat-os-vite/tests/integration_baseline_test.mjs` 需要 playwright（未納入依賴），本輪未執行。

## 架構

```text
瀏覽器（React 19 介面）        AI Agent（stdio MCP：catos/research_mcp.py）
   │  GET /api/workspace/simulation/{state,strategies,bots,bots/{id},risk,positions,events}
   │  POST /api/workspace/simulation/{bots/start,runs/{run_id}/stop}
   │  研究 HTTP /api/research/*
   ▼
FastAPI (127.0.0.1:8770)  catos/workspace_api.py
   ├─ 介面靜態檔  frontend/cat-os-vite/dist（Vite 建置；開發時改用 8890 的 Vite 代理）
   ├─ local-sim 控制面  catos/local_sim_control*.py（單槽、request_id 冪等、state_version／domains）
   │     └─ runner → LocalSupervisor（catos/supervisor.py）
   │            ├─ Worker 子程序：catos/worker.py，JSON IPC（catos/ipc.py），只回純資料意圖
   │            │     └─ 策略由 catos/strategy_registry.py 依 manifest 驗證雜湊後載入
   │            ├─ 風控：catos/risk.py（R1 日基準、Soft／Hard 鎖存、曝險預算）、catos/protection.py（P6）
   │            ├─ 執行：catos/execution.py → catos/fake_exchange.py（v1 唯一交易所）
   │            └─ 帳本：catos/journal.py，SQLite WAL，schema 7，所有金額為 Decimal 字串（TEXT）
   └─ 研究：catos/research*.py（Closed Bar Decimal 回測、Optuna、OOS 驗證）
```

不變量：所有金額、價格、部位以 `Decimal`／SQLite `TEXT` 處理，禁止 float；Supervisor 獨佔交易出口、風控與寫庫，Worker 不持憑證、不連網；風控鎖存只能人工解除。完整規則見 `AGENTS.md`。

## v1 不包含

2026-11-04 v1 驗收時沒有 OKX 模擬盤、交易所端保底停損、模擬盤的 Kill-Switch 清倉與多策略組合，這些之後都做好了。現在仍然沒有的：

- OKX 實盤（Live）的任何連線與下單。
- 市場情報（Yaozi）：2026-11-11 拆成獨立專案，程式、測試與文件都不在本 repo；之後以獨立服務的方式接回來，不共用程式碼。
- 策略覆盤：需要 Demo／實盤的成交與權益歷史；前端「策略覆盤」頁標示「v1 未啟用」，不顯示任何示範數字。
- 門檻修改與單一 Bot re-arm 的 HTTP。
- Kill-Switch 在本機模擬不平倉：觸發後所有 run 在下一根 K 線前停止、帳本鎖存，部位留在帳本。OKX 模擬盤會用市價單清倉。

## 如何更新

1. 先停止 CatOS（在啟動視窗按 `Ctrl+C`；若有安裝 Windows 工作排程，請先暫停）。
2. 備份 `outputs\`（本機帳本與紀錄）與 `%USERPROFILE%\.catos\`（金鑰與核准紀錄；請勿放進專案資料夾或上傳）。
3. 在專案資料夾拉取最新版並重新啟動：

```powershell
git pull
.\start.bat
```

`.\start.bat` 會自動檢查 Python 套件與前端是否需要重建；啟動後建議再跑一次 `.venv\Scripts\python.exe -B tools\selfhost_doctor.py` 確認環境正常。

## 如何回報問題

- **一般問題與使用卡關**：先查看 [`docs/known-issues.md`](docs/known-issues.md)，再到 GitHub 開 Issue（可使用 Bug Report 範本），附上 CatOS 版本、`.venv\Scripts\python.exe -B tools\selfhost_doctor.py` 的輸出與重現步驟。**請勿在 Issue 貼上 API 金鑰、secret、passphrase 或含私密資料的檔案。**
- **安全弱點或憑證相關問題**：請勿公開開 Issue，依 [`SECURITY.md`](SECURITY.md) 的方式回報。

## 文件索引

- [`docs/risk-disclosure.md`](docs/risk-disclosure.md)：風險說明，使用前先讀。
- [`docs/known-issues.md`](docs/known-issues.md)：已知問題、使用限制與下一版待辦。
- [`docs/builder-code.md`](docs/builder-code.md)：Builder Code 與維護者分潤的揭露。
- [`docs/using-ai-agents.md`](docs/using-ai-agents.md)：代理能做什麼、什麼要先問你、怎麼放寬。
- [`CHANGELOG.md`](CHANGELOG.md)、[`docs/release-plan.md`](docs/release-plan.md)：更新紀錄，以及版本與發布方案（草案）。
- `AGENTS.md`：給代理讀的專案規則、不變量與工作流程。維護者自己的授權紀錄在 `docs/maintainer-authorizations.md`，對其他人無效。
- `docs/selfhost-install.md`：在自己的電腦安裝：需求、金鑰位置、組合歷史資料、排程與限制；`tools/selfhost_doctor.py` 是配套的唯讀自檢。
- `docs/simulation-api-contract-draft.md`：local-sim 控制面投影 HTTP 契約與第 3／4 步、v1.1 實作紀錄。
- `docs/next-steps.md`：v1 之後的候選工作包、建議順序與收尾雜項。
- `docs/research-real-data-plan.md`：研究線（真實歷史 K 線）方案、採集授權範圍與實作紀錄。
- `docs/research-validation-api.md`：滾動驗證任務的請求、限制與結果欄位（v2）。
- [`docs/research/strategy-research-synthesis-and-gates.md`](docs/research/strategy-research-synthesis-and-gates.md)：策略研究總吸收報告（2,708 次試驗淘汰帳本、四項風控營運規格、五條防敷衍研究守門規範與 1A 補驗追蹤規格）。
- `docs/backend-frontend-integration-map.md`：研究與模擬 API 的請求範例與欄位對照（2026-10-25 的交接文件，狀態敘述已過時，範例仍可用）。
- `docs/worker.md`：Worker／IPC 契約與策略登錄。
- `docs/step2-research-to-bot.md`：研究策略核准、Bot 歷史重播與一致性比對（第 2 步）；設計與決策見 `docs/step2-research-to-bot-proposal.md`。
- `docs/archive/`：落後 v1 實作的歷史文件（架構評估、交接）。
- 開發過程的交接、評估與逐輪驗收紀錄不在 `main`，保留在 `archive/dev-history` 分支。

</details>

## 授權

MIT License，見 `LICENSE`。本專案僅供研究與模擬交易，不構成投資建議，不保證獲利，使用風險自負（[`docs/risk-disclosure.md`](docs/risk-disclosure.md)）。
