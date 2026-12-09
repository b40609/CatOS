import { cleanRoutePath } from "@/lib/route-prefetch";

export type RouteEnvScope = "account" | "strategies" | "risk" | "research" | "market" | "system";

const ACCOUNT_PATHS = new Set(["/", "/performance", "/review", "/account"]);
const STRATEGY_PATHS = new Set(["/strategies", "/demo-bot", "/bots"]);
const RISK_PATHS = new Set(["/risk", "/live", "/logs"]);
const RESEARCH_PATHS = new Set([
  "/backtest",
  "/optimization",
  "/validation",
  "/research-lab",
  "/ai-lab",
  "/bot-studio",
]);
const MARKET_PATHS = new Set([
  "/pro-chart",
  "/radar",
  "/markets",
  "/intel-hub",
  "/intel-v2",
  "/macro",
  "/derivatives",
  "/us-stocks",
  "/flows",
  "/news",
]);

/**
 * 決定每個路由對應的頂欄環境作用域：
 * - account / strategies / risk：依帳戶環境（虛擬 / OKX 模擬 / OKX 實盤）即時聯動顯示與分頁
 * - research / market / system：共用離線研究或公開唯讀行情，不顯示誤導性環境切換器
 */
export function getRouteEnvScope(rawPath: string): RouteEnvScope {
  const path = cleanRoutePath(rawPath);
  if (ACCOUNT_PATHS.has(path)) return "account";
  if (STRATEGY_PATHS.has(path) || path.startsWith("/strategy/")) return "strategies";
  if (RISK_PATHS.has(path)) return "risk";
  if (RESEARCH_PATHS.has(path)) return "research";
  if (MARKET_PATHS.has(path) || path.startsWith("/intel-v2/")) return "market";
  return "system";
}

export function supportsEnvSwitcher(scope: RouteEnvScope): boolean {
  return scope === "account" || scope === "strategies" || scope === "risk";
}

export function getSharedScopeBadge(
  scope: Exclude<RouteEnvScope, "account" | "strategies" | "risk">,
  isZh: boolean,
): { label: string; tip: string } {
  if (scope === "research") {
    return {
      label: isZh ? "離線研究引擎" : "Offline Research",
      tip: isZh
        ? "回測、優化與滾動驗證共用本機歷史資料，不受帳戶環境切換影響 · 點擊回帳戶總覽"
        : "Research uses local archived data independent of trading environment",
    };
  }
  if (scope === "market") {
    return {
      label: isZh ? "公開唯讀行情" : "Public Market Data",
      tip: isZh
        ? "圖表、雷達與市場情報皆讀公開唯讀端點（零金鑰、不下單），不受帳戶環境切換影響 · 點擊回帳戶總覽"
        : "Public read-only market endpoints, independent of trading environment",
    };
  }
  return {
    label: isZh ? "系統共用設定" : "Workspace Settings",
    tip: isZh
      ? "跨環境共用之本機服務與外觀設定 · 點擊回帳戶總覽"
      : "Shared local workspace settings across environments",
  };
}
