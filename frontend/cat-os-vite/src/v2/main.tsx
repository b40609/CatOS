import React from "react";
import ReactDOM from "react-dom/client";
import "./v2.css";
import "../styles/scrollbar.css";
import { applyV2ThemeToDom, useV2ThemeStore } from "./store/v2ThemeStore";
import { V2App } from "./V2App";

// 標記目前為 CatOS v2 執行期，封鎖舊版 personalOsStore 覆寫 :root CSS 變數（防止亮橘 #f08a3e 與漲跌色污染）
if (typeof window !== "undefined") {
  (window as unknown as { __CATOS_V2__?: boolean }).__CATOS_V2__ = true;
}

// 進站首幀同步寫入純黑瑞士私行變數，避免閃白或舊色跳動
applyV2ThemeToDom(useV2ThemeStore.getState().config);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <V2App />
  </React.StrictMode>
);
