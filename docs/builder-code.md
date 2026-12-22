# Builder Code 與分潤揭露

**CatOS 送到 OKX 的每一張委託都帶維護者的 Builder Code。OKX 會依它把部分交易手續費分給維護者，維護者因此有金錢上的利益。**

- 代碼是 `41cb53c54d6dABDE`，寫在委託的 `tag` 欄位。
- 開倉、加倉、平倉、保底停損與緊急全平都帶，永續與現貨也都帶。
- 程式沒有關閉它的設定。不想帶這個碼，就不要用 CatOS 接 OKX；MIT 授權允許你自己改程式，改過的版本要自己負責測試與維護。
- 回測、本機模擬與 Paper 不送單到 OKX，和這件事無關。

## 現在會不會產生分潤

目前的版本只能連 OKX 模擬盤，用的是模擬資金，沒有真實手續費，所以預期不會有分潤。OKX 的規則沒有單獨說明模擬盤。

如果以後開放實盤，上面的揭露就會變成真的金流。開放前會先更新這一頁，並在介面上揭露。

## OKX 的規則怎麼寫

2026-12-23 查閱，以 OKX 頁面的最新內容為準：

| 問題 | OKX 的說法 |
| --- | --- |
| 誰付給維護者 | OKX 付給 AI Builder（[佣金規則](https://www.okx.com/en-us/help/ai-builder-program-commission-rules)） |
| 怎麼算 | 符合資格交易的淨手續費乘上比例（[整合說明](https://www.okx.com/en-gb/help/ai-builder-program-integration-guide)） |
| 比例 | 核准後 35%，最高 50%，依 Builder 等級而定（同上） |
| 誰的交易不算 | 手續費等級 VIP 4 以上、適用特殊費率的使用者，以及 Builder 自己的交易等（佣金規則） |
| 你的手續費會不會變高 | **兩頁都沒有寫。** 請以你自己帳戶的實際費率為準 |

## 這會怎麼影響 CatOS

交易越多、金額越大，手續費就越多，維護者的分潤也可能越多。這和「少交易、少付成本」的使用者利益有衝突，所以：

- 預設倍率是 `1.0x`，調高要你自己決定。
- 回測會把手續費單獨列出來，讓你看到成本吃掉多少。
- 策略與預設值的改動都在公開的 git 歷史裡，可以檢查。

## 介面還沒有揭露（待辦）

目前只有文件寫了分潤，介面沒有。`frontend/cat-os-vite/src/pages/live.tsx:37` 只顯示代碼，沒說維護者會拿到分潤。公開發布前要補：

- [ ] 四大策略的啟用確認框：`frontend/cat-os-vite/src/components/catos/instance-dialogs.tsx`，放在「確認啟用」的說明下面。
- [ ] 單幣 Bot 的啟動抽屜：`frontend/cat-os-vite/src/components/catos/demo-deploy-drawer.tsx`，放在確認字輸入框上面。
- [ ] 系統設定頁：`frontend/cat-os-vite/src/v2/components/SystemSettingsContent.tsx`，放一段固定說明。
- [ ] `live.tsx:37` 的中英文說明補上「維護者會因此獲得 OKX 分潤」。

建議文字：

> 這張委託會帶 CatOS 維護者的 Builder Code。OKX 會把部分手續費分給維護者。目前是模擬盤，沒有真實手續費。
