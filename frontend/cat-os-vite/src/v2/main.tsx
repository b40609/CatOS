import React from "react";
import ReactDOM from "react-dom/client";
import "./v2.css";
import "../styles/scrollbar.css";
import { applyV2ThemeToDom, useV2ThemeStore } from "./store/v2ThemeStore";
import { V2App } from "./V2App";

// 進站首幀同步寫入純黑瑞士私行變數，避免閃白或舊色跳動
applyV2ThemeToDom(useV2ThemeStore.getState().config);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <V2App />
  </React.StrictMode>
);
