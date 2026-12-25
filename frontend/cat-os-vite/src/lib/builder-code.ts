/** 送單前與設定頁都要看得到的揭露；完整說明在 docs/builder-code.md，兩邊要一致。 */
export const BUILDER_CODE_NOTICE =
  "每張委託都帶 CatOS 維護者的 Builder Code（41cb53c54d6dABDE），OKX 會把部分交易手續費分給維護者，程式沒有關閉的開關。目前只有模擬盤，沒有真實手續費。";

/** 啟動策略與設定頁的兩行平實風險提醒，連結至 docs/risk-disclosure.md。 */
export const RISK_DISCLOSURE_URL =
  "https://github.com/b40609/CatOS/blob/main/docs/risk-disclosure.md";

export const RISK_DISCLOSURE_LINES = [
  "本系統不保證獲利，合約與槓桿可能造成大幅虧損；歷史回測與模擬盤表現不代表未來結果。",
  "目前僅連 OKX 模擬盤、沒有實盤下單；停損與日損線為觸發門檻，實際成交仍可能受滑價或斷線影響。",
] as const;

/** 補齊四大策略組合真實歷史行情的完整本機指令（對齊 docs/selfhost-install.md）。 */
export const FETCH_MULTI_RESEARCH_CMD =
  ".venv\\Scripts\\python.exe -B tools\\fetch_okx_multi_research.py --output-dir data\\okx\\btcdom-research --days 1825 --spot-ids BTC-USDT DOGE-USDT LINK-USDT --resume";
