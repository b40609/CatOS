/** 送單前與設定頁都要看得到的揭露；完整說明在 docs/builder-code.md，兩邊要一致。 */
export const BUILDER_CODE_NOTICE =
  "每張委託都帶 CatOS 維護者的 Builder Code（41cb53c54d6dABDE），OKX 會把部分交易手續費分給維護者，程式沒有關閉的開關。目前只有模擬盤，沒有真實手續費。";

export const RISK_DISCLOSURE_URL = "https://github.com/b40609/CatOS/blob/main/docs/risk-disclosure.md";

/** 啟動策略對話框與送單前顯示的兩行平實風險說明，完整內容見 docs/risk-disclosure.md。 */
export const RISK_DISCLOSURE_LINES = [
  "歷史回測與模擬盤結果不代表未來表現，合約槓桿可能放大虧損。",
  "本機執行期間若斷線、關機或行情跳空，實際虧損可能超過設定的日損線。",
] as const;
