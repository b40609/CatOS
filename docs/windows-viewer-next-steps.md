# Windows 試用包交接

基於 #45 的 dab99b88，只開放記憶體連線、查永續張數及本機組合策略停止留倉。沒有啟動或下單入口。新安裝沒有可停的機器人，無法控制其他安裝或 OKX 平台的機器人。

Windows x64、Python 3.14 與 Node 建置環境下先執行 `npm --prefix frontend/cat-os-vite ci`，再執行 `python tools/windows/build.py C:\temp\CatOS-new`。目標資料夾必須尚未存在。可在最後附上原 Windows 草稿的 ZIP 路徑，僅重用經 SHA-256 核對的 runtime。

整個資料夾一起交付。雙擊 `CatOS.bat`，服務使用隨機本機埠，關閉命令視窗結束。資料在 %LOCALAPPDATA%\CatOS-v1，金鑰只留在服務記憶體，第一次連線綁定模擬帳戶。只用單幣種保證金、單向持倉及唯讀權限。

離線驗證用 `CatOS.bat --offline-test`，手動開啟印出的網址，三欄只填假值。每次使用全新暫存目錄與假 OKX，預置一筆運行中策略狀態，沒有交易排程。確認 DOGE -2 張、BTC 3 張，按「停機器人」確認後狀態改為已停止且兩筆持倉不變。

2026-12-29 已在 Windows 實測一般入口與離線四步，專項 8 項、前端 146 項、型別檢查、建置與隔離整合 19 項通過。未經獨立驗收。真實模擬金鑰及運行中的交易程序未驗證。
