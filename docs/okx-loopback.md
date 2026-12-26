# 組合模擬盤的本機故障演練

**PR #35 保留草稿，待獨立重驗。** 舊版把同一筆成交回傳兩次算成兩筆，0.01 BTC 誤報成 0.02 BTC 全成，手續費也翻倍。上一版 84d2d324 已去重，但仍會把兩次相同的缺漏當成取消。這版以成交明細決定數量、價格、費用和返佣。查單負責確認身分與委託狀態。

## 獨立重驗指出的四個案例

[六項回歸](../tests/test_okx_fill_replay.py#L94) 在修正前全數失敗。另以失敗測試涵蓋直接開倉、市價單第二輪查詢斷線、零成交撤單與明細矛盾，以及更早期的委託欄位。

- 連續兩次只收到一筆，先記 0.999 BTC、60 USDT，保留未決。重開測試帳本再補到第二筆，合計 1.998 BTC、120 USDT。查無訂單、斷線、空頁或等待時間都不能證明已取消。沒有終態證據時會持續擋開倉，超出 REST 可查期間可能需要人工核對。
- 現貨賣出後有 0.0000999 BTC 的正數成交返佣，按成交價折算成本 −5.994 USDT。查單的拆分欄位不再重複加計。全平重新讀取交易所和帳本，任一方仍有部位或有未決委託都回報未完成，保留外部部位不處置。
- 撤單回應的費用欄位留白仍保留 60 USDT。若查單表示撤單且未成交，但明細有 1 張成交，先記 1 張並保持未決，等累計量吻合才結案。商品、客戶委託編號或方向不符的回應不能入帳。市價單第一次查到部分成交、第二次斷線仍保留已知成交。
- 舊帳已有委託且缺少新版追蹤標記時，歷史與預檢提示風險，禁止新單。歸屬不可靠時自動全平也會回報未完成。以 84d2d324 原版程式建立兩筆抵銷、費用合計 240 USDT 的隔離帳本，開啟與嘗試登記新單後 SQL 匯出完全相同。更早期的舊帳若已有委託，開啟時也不再為委託表補加 `ref_px`。這是保守篩查，無法據此斷定每本舊帳都有錯。沒有自動修復或解鎖。

## 成交身分和分頁

- [OKX 訂單頻道](https://www.okx.com/docs-v5/en/#order-book-trading-trade-ws-orders-channel) 明示例外時可能重複推播，應在同一商品內按 `tradeId` 去重。[最近三日 REST 成交明細](https://www.okx.com/docs-v5/en/#order-book-trading-trade-get-transaction-details-last-3-days) 列出 `instId`、`ordId`、`clOrdId`、`tradeId` 和 `billId`。每頁至多 100 筆，`after` 查較舊的帳單，`before` 查較新的帳單。
- **推測與防護**：未查到 REST 對跨頁或重試重複的明確保證。將推播的 `(instId, tradeId)` 規則用在 REST，每次先限於本帳戶、本商品及本機委託編號，再核對交易所委託編號和方向。不同成交即使價格、數量、毫秒時間全相同也分開算。缺少識別、識別相同但內容矛盾、超額成交都不結案。
- [共用補查](../catos_lite/okx_demo_fills.py#L25) 假設同一商品較舊的數字型 `billId` 較小，以該頁最小值向前翻。單次掃描上限 10 頁，游標不前進、缺頁或超出掃描上限時保留未確認。補查足額可結案。部分成交需明確撤單終態，且累計量須與成交明細一致。
- 每次輪詢、重連或重啟都從第一頁重建累計值，按 `clOrdId` 更新同一筆帳本紀錄，在既有 `demo_kv` 同一交易內保存成交編號、交易所委託編號、數量、價格、費用和幣別。後續回應必須包含全部已確認明細，缺少或矛盾時保留原紀錄。沒有新增資料庫結構。

## 其他累加點核對

| 位置 | 檢查結果 |
| --- | --- |
| [送單結果不明或查單忙碌](../catos_lite/okx_demo_client.py#L763)、[查無委託](../catos_lite/okx_demo_reconcile.py#L326) | 原本兩處都直接加總數量、名目金額和費用。現在共用同一套去重，按唯一成交計加權均價與費用。 |
| [持倉快照](../catos_lite/okx_demo_client.py#L294) | 同商品、保證金模式及方向的相同快照只留一次，內容矛盾就中止。 |
| [帳本寫入](../catos_lite/okx_demo_store.py#L702) | 先前只守住較大成交量，舊回應仍能覆蓋均價和費用。現一併保留，過時的未完成回應也不能重開終態。 |
| [現貨歸屬](../catos_lite/okx_demo_store.py#L545) | 原本買入 0.5 BTC、扣 0.0005 BTC，賣光實收的 0.4995 BTC 後仍有帳面殘量。現在同一筆交易內把每張委託的累計扣幣量寫入既有 `demo_kv`，正式對帳、預演和持倉起點都採淨變動。成交進度仍採毛量。 |
| [追價與配對](../catos_lite/reconciler.py#L251) | 換單後才累加不同委託的成交。同一委託取最大累計量，已移除重複求和。配對和混合策略按實收幣量避險，測試買入 5 BTC、扣 0.005 BTC 後，配對空單從 5 降為 4.995 BTC。 |
| [資金費與 ADL](../catos_lite/okx_demo_client.py#L315)、[尾部防線](../catos_lite/portfolio_runtime.py#L651) | 前兩者按帳單編號去重，ADL 另核對持倉差額。尾部防線只扣已套用量以外的增量。這些路徑維持原狀。 |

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

13 個 HTTP 案例共 258 次請求，包含 10 次假委託、2 次成交後斷線，外部連線 0。另有 1 個目的地攔截測試，14 項全部通過。未經獨立驗收。

本輪 Python 分批驗證結果見 [下一步](next-steps.md)。依隔離範圍排除上輪安全掛鉤已攔下的[真行情目錄檢查](../tests/test_release_newcomer_small.py#L579)，未重試。

[隨機對照](../tests/test_okx_fill_replay.py#L354) 用記憶體假交易所與臨時 SQLite 帳本，種子 20261227。每組先產生 15 筆唯一成交，再混入重複、亂序及重疊分頁，隨機讓第二頁或第三頁斷線。檢查未結案、補抓、重新排序再輪詢後的每筆費用及累計持倉，每 10 組另重開帳本和客戶端。500 組共 7,500 筆唯一成交，最後淨部位 −6.34 BTC、費用 34.1641 USDT，逐組持倉與逐單費用差異均為 0。

[費用案例](../tests/test_okx_fill_replay.py#L290) 依官方成交明細的正負號處理 `fee`，扣費為負、返佣為正。帳上以正數表示成本，0.015 USDT 扣費與重複出現的 0.005 USDT 返佣合計為 0.01 USDT。現貨扣幣按成交價換算，保留 Decimal 精度。只有查單摘要而無逐筆明細時不入帳。第三種幣別缺乏換算依據，保留未決。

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
- [錯誤碼表](https://www.okx.com/docs-v5/en/#error-code-rest-api) 列出 50004 為 400，51603 為 200，50011 可為 200 或 429、50013 為 429，50102、50105、50111、50113 為 401。修正了舊假交易所把 50013 回成 200，以及 BTC 持倉誤用 DOGE 價格的問題。
- [委託編號規則](https://www.okx.com/docs-v5/en/#order-book-trading-trade-post-place-order) 允許終態後重用 `clOrdId`，查單只回最新一筆。假交易所保留不同 `ordId` 的歷史明細，未結案重用回 51016。CatOS 的本機帳本以 `clOrdId` 為主鍵，同一帳本禁止重用，避免覆蓋舊單。
- **假設與簡化**：只提供本案例消費的欄位，訊息文字可能縮短。餘額、費用、同一商品標記價等於行情、成交順序、可見時間、斷線、重複列和重試時點都是本機劇本。限流由測試指定，沒有模擬真實頻率窗口。
