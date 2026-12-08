import {
  Activity,
  TrendingUp,
  GitBranch,
  Bot,
  PieChart,
  ScrollText,
  ShieldCheck,
} from "lucide-react";
import type { CardId } from "@/state/layoutStore";

export interface CardSpec {
  dataFeed: string;
  latency: string;
  engine: string;
  tier: "核心防線" | "委託執行" | "策略情報" | "日誌審計";
  codeId: string;
}

export interface CardMeta {
  id: CardId;
  nameZh: string;
  nameEn: string;
  category: "資產風控" | "交易執行" | "策略行情" | "日誌審計";
  desc: string;
  icon: typeof TrendingUp;
  badge?: string;
  minHeight?: number;
  spec: CardSpec;
}

export const ALL_CARDS: CardMeta[] = [
  {
    id: "equity",
    nameZh: "帳戶權益",
    nameEn: "Account Equity",
    category: "資產風控",
    desc: "帳戶權益、風控起算基準、本期 PnL 與權益走勢",
    icon: TrendingUp,
    badge: "R1 基準",
    spec: {
      dataFeed: "Supervisor API / DB",
      latency: "1s 心跳",
      engine: "Decimal E_risk",
      tier: "核心防線",
      codeId: "EQUITY_MONITOR_V1",
    },
  },
  {
    id: "allocation",
    nameZh: "曝險與配置",
    nameEn: "Exposure & Allocation",
    category: "資產風控",
    desc: "按策略／幣種／多空／損益／保證金 5 視角監控曝險上限，點擊圓環切換 % / x / $",
    icon: PieChart,
    badge: "1.0x／單幣 0.5x",
    spec: {
      dataFeed: "Supervisor Risk Projection",
      latency: "實時對帳",
      engine: "事前槓桿審計",
      tier: "核心防線",
      codeId: "EXPOSURE_DONUT_V2",
    },
  },
  {
    id: "bots",
    nameZh: "Bot策略持倉",
    nameEn: "Bot Strategies & Positions",
    category: "交易執行",
    desc: "Bot 策略、多空持倉、均價／標記價、P6 停損與掛單合一寬表，點擊列展開詳情",
    icon: Bot,
    badge: "策略＋持倉合一",
    spec: {
      dataFeed: "Supervisor IPC / Positions",
      latency: "500ms 輪詢",
      engine: "無憑證策略隔離",
      tier: "委託執行",
      codeId: "BOTS_POSITIONS_V2",
    },
  },
  {
    id: "pipeline",
    nameZh: "策略研發進度",
    nameEn: "Strategy Pipeline",
    category: "策略行情",
    desc: "5 階段生命週期軌道（提案 → 研究驗證 → 待核准 → 模擬盤 → 實盤），窄卡自動轉進度條",
    icon: GitBranch,
    badge: "5 階段軌道",
    spec: {
      dataFeed: "Catalog / Replay / Demo Bot",
      latency: "30s 輪詢",
      engine: "唯讀生命週期投影",
      tier: "策略情報",
      codeId: "STRATEGY_PIPELINE_V1",
    },
  },
  {
    id: "activity_deck",
    nameZh: "系統事件日誌",
    nameEn: "System Event Log",
    category: "日誌審計",
    desc: "依嚴重度排序的待處理佇列（鎖存／警戒／待核准）與完整系統事件成交流水",
    icon: ScrollText,
    badge: "待處理＋流水",
    spec: {
      dataFeed: "Local SQLite (WAL) / Signals",
      latency: "逐筆寫入",
      engine: "不可竄改日誌鏈",
      tier: "日誌審計",
      codeId: "ACTION_AUDIT_DECK_V3",
    },
  },
  {
    id: "market_watch",
    nameZh: "合約行情費率",
    nameEn: "Perp Market & Funding",
    category: "策略行情",
    desc: "OKX 公開永續合約即時漲跌與資金費率一覽",
    icon: Activity,
    badge: "即時費率",
    spec: {
      dataFeed: "OKX Public Tickers / Funding",
      latency: "15s 輪詢",
      engine: "唯讀公開行情",
      tier: "策略情報",
      codeId: "MARKET_FUNDING_V2",
    },
  },
  {
    id: "strategy_intents",
    nameZh: "帳戶風控系統",
    nameEn: "Account Risk System",
    category: "資產風控",
    desc: "日損門檻、槓桿使用率、實盤硬鎖與緊急停止總開關狀態",
    icon: ShieldCheck,
    badge: "Kill-Switch",
    spec: {
      dataFeed: "Supervisor Risk / Kill-Switch",
      latency: "1s 心跳",
      engine: "Decimal 風控閘門",
      tier: "核心防線",
      codeId: "ACCOUNT_RISK_V2",
    },
  },
];

/**
 * 各卡片最小安全閱讀高度 (px)：確保標準佈局完整貼合單一視窗，僅在極限多層堆疊時撐開捲動
 */
export const CARD_DEFAULT_MIN_HEIGHTS: Partial<Record<CardId, number>> = {
  equity: 170,
  allocation: 170,
  bots: 165,
  pipeline: 165,
  activity_deck: 220,
  market_watch: 170,
  strategy_intents: 170,
  positions: 165,
  fills: 160,
  incidents: 160,
  bot_inspector: 200,
};
