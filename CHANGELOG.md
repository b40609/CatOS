# 更新紀錄

格式參考 [Keep a Changelog](https://keepachangelog.com/zh-TW/1.1.0/)，版本規則見 [`docs/release-plan.md`](docs/release-plan.md)。

## [未發布]

草案。預定是第一個公開試用版，版本號待維護者定案。只支援模擬，沒有實盤。

### 風控與預設值

- 新安裝的方向倍率預設改為 `1.0x`。已存的設定與執行中的策略不變。
- 四大策略組合的日損線：虧 20% 停止新增，虧 30% 全平並觸發 Kill-Switch。單幣 Bot 是 5% 與 10%。
- 緊急全平與手動全平會先買回永續空單，再依成交量賣現貨。沒平乾淨會回報未完成並重試。

### 新增

- 四大策略組合：三幣資金費收租、BTC 日線動能、九幣 Donchian、十幣橫向動能，可在 Paper 與 OKX 模擬盤各自啟停。
- OKX 模擬盤單幣 Bot：核准、接續、保底停損、Kill-Switch。
- 研究：回測、參數優化、滾動驗證、成本拆解與過擬合檢查。
- 給 AI 代理用的 stdio MCP，以及 `strategies/` 資料夾策略。
- 安裝自檢 `tools/selfhost_doctor.py`。
- 文件：風險說明、Builder Code 揭露、代理使用說明。

### 變更

- AI 代理要先得到使用者同意，才能核准、啟停、調倉、平倉、解鎖、push 或合併。
- 維護者的授權紀錄移出 `AGENTS.md`。

### 移除

- 不再讀取桌面的 `OKX_API.txt`。請把檔案搬到 `~/.catos/okx-demo.json`。

### 已知問題

- 介面還沒有揭露 Builder Code 分潤，目前只寫在文件裡。
- `python -m catos.cli demo --help` 沒有列出 `bot`、`rearm` 與 `protection-check`，但指令可以用。
- 正式支援的作業系統只有 Windows。

## [v0.2-simulation-base] - 2026-09-12

- 本機假交易所與模擬流程。開發過程的標籤，沒有對應的 GitHub Release。
