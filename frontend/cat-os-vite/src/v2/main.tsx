import React from "react";
import ReactDOM from "react-dom/client";
import "./v2.css";
import "../styles/scrollbar.css";
import { installShowcaseWriteGuard } from "../lib/showcase-write-guard";
import { applyV2ThemeToDom, useV2ThemeStore } from "./store/v2ThemeStore";
import { V2App } from "./V2App";

// 標記目前為 CatOS v2 執行期
if (typeof window !== "undefined") {
  (window as unknown as { __CATOS_V2__?: boolean }).__CATOS_V2__ = true;
}

// 預覽資料模式下於瀏覽器端統一攔截非 GET/HEAD 的 /api 寫入請求（回 423），防止誤操作真後端
installShowcaseWriteGuard();

// 進站首幀同步寫入純黑瑞士私行變數，避免閃白或舊色跳動
applyV2ThemeToDom(useV2ThemeStore.getState().config);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <V2App />
  </React.StrictMode>
);
