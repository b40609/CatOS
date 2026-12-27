# Windows x64 免安裝測試包

給試用者看[一頁說明](../tools/windows/開始使用.txt)。只交付一個 ZIP，請使用全新的本機程式目錄。保留 #41 的介面、三策略預設與第四個策略選項。首頁用合成行情，不會自動連 OKX。原網頁仍可能向 Google 請求字型。

## 選型

| 方案 | 未簽章時的警告與防毒 | 下載與啟動 | 換版與紀錄 | 策略與外掛 | 維護 |
| --- | --- | --- | --- | --- | --- |
| 官方嵌入式 Python ＋ ZIP | 批次檔可能被攔，沿用官方二進位檔 | 含標準庫與研究依賴，解壓一次 | 解到新目錄，沿用外部資料 | 保留 Python 檔、子程序、資料夾策略 | 固定版本與雜湊，沿用網頁建置 |
| PyInstaller 資料夾版 | 自製啟動 EXE 也可能警告 | 有機會裁掉未使用模組，仍需 ZIP | 同樣要分離資料 | 動態匯入和來源檔雜湊需要額外收檔，研究子程序入口要改 | 維護打包規格及每版匯入測試 |
| PyInstaller 單檔版 | 新 EXE 和執行時解包都可能受檢 | 單個壓縮檔，每次啟動要解到暫存區 | 資料必須放在解包區外 | 同上，另需處理暫存路徑 | 需另測暫存權限、異常中止與清理 |

選第一種。這批使用者只需解壓一次，既有研究 Worker 會呼叫同一個 Python，且策略驗證要讀原始位元組。另兩種未製作，大小與攔截率沒有實測比較。機制參考 [ComfyUI Portable](https://docs.comfy.org/installation/comfyui_portable_windows) 的內附 Python 與批次啟動、[CPython 嵌入套件](https://docs.python.org/3/using/windows.html#the-embeddable-package)、[PyInstaller 解包流程](https://pyinstaller.org/en/stable/operating-mode.html#bundling-to-one-file) 與 [Microsoft SmartScreen 信譽說明](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation)。

## 重包與驗證

建置機需要 Windows x64、Python 3.14（含 pip）、Git、Node.js 22.12 以上與 npm。從本分支根目錄執行一條命令，試用者不需要這些工具。

```powershell
py -3.14 tools/windows/build.py
```

- 在乾淨的打包分支整合 #41 最新提交後重跑。先核對新增的匯入、資源與鎖檔，再檢查資料格式是否仍相容。若有新的套件，更新 Windows wheel 清單與 SHA-256，核對 [Python 下載雜湊](https://www.python.org/downloads/release/python-31411/) 及 PyPI 來源。建置用 pip download，不安裝到系統。網頁在獨立目錄以 npm ci 和 npm run build 產生。
- 只帶指定的 CatOS 原始碼、研究樣本及 manifest、Vite 輸出、啟動器、說明、授權與鎖定的執行環境。輸出 `dist/CatOS-Windows-x64.zip`、同名 `.files.txt`（逐檔 SHA-256、位元組數和路徑，含內層標準庫）及 `.sha256`。重新建置會更新這三個檔案，時間戳可能不同。請先留一份舊 ZIP 驗換版。
- 發現禁止的路徑、疑似金鑰、CatOS 內容含個人姓名或本機路徑會中止。官方 Python 和 wheel 由固定雜湊驗證，也掃檔名與金鑰特徵。上游自帶 Unicode 名稱、文件示例和建置機路徑，不對其套用個人姓名與路徑規則。特徵掃描無法辨認所有任意密文。
- `py -3.14 tools/windows/smoke.py` 會在暫存目錄解壓兩次，清空子程序 PATH，使用自己的埠和使用者資料，測試四策略、重啟、更新、占埠、跨版本互斥及外部策略 Worker。加 `--previous 舊版.zip` 測真實升版，加 `--browser` 用既有 Playwright 與 Chromium 代替 API 操作首頁。只用可信的舊包。測試停用自動開瀏覽器。
- GitHub Actions 的 Windows beta ZIP 在疊到 #41 分支的 PR 上執行，或工作流進到預設分支後手動執行。自測通過才上傳 ZIP 和清單，保留三天，無發版權限。

## 資料邊界

啟動器將 `%LOCALAPPDATA%\CatOS\Beta` 傳給服務，使用這裡的跨版本鎖與 `trial-v1`。本機局、研究結果、行情資料和選用的模擬盤紀錄一起保留。自訂研究策略放在同層的 `strategies/<id>/`，原有白名單和雜湊檢查不變。未提供任意外掛安裝、CLI 或 MCP。憑證仍僅在使用者主動連線時交給 #41 處理，啟動器不搜尋或儲存金鑰。瀏覽器偏好保留在同一個瀏覽器設定檔與來源，固定使用 127.0.0.1:8876。若占用，不打開該網址。只靠本機原檔延續資料，沒有舊版匯入或備份還原工具。
