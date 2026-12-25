# 版本與發布方案（已定案 `v0.5.0-beta.1`）

2026-12-23 撰寫、2026-12-25 維護者定案第一個公開試用版使用 `v0.5.0-beta.1`。**這一頁沒有打標籤，也沒有建立 Release**；下面的指令由維護者自己執行。

## 現況

- 唯一的標籤是 `v0.2-simulation-base`（2026-09-12），不是完整的語意化版本。沒有 GitHub Release。
- 專案版本值已對齊 `0.5.0-beta.1`（標籤格式 `v0.5.0-beta.1`）：

| 位置 | 目前的值 | 說明 |
| --- | --- | --- |
| `catos_lite/api.py:84`（`LITE_VERSION`） | `0.5.0-beta.1` | 系統設定頁顯示 `版本 v0.5.0-beta.1` |
| `frontend/cat-os-vite/package.json:4`（與 `package-lock.json`） | `0.5.0-beta.1` | 前端套件 SemVer（不含 `v` 前綴） |
| `CHANGELOG.md:5` | `## [v0.5.0-beta.1]` | 第一個公開試用版更新紀錄（尚未打標籤） |
| 文件裡的「v1」「CatOS v2」 | — | 內部里程碑和介面名稱，不是發布版本 |

## 建議：第一個公開版用 `v0.5.0-beta.1`

| 選項 | 理由 | 建議 |
| --- | --- | --- |
| `v0.5.0-beta.1` | 比畫面上已經出現過的 `0.4.0` 新，也清楚表示是試用 | **採用** |
| `v0.3.0-beta.1` | 接在 `v0.2` 後面，但比畫面上的 `0.4.0` 舊，看起來像降版 | 不建議 |
| `v1.0.0` | 沒有實盤、介面與資料格式還會變 | 不建議 |

舊標籤 `v0.2-simulation-base` 保留，不改名、不移動。

## 規則

採[語意化版本 2.0.0](https://semver.org/lang/zh-TW/)，標籤格式 `vMAJOR.MINOR.PATCH`，預發布加 `-beta.N` 或 `-rc.N`。

| 變更 | 1.0 之前怎麼升 |
| --- | --- |
| 不相容的變更：帳本結構、部署設定格式、`strategies/` 契約、CLI 或 HTTP／MCP 參數 | MINOR |
| **風控預設值、預設倍率、下單行為** | MINOR，而且更新紀錄要放在最前面 |
| 讓既有核准失效的策略檔變更 | MINOR，並寫明要重新核准 |
| 新功能，舊用法不受影響 | MINOR |
| 修錯，不改用法 | PATCH |
| 同一版試用期間的修正 | 只加 `-beta.N` |

- `beta`：功能還會動，只給願意回報問題的人。
- `rc`：只修錯，不加功能。
- `v1.0.0`：要另外定條件，不等於開放實盤。實盤要維護者明確授權。

## 發布前檢查

擋住發布：

- [ ] 要進這一版的 PR 都已合併，其他的明確延後。
- [ ] `main` 的夜間完整測試通過。最近四次（12-18～12-22）都失敗；最後一次在 PR #13 合併前跑，有 3 支失敗，合併後的 `main` 在本機單獨重跑這 3 支都通過，要等下一次夜間結果確認。
- [ ] `test_stop_timeout_keeps_file_lock_...` 在台北 00:00–08:05 會失敗，先修好或在這段時間外發布。
- [ ] 介面補上分潤揭露（[`builder-code.md`](builder-code.md) 的待辦）。
- [ ] 找一台沒裝過的 Windows，照 README 從 `git clone` 走到模擬盤第一張單。
- [ ] 掃過 git 歷史，沒有金鑰、帳戶識別碼或個人資料。repo 已經公開，掃到金鑰就先作廢再處理歷史。
- [x] 三個版本值對齊：`LITE_VERSION`、`package.json`（與 `package-lock.json`）及 `CHANGELOG.md` 已對齊 `0.5.0-beta.1`（標籤由維護者發布時建立）。

要做但不擋：

- [ ] `CHANGELOG.md` 把「未發布」改成版本與日期。
- [ ] 重看 README、[`risk-disclosure.md`](risk-disclosure.md) 的數字是否和程式一致。
- [ ] 決定回報問題與安全漏洞的管道（目前沒有 `SECURITY.md`）。
- [ ] 寫好升級步驟：停 Bot、備份 `outputs/` 與 `~/.catos/`、`git pull`、重啟、檢查核准是否還有效。

## 發布步驟（維護者執行）

```bash
git switch main
git pull --ff-only
git tag -a v0.5.0-beta.1 -m "CatOS v0.5.0-beta.1"
git push origin v0.5.0-beta.1
gh release create v0.5.0-beta.1 --prerelease --title "v0.5.0-beta.1（模擬盤試用）" --notes-file <從 CHANGELOG 取出的這一版內容>
```

- 一定要加 `--prerelease`，這樣 GitHub 不會把它標成最新的正式版。
- 不附安裝檔。使用者用 `git clone` 取得程式，策略雜湊才會一致。
- 發布後才發現問題：不移動已公開的標籤，修好後發 `-beta.2`，並在舊 Release 開頭註明不要使用。

## Release 說明要有的內容

1. 這是模擬盤試用版，沒有實盤，不保證獲利，附 [`risk-disclosure.md`](risk-disclosure.md)。
2. 每張委託都帶維護者的 Builder Code，附 [`builder-code.md`](builder-code.md)。
3. 這一版改了什麼，風控與預設值放最前面。
4. 已知問題與升級步驟。
