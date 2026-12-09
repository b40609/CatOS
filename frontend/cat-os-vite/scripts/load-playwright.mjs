import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);

export function loadPlaywright() {
  const candidates = [
    process.env.PW_PATH,
    "playwright",
    path.join(process.env.APPDATA || "", "npm", "node_modules", "playwright"),
    "C:\\Users\\user\\AppData\\Roaming\\npm\\node_modules\\playwright",
  ].filter(Boolean);

  for (const modPath of candidates) {
    try {
      return require(modPath);
    } catch {
      // try next location
    }
  }
  throw new Error(
    "找不到 playwright 模組，請設定 PW_PATH 或確認全域 npm 已安裝 playwright。",
  );
}
