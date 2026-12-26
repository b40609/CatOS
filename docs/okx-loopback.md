# 組合模擬盤的本機故障演練

**已修正補查成交重算。** 原本把同一張成交回傳兩次，會將 0.01 BTC 誤報為 0.02 BTC 全成，費用也從 0.05 變成 0.10 USDT。現在尚未證實全成就維持未確認。符合原有撤單判定條件後，只保留 0.01 BTC 和 0.05 USDT。原失敗案例已移除 `expectedFailure`。

## 成交身分和分頁

- [OKX 訂單頻道](https://www.okx.com/docs-v5/en/#order-book-trading-trade-ws-orders-channel) 明示例外時可能重複推播，應在同一商品內按 `tradeId` 去重。[最近三日 REST 成交明細](https://www.okx.com/docs-v5/en/#order-book-trading-trade-get-transaction-details-last-3-days) 列出 `instId`、`ordId`、`clOrdId`、`tradeId` 和 `billId`。每頁至多 100 筆，`after` 查較舊的帳單，`before` 查較新的帳單。
- **推測與防護**：未查到 REST 對跨頁或重試重複的明確保證。將推播的 `(instId, tradeId)` 規則用在 REST，每次先限於本帳戶、本商品及本機委託編號，再核對交易所委託編號和方向。不同成交即使價格、數量、毫秒時間全相同也分開算。缺少識別、識別相同但內容矛盾、超額成交都不結案。
- [共用補查](../catos_lite/okx_demo_fills.py#L25) 假設同一商品較舊的數字型 `billId` 較小，以該頁最小值向前翻。單次掃描上限 10 頁，游標不前進、缺頁或超出掃描上限時保留未確認。足額才立即確認；部分或空結果要通過原有掛單及時間條件，並換頁長再次讀取，逐筆相符才可結案。若交易所連續兩次靜默漏掉相同成交，單靠明細無從證實完整性。
- 每次輪詢、重連或重啟都從第一頁重建累計值，按 `clOrdId` 更新同一筆帳本紀錄，不把本輪加到上一輪。沒有改資料庫結構，也不回寫過去已結案的帳本。

## 其他累加點核對

| 位置 | 檢查結果 |
| --- | --- |
| [送單結果不明或查單忙碌](../catos_lite/okx_demo_client.py#L765)、[查無委託](../catos_lite/okx_demo_reconcile.py#L369) | 原本兩處都直接加總數量、名目金額和費用。現在共用同一套去重，按唯一成交計加權均價與費用。 |
| [持倉快照](../catos_lite/okx_demo_client.py#L295) | 同商品、保證金模式及方向的相同快照只留一次，內容矛盾就中止。 |
| [帳本寫入](../catos_lite/okx_demo_store.py#L680) | 先前只守住較大成交量，舊回應仍能覆蓋均價和費用。現一併保留，過時的未完成回應也不能重開終態。 |
| [現貨歸屬](../catos_lite/okx_demo_store.py#L526) | 原本買入 0.5 BTC、扣 0.0005 BTC，賣光實收的 0.4995 BTC 後仍有帳面殘量。現在同一筆交易內把每張委託的累計扣幣量寫入既有 `demo_kv`，正式對帳、預演和持倉起點都採淨變動。成交進度仍採毛量。 |
| [追價與配對](../catos_lite/reconciler.py#L251) | 換單後才累加不同委託的成交。同一委託取最大累計量，已移除重複求和。配對和混合策略按實收幣量避險，測試買入 5 BTC、扣 0.005 BTC 後，配對空單從 5 降為 4.995 BTC。 |
| [資金費與 ADL](../catos_lite/okx_demo_client.py#L316)、[尾部防線](../catos_lite/portfolio_runtime.py#L651) | 前兩者按帳單編號去重，ADL 另核對持倉差額。尾部防線只扣已套用量以外的增量。這些路徑維持原狀。 |

## 本機重現

在已裝好 Python 依賴的 repo 根目錄執行，不用啟動工作台或設定個人金鑰。

```powershell
.venv/Scripts/python.exe -B -m tests.test_okx_loopback -v
.venv/Scripts/python.exe -B -m tests.test_okx_fill_replay -v
```

每項 HTTP 測試印出實際埠、請求數、假委託數與故意斷線次數。每次建立新的假金鑰檔、SQLite 測試帳本和總開關路徑，測完關閉監聽並清除測試目錄。沒有對正式程式加入改網址的選項。

- [既有 HTTP 假交易所](../tests/test_catos_lite_phase_b.py#L573) 只綁定 `127.0.0.1:0`，由系統分配埠。[測試傳輸](../tests/portfolio_phase_b_launcher.py#L36) 固定直連 IPv4 回環位址，使用相對路徑，沒有代理或自動跳轉。
- [連線檢查](../tests/test_okx_loopback.py#L130) 在主程序和重新對帳的子程序都會攔截 Python 名稱解析與連線，僅放行該次監聽的位址和埠。每條 TCP 連線以實際對端、伺服器收到的 Host、路徑、模擬盤標頭和總筆數交叉核對。另以替身驗證錯誤主機及埠在抵達系統呼叫前即被擋下。
- 範圍是 `catos_lite` 組合 REST 客戶端的測試流量。未做全機封包擷取，未測真 OKX、TLS、WebSocket、單幣 Bot、正式排程、真金鑰或實際撮合。

## 2026-12-27 自測

13 個 HTTP 案例共 247 次請求，包含 10 次假委託、2 次成交後斷線，外部連線 0。另有 1 個目的地攔截測試，14 項全部通過。未經獨立驗收。

完整 Python 首輪 117 檔、1,800 項。真行情測試會查禁用目錄，被本機安全掛鉤攔下，未重試。修正後含新增案例，分批重驗 1,738 + 63 = 1,801 項，1,799 通過、1 缺本機資料跳過、1 既有預期失敗（單策略總開關尾端紀錄遺失），無其他失敗。另重驗 43 項配對、全平與重讀案例，全部通過，不重複計入。 受限案例見[真行情目錄檢查](../tests/test_release_newcomer_small.py#L579)。首次測試的暫存目錄位於 `.venv` 內，導致 6 個排程路徑案例誤判，改用同一工作樹內獨立的測試暫存目錄後通過。

[隨機對照](../tests/test_okx_fill_replay.py#L195) 用記憶體假交易所與臨時 SQLite 帳本，種子 20261227。每組先產生 15 筆唯一成交，再混入重複、亂序及重疊分頁，隨機讓第二頁或第三頁斷線。檢查未結案、補抓、重新排序再輪詢後的每筆費用及累計持倉，每 10 組另重開帳本和客戶端。500 組共 7,500 筆唯一成交，最後淨部位 −6.34 BTC、費用 34.1641 USDT，逐組持倉與逐單費用差異均為 0。

[費用案例](../tests/test_okx_fill_replay.py#L129) 依官方成交明細的正負號處理 `fee`，扣費為負、返佣為正。帳上以正數表示成本，0.015 USDT 扣費與重複出現的 0.005 USDT 返佣合計為 0.01 USDT。現貨扣幣按成交價換算，查單只有均價時用均價估值。費用合計保留 Decimal 精度。未驗獨立 `rebateCcy` 與 `rebate` 拆分欄位、第三種幣別付費或既有錯帳修復。

| 情境 | 觀察 |
| --- | --- |
| 設定及權限 | 假檔案經正式解析器讀取。錯 key、簽章、口令各回 401。唯讀或含提幣權限會擋下，讀取加交易可通過。 |
| 時鐘及限流 | 差 60 秒回 50102。50011 的 HTTP 200、429 都會回報錯誤，沒有自動重送。校時或限流解除後由測試重新查詢。 |
| 開倉、部分成交、拒單 | 2 張換算為 0.02 BTC。部分成交 1 張，重查兩次再撤餘單，仍只計 1 張和一次費用。51008 拒單沒有部位。 |
| 斷線及重新對帳 | 成交後斷線，用同一 clOrdId 查回。若查單又回 50013，保留 UNKNOWN、擋下預檢。新 Python 程序重開帳本時查單仍失敗，兩筆成交各回兩次，只入帳 0.02 BTC、費用 0.05 USDT。每案只有 1 次假委託。 |
| 觸及組合硬線 | 權益由 10,000 降至 8,500，只減倉市價賣出 2 張，反彈和重開帳本後維持鎖定。第一次平倉被拒時保留 2 張及鎖定，下一輪再平至 0。 |

## 官方格式與假設

- [OKX V5 REST 認證](https://www.okx.com/docs-v5/en/#overview-rest-authentication) 與 [模擬盤](https://www.okx.com/docs-v5/en/#overview-demo-trading-services) 指定 UTC 時間戳、包含查詢字串的簽章輸入、HMAC-SHA256、Base64 及 `x-simulated-trading: 1`。伺服器獨立驗算收到的原始位元組。
- [帳戶設定](https://www.okx.com/docs-v5/en/#trading-account-rest-api-get-account-configuration)、[下單](https://www.okx.com/docs-v5/en/#order-book-trading-trade-post-place-order)、[查單](https://www.okx.com/docs-v5/en/#order-book-trading-trade-get-order-details) 與 [成交明細](https://www.okx.com/docs-v5/en/#order-book-trading-trade-get-transaction-details-last-3-days) 用來核對權限、外層 `code/msg/data`、單筆 `sCode/sMsg`、累計 `accFillSz` 及單筆 `fillSz`。
- [錯誤碼表](https://www.okx.com/docs-v5/en/#error-code-rest-api) 列出 50011 可為 200 或 429、50013 為 429，50102、50105、50111、50113 為 401。修正了舊假交易所把 50013 回成 200，以及 BTC 持倉誤用 DOGE 價格的問題。
- **假設與簡化**：只提供本案例消費的欄位，訊息文字可能縮短。餘額、費用、同一商品標記價等於行情、成交順序、可見時間、斷線、重複列和重試時點都是本機劇本。限流由測試指定，沒有模擬真實頻率窗口。
