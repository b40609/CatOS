# 組合模擬盤的本機故障演練

**還有一項對帳風險。** 當查單失敗、改查成交明細時，若同一頁重複列出同一筆成交，`confirm_order_from_fills` 會把它加兩次。測試送入同一個 `instId / ordId / tradeId / billId` 的兩列，實際只成交 1 張（0.01 BTC）、費用 0.05 USDT，卻得到 `FILLED`、0.02 BTC、費用 0.10 USDT。這是故障注入的結果，沒有證據顯示 OKX 實際會重複給列。

已重現失敗，保留為 `test_duplicate_fill_with_same_trade_id_cannot_prove_full_execution`，標為 `expectedFailure`。因此 CI 綠燈仍有這個缺口。下單程式不在本次可改範圍。後續應在 [成交明細彙總](../catos_lite/okx_demo_client.py#L776) 驗證成交身分，避免重算相同成交，遇到同一識別碼內容矛盾時保持未確認。修正時移除標記，連同兩筆不同成交的對照案例重驗。

## 本機重現

在已裝好 Python 依賴的 repo 根目錄執行，不用啟動工作台或設定個人金鑰。

```powershell
.venv/Scripts/python.exe -B -m tests.test_okx_loopback -v
```

每項 HTTP 測試印出實際埠、請求數、假委託數與故意斷線次數。每次建立新的假金鑰檔、SQLite 測試帳本和總開關路徑，測完關閉監聽並清除測試目錄。沒有對正式程式加入改網址的選項。

- [既有 HTTP 假交易所](../tests/test_catos_lite_phase_b.py#L573) 只綁定 `127.0.0.1:0`，由系統分配埠。[測試傳輸](../tests/portfolio_phase_b_launcher.py#L36) 固定直連 IPv4 回環位址，使用相對路徑，沒有代理或自動跳轉。
- [連線檢查](../tests/test_okx_loopback.py#L130) 在主程序和重新對帳的子程序都會攔截 Python 名稱解析與連線，僅放行該次監聽的位址和埠。每條 TCP 連線以實際對端、伺服器收到的 Host、路徑、模擬盤標頭和總筆數交叉核對。另以替身驗證錯誤主機及埠在抵達系統呼叫前即被擋下。
- 範圍是 `catos_lite` 組合 REST 客戶端的測試流量。未做全機封包擷取，未測真 OKX、TLS、WebSocket、單幣 Bot、正式排程、真金鑰或實際撮合。

## 2026-12-27 自測

13 個 HTTP 案例共 245 次請求，包含 10 次假委託、2 次成交後斷線，外部連線 0。另有 1 個目的地攔截測試。共 13 項通過、1 項已知失敗，未經獨立驗收。

| 情境 | 觀察 |
| --- | --- |
| 設定及權限 | 假檔案經正式解析器讀取。錯 key、簽章、口令各回 401。唯讀或含提幣權限會擋下，讀取加交易可通過。 |
| 時鐘及限流 | 差 60 秒回 50102。50011 的 HTTP 200、429 都會回報錯誤，沒有自動重送。校時或限流解除後由測試重新查詢。 |
| 開倉、部分成交、拒單 | 2 張換算為 0.02 BTC。部分成交 1 張，重查兩次再撤餘單，仍只計 1 張和一次費用。51008 拒單沒有部位。 |
| 斷線及重新對帳 | 成交後斷線，用同一 clOrdId 查回。若查單又回 50013，保留 UNKNOWN、擋下預檢。新 Python 程序重開帳本後補查入帳，每案只有 1 次假委託。 |
| 觸及組合硬線 | 權益由 10,000 降至 8,500，只減倉市價賣出 2 張，反彈和重開帳本後維持鎖定。第一次平倉被拒時保留 2 張及鎖定，下一輪再平至 0。 |

## 官方格式與假設

- [OKX V5 REST 認證](https://www.okx.com/docs-v5/en/#overview-rest-authentication) 與 [模擬盤](https://www.okx.com/docs-v5/en/#overview-demo-trading-services) 指定 UTC 時間戳、包含查詢字串的簽章輸入、HMAC-SHA256、Base64 及 `x-simulated-trading: 1`。伺服器獨立驗算收到的原始位元組。
- [帳戶設定](https://www.okx.com/docs-v5/en/#trading-account-rest-api-get-account-configuration)、[下單](https://www.okx.com/docs-v5/en/#order-book-trading-trade-post-place-order)、[查單](https://www.okx.com/docs-v5/en/#order-book-trading-trade-get-order-details) 與 [成交明細](https://www.okx.com/docs-v5/en/#order-book-trading-trade-get-transaction-details-last-3-days) 用來核對權限、外層 `code/msg/data`、單筆 `sCode/sMsg`、累計 `accFillSz` 及單筆 `fillSz`。
- [錯誤碼表](https://www.okx.com/docs-v5/en/#error-code-rest-api) 列出 50011 可為 200 或 429、50013 為 429，50102、50105、50111、50113 為 401。修正了舊假交易所把 50013 回成 200，以及 BTC 持倉誤用 DOGE 價格的問題。
- **假設與簡化**：只提供本案例消費的欄位，訊息文字可能縮短。餘額、費用、同一商品標記價等於行情、成交順序、可見時間、斷線、重複列和重試時點都是本機劇本。限流由測試指定，沒有模擬真實頻率窗口。
