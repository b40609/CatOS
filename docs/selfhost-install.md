# 在自己的電腦安裝 CatOS

> 安裝前先讀[風險說明](risk-disclosure.md)。CatOS 不保證獲利，目前只能跑模擬。

CatOS 是本機專用的程式：每個人裝在自己的 Windows 電腦上，用自己的交易所金鑰，資料都留在自己的電腦。沒有帳號系統，也沒有伺服器替你代跑。

這份文件給第一次安裝的人看。裝完後先跑一次自檢，它會告訴你這台電腦還缺什麼：

```bat
.venv\Scripts\python.exe -B tools\selfhost_doctor.py
```

自檢只看、不改任何東西；金鑰檔只確認在不在，不會開啟。加 `--offline` 會跳過「排程」與「埠」兩項，加 `--json` 輸出給程式讀，CatOS 換了埠就加 `--port 8771`。結束碼 0 表示沒有擋住啟動的問題，2 表示有「失敗」項目要先處理。還沒有 `.venv` 時可以用系統的 Python 跑：`py -3 -B tools\selfhost_doctor.py`。

## 需要什麼

| 項目 | 需求 | 為什麼 |
| --- | --- | --- |
| 作業系統 | Windows 10／11 | 一鍵啟動、排程與安裝自檢只支援 Windows。帳戶鎖的程式有 macOS、Linux 的寫法，但整套安裝沒有在那裡驗證過，請當作不支援 |
| Python | 3.11 以上 | 執行與儲存只用 Python 與 SQLite |
| Node.js | 18 以上 | 只用來建置介面，執行時不需要 |
| Git | 任何近期版本 | 取得程式。不要用會轉換換行字元的方式複製資料夾，策略的雜湊會對不上 |

## 安裝與啟動

```powershell
git clone https://github.com/b40609/CatOS.git
cd CatOS
.\start.bat
```

第一次會建立 `.venv`、安裝套件、建置介面，然後開啟 `http://127.0.0.1:8770/`。我們實測約 7 分鐘（套件已有本機快取），網路慢會更久；視窗會顯示每一步的進度與花的時間，不要關掉它。之後再執行 `.\start.bat` 只會啟動服務；在視窗按 Ctrl+C 停止。

8770 被別的程式占用時 `start.bat` 會停下來告訴你，不會替你關掉那個程式。換一個埠就能啟動：

```powershell
.\start.bat -Port 8771
```

- 每次啟動都要加同一個 `-Port`；AI Agent 的 MCP 設定也要加 `--port 8771`（系統設定頁會顯示正確的指令）。
- 看門狗排程 `CatOS-Portfolio-SoakGuard-10m` 固定檢查 8770，換埠時請不要裝它，否則會一直告警。
- 一台電腦只能跑一份 CatOS，換埠或放在另一個資料夾都一樣：兩份會對同一個 OKX 帳戶各自下單。第二份會拒絕啟動。

不用 `start.bat`、照 README「手動安裝與啟動」也可以，兩種裝法自檢都認得。

想要桌面捷徑：

```bat
.venv\Scripts\python.exe scripts\setup_desktop_shortcut.py
```

它會在桌面建立「CatOS 網頁一鍵啟動」的 `.lnk` 與 `.bat`，只覆寫這兩個檔，桌面上其他檔案不動。桌面或 CatOS 資料夾的路徑含有這台電腦系統字碼頁以外的字元時（例如英文版 Windows 上的中文使用者名稱），Windows 做不出能用的 `.lnk`，腳本會說明並只留下 `.bat`，用 `.bat` 啟動即可。

## 本機模擬停在「待恢復」

模擬的收尾沒有得到確認（例如跑到一半就關掉視窗、電腦當機）時，那次 run 會停在「待恢復」，在你處理之前不能再啟動，重開 CatOS 也一樣。到「策略中心」的「本機模擬盤」按「確認釋放」：系統先確認沒有程序還握著那份帳本，再把那次 run 標成「失敗」，就能重新啟動。舊帳本會保留，不會刪。

## 裝完就能用的，和還要自己補的

不用金鑰、不用額外資料就能用：歷史回測、參數優化、滾動驗證（內建合成資料）、本機模擬（local-sim）。

**四大策略組合要用真實行情，需要一份歷史資料**，放在 `data\okx\btcdom-research\`。這個資料夾被 git 忽略，`git clone` 拿不到。沒有它（或不到 380 天）時：

- 組合的歷史回測與優化會改用內建的 420 日合成樣本，資料來源會標成「內建 420 日確定性體驗樣本」。數字是示範用的，不是真實績效。
- 首次安裝尚未下載行情時，Paper 不建立帳本、不顯示合成損益，畫面直接顯示「請先下載行情」與指令步驟；補齊行情後才建立單一 `lite_paper.sqlite3`。
- OKX 模擬盤的組合調倉會被擋下（若已有持倉且行情中途不完整，僅擋新增曝險；停止、減倉、平倉、帳戶級停損與手動全平仍可執行）。

要自己抓：

```bat
.venv\Scripts\python.exe -B tools\fetch_okx_multi_research.py --output-dir data\okx\btcdom-research --days 1825 --spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume
```

- 只呼叫 OKX 的公開端點，不用金鑰、不碰帳戶；每次請求間隔至少 0.25 秒。
- 內容是 10 檔 USDT 永續與 3 檔現貨約 5 年的 4H K 線，永續另有歷史資金費。資料量大，中斷後用同一個指令（`--resume`）接著抓。
- `--resume` 只跳過「結束時間相同」的已完成標的。結束時間預設是當下那一根 4H K 線的開頭（UTC 0、4、8…20 點換一次），中斷後跨過換線時間才重跑，已抓完的標的會整個重抓。要避免就自己固定結束時間：第一次與之後每次都加同一個 `--end-ms <毫秒時間戳>`（要對齊 4 小時、不能在未來）。
- 之後要補到最新，不用整包重抓：`.venv\Scripts\python.exe -B tools\shadow_archive_update.py`，一次約 25～40 次請求，只在檔尾追加。停更超過約三個月就接不上（OKX 不再提供那段資金費），要改回整包重抓。
- 抓完再跑一次自檢，「組合歷史資料」那一項會變成 OK。自檢會看每個標的的 K 線列數與資金費檔，空檔或不到 380 天不算數。
- **重新載入行情**：下載或續抓完成後，直接重新整理網頁並打開策略預覽，服務會在下一次讀取時自動重新載入行情檔並建立單一 Paper 帳本（`lite_paper.sqlite3`），無須重開服務。確認資料來源顯示「本機 OKX 真實歷史歸檔」（10 檔永續與 3 檔現貨須至少有 380 個連續共同交易日，各永續須有完整資金費）。
- 既有使用者若已有舊版以合成行情建立的 `lite_paper.sqlite3`，會維持原檔不自動換檔、不刪檔並顯示提示；需以真實行情重新體驗時可於下載完成後手動重置 Paper 帳戶。
- 啟用 OKX 模擬盤策略前會先唯讀驗證金鑰、帳戶模式（`acctLv=2`）、持倉模式（`net_mode`）與權限（須含 `trade`、不可含 `withdraw`），再線上補齊最新已收盤日線；預檢失敗不會排程，請修正後自行重新啟用。

## 接 OKX 模擬盤（選用）

CatOS 只連 OKX 模擬盤，程式裡沒有實盤模式。

接之前先知道：CatOS 送出的每一張委託都固定帶維護者的 Builder Code（`tag: 41cb53c54d6dABDE`），OKX 會依它把部分交易手續費分潤給維護者，程式沒有關閉的開關。模擬盤用模擬資金，不會有真實手續費。說明見 [`builder-code.md`](builder-code.md)。

1. 在 OKX 網頁切到「模擬交易」，建立一把模擬盤專用的 API 金鑰：權限勾「讀取」和「交易」，**不要勾「提幣」**。帳戶模式選「單幣種保證金」，持倉模式選「單向持倉」，四大策略組合只接受這個組合。詳細步驟見 README「OKX 模擬盤」。
2. 自己把金鑰存成檔案，不要貼給任何 AI Agent：
   - 單幣 Bot：`%USERPROFILE%\.catos\okx-demo.json`
   - 四大策略組合：`%USERPROFILE%\.catos\okx-demo-portfolio.json`（沒有這個檔時，組合會改用單幣 Bot 的金鑰）
   - 想放別的位置：設環境變數 `CATOS_OKX_DEMO_CREDENTIALS`（單幣）或 `CATOS_PORTFOLIO_DEMO_CREDENTIALS`（組合）指向檔案。
3. 檔案是 JSON，三個欄位：`api_key`、`secret`、`passphrase`。

找檔的順序（自檢會告訴你兩邊實際用到哪一個檔）：

- 設了環境變數就只認它指的檔。檔案不在也不會改找別的位置，模擬盤會連不上。
- 單幣 Bot：`.catos\okx-demo.json`。
- 組合：`.catos\okx-demo-portfolio.json`、`.catos\okx-demo-portfolio.txt`，都沒有就用單幣 Bot 的金鑰。

CatOS 不會去讀桌面上的金鑰檔（2026-12-22 起；之前會回退讀桌面的 `OKX_API.txt`）。桌面常被雲端硬碟同步，舊檔請自己搬到 `.catos\okx-demo.json`，內容不用改；自檢發現還缺金鑰、而桌面有這個檔時會提醒。

## 告警

出狀況時 CatOS 會跳這台電腦的 Windows 通知。要有人登入桌面才看得到；鎖定畫面或勿擾模式下不一定看得到。

手機告警目前只有一條路：經 OmniKeep（原作者的另一個自架工具）轉發，設定檔是 `%USERPROFILE%\.catos\owner-alert.json`，格式見 README「OKX 模擬盤」。沒有 OmniKeep 的話就沒有手機告警，請自己定時看介面的系統事件（2026-12-10 定案：非 OmniKeep 的通用手機通知管道，如使用者自備 Telegram Bot，列為 2026-12-18 後擴充路線）。

## 排程（選用）

沒有排程 CatOS 也能用，只是關掉視窗後不會有東西替你看著。排程都是 Windows 工作排程器的工作，註冊時會記下**當下這個資料夾**的路徑；之後搬動資料夾要重新註冊，自檢會指出哪個排程還指著舊位置。

| 排程 | 做什麼 | 註冊指令 |
| --- | --- | --- |
| `CatOS-Portfolio-SoakGuard-10m` | 每 10 分鐘檢查服務與組合模擬盤，寫每日對帳紀錄 | `.venv\Scripts\python.exe tools\portfolio_soak_guard.py --install-task`（可加 `--soak-start-day YYYY-MM-DD`） |
| `CatOS-IntelRadar-Scan-5m` | 每 5 分鐘掃描公開行情情報 | `.venv\Scripts\python.exe -m catos.intel_radar install-task` |
| `CatOS-Shadow-ArchiveUpdate` | 每天 00:00 UTC（台北 08:00）收盤後，把 `data\okx\btcdom-research` 補到最新（只用 OKX 公開行情）。有用影子跟跑才需要 | `.venv\Scripts\python.exe -B tools\shadow_archive_update.py --install-task`（加 `--print-only` 只看指令、不註冊） |
| `CatOS-Shadow-DailyTick` | 歷史行情補到當天 00:00 UTC 後，替影子跟跑每個槽位記一次帳（純模擬，不下單）。要和上一個排程一起裝 | `.venv\Scripts\python.exe -B tools\shadow_daily_tick.py --install-task`（加 `--print-only` 只看指令、不註冊） |
| `CatOS-Portfolio-Daemon`（進階，先看下面的說明） | 組合每日調倉的獨立排程行程 | `.venv\Scripts\python.exe -m catos_lite.portfolio_daemon install-task` |
| `CatOS-DemoBot-Guardian-5m`、`CatOS-DemoBot-Autostart-5m`、`CatOS-DemoBot-Run` | 單幣模擬盤 Bot 的監看與自動接續 | 目前沒有註冊指令，要照 README「OKX 模擬盤」的排程表在工作排程器手動建立 |

- 預設是「登入後才執行」（`--logon-type interactive`）。電腦重開機後要有人登入 Windows，排程才會跑。
- `--logon-type s4u` 可以不登入就跑、也不存密碼，但註冊時要用系統管理員身分開終端機。
- 排程停用（Disabled）時不會執行，自檢會列出來。
- **`CatOS-Portfolio-Daemon` 和 `start.bat` 預設模式不能並用。** `start.bat` 啟動的 8770 預設自己排程組合調倉（內嵌模式），並占住 `outputs\core-portfolio\scheduler.lock`；這時獨立排程行程一啟動就會因為拿不到鎖而結束（結束碼 3），等於沒裝。要用獨立排程行程，啟動 8770 之前先設環境變數 `CATOS_PORTFOLIO_SCHEDULER_MODE=external`（例如 `setx CATOS_PORTFOLIO_SCHEDULER_MODE external` 後重開終端機再執行 `start.bat`）。一般使用不需要它：用預設的內嵌模式就會每天調倉，差別只在關掉 8770 視窗後調倉也跟著停。
- **看門狗的起算日（`--soak-start-day`）在註冊排程時一併寫入。** 執行 `--install-task` 時若未指定 `--soak-start-day`，會自動把**註冊當日的台北日期（`YYYY-MM-DD`）**寫入排程動作參數（`-B tools\portfolio_soak_guard.py --once --soak-start-day <YYYY-MM-DD>`），不再落回原作者的 `2026-12-04`；需要指定特定起算日時可執行 `.venv\Scripts\python.exe tools\portfolio_soak_guard.py --install-task --soak-start-day 2026-12-10`。
- 單幣 Bot 的自動接續（`tools/demo_bot_autostart.py`）只認 repo 內建的那一份核准部署設定（`catos/deployment_profiles/core-tsmom-1d-btc-5k.json`），不能換成自己的（2026-12-10 定案維持寫死核准檔，避免放寬自動接續授權範圍）。

## 目前的限制與已定案邊界（2026-12-10 定案）

- **只能本機開，Tailscale 等反向代理不收進 repo（盤點 #2，2026-12-10 定案）。** 服務只聽 `127.0.0.1:8770`，沒有登入機制，從手機或別台電腦連不進來。請不要自己架反向代理或將無驗證的控制 API 暴露到整個 tailnet、區域網路或網際網路：介面上有啟動、停止與調倉的按鈕，任何連得到的人都能按。
- **非 OmniKeep 通用手機通知列為 2026-12-18 後擴充路線（盤點 #4，2026-12-10 定案）。** 現行版本僅提供本機 Windows 通知與選用的 OmniKeep 轉發；通用外部通知管道將於 2026-12-18 觀察期結束後另行規劃。
- **單幣自動接續維持寫死核准部署設定檔（盤點 #6，2026-12-10 定案）。** `tools/demo_bot_autostart.py` 僅限接續內建核准檔，不開放外部參數化。
- **切日與調倉維持固定台北時間 UTC+8（盤點 #11，2026-12-10 定案）。** 日損的切日（00:00）與組合每日調倉（08:05）固定用台北時間（改切日時區屬風控語意變更，維持不變）。在其他時區可以照常使用，介面與紀錄裡的「每日」請自己換算。
- **一台電腦一個使用者、一組金鑰。** 帳本、核准紀錄與 Kill-Switch 都是單一份，沒有多帳號。
- **介面偏好存在瀏覽器裡。** 主題、版面與追蹤清單換瀏覽器或清除網站資料後要重設。

## 如何更新

1. 先停止正在運行的單幣 Bot 或組合排程，並在 `start.bat` 視窗按 `Ctrl+C` 關閉本機服務。
2. 備份 `outputs/`（帳本、核准與紀錄）與 `%USERPROFILE%\.catos\`（本機金鑰與帳戶紀錄；不要放進 repo）。
3. 在專案資料夾更新程式碼並重新啟動：

```powershell
git pull
.\start.bat
```

`start.bat` 會自動核對 `requirements-lock.txt` 與前端 `package-lock.json`，有變動才重新安裝與建置。啟動後可再跑一次自檢確認狀態：

```bat
.venv\Scripts\python.exe -B tools\selfhost_doctor.py
```

若策略檔案或部署設定檔有變動，原本的核准紀錄不會沿用，請重新檢視並核准。

## 如何回報問題

- **一般安裝、操作或 Bug 問題**：請在 GitHub Issues 使用 [Bug 回報範本](../.github/ISSUE_TEMPLATE/bug_report.md) 回報，附上 `git rev-parse --short HEAD`、Windows／Python／Node.js 版本、`selfhost_doctor.py` 的輸出摘要（先遮蔽任何個資）與重現步驟。
- **不要貼出任何 API 金鑰、密碼或帳戶資訊**；若金鑰疑似外洩，請先到 OKX 撤銷。
- **安全弱點**：請依 [`SECURITY.md`](../SECURITY.md) 私下回報，不要寫在公開 Issue。
