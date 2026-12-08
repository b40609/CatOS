import type { CardId, LayoutPresetId } from "@/state/layoutStore";
import type { LayoutNode, LeafNode, SplitNode, SplitDirection, DropPosition } from "./types";
import { CARD_DEFAULT_MIN_HEIGHTS } from "@/components/catos/card-registry";

/**
 * 深度拷貝 LayoutNode 樹
 */
export function cloneTree(node: LayoutNode): LayoutNode {
  if (node.type === "leaf") {
    return {
      ...node,
      tabs: node.tabs ? [...node.tabs] : undefined,
    };
  }
  return {
    ...node,
    first: cloneTree(node.first),
    second: cloneTree(node.second),
  };
}

/**
 * 系統預設排版：標準總覽 4 卡（V2 黃金比例：上 46% 62:38 權益｜曝險配置；下 54% 58:42 Bot策略持倉｜事件日誌）
 */
export function createDefaultTree(): LayoutNode {
  return {
    type: "split",
    id: "v2-split-root",
    direction: "col",
    ratio: 0.46,
    first: {
      type: "split",
      id: "v2-split-top",
      direction: "row",
      ratio: 0.62,
      first: { type: "leaf", id: "v2-leaf-equity", cardId: "equity" },
      second: { type: "leaf", id: "v2-leaf-allocation", cardId: "allocation" },
    },
    second: {
      type: "split",
      id: "v2-split-bottom",
      direction: "row",
      ratio: 0.58,
      first: { type: "leaf", id: "v2-leaf-bots", cardId: "bots" },
      second: { type: "leaf", id: "v2-leaf-audit", cardId: "activity_deck" },
    },
  };
}

/**
 * 推薦佈局 2：對稱四象限 4 卡 (左右 50:50 平衡雙欄，保留 4 張核心卡片)
 * 左欄 (50%)：[帳戶權益 (equity)] / [Bot策略持倉 (bots)]
 * 右欄 (50%)：[曝險與配置 (allocation)] / [系統事件日誌 (activity_deck)]
 */
export function createQuadTree(): LayoutNode {
  return {
    type: "split",
    id: "v2-split-quad-root",
    direction: "row",
    ratio: 0.5,
    first: {
      type: "split",
      id: "v2-split-quad-left",
      direction: "col",
      ratio: 0.5,
      first: { type: "leaf", id: "v2-leaf-equity", cardId: "equity" },
      second: { type: "leaf", id: "v2-leaf-bots", cardId: "bots" },
    },
    second: {
      type: "split",
      id: "v2-split-quad-right",
      direction: "col",
      ratio: 0.5,
      first: { type: "leaf", id: "v2-leaf-allocation", cardId: "allocation" },
      second: { type: "leaf", id: "v2-leaf-audit", cardId: "activity_deck" },
    },
  };
}

/**
 * 推薦佈局 3：3卡執行防線專注 (左側 60% Bot策略持倉主視野)
 * 左欄 (60%)：[Bot策略持倉 (bots)] 滿版廣角
 * 右欄 (40%)：[帳戶權益 (equity)] / [系統事件日誌 (activity_deck)]
 */
export function createSentinelTree(): LayoutNode {
  return {
    type: "split",
    id: "split-sentinel-root",
    direction: "row",
    ratio: 0.6,
    first: { type: "leaf", id: "v2-leaf-bots", cardId: "bots" },
    second: {
      type: "split",
      id: "split-sentinel-right",
      direction: "col",
      ratio: 0.48,
      first: { type: "leaf", id: "v2-leaf-equity", cardId: "equity" },
      second: { type: "leaf", id: "v2-leaf-audit", cardId: "activity_deck" },
    },
  };
}

/**
 * 推薦佈局 4：5 卡旗艦視圖（上 44% 權益＋配置；下 56% 左 持倉＋研發進度 / 右 事件日誌）
 */
export function createFlagshipTree(): LayoutNode {
  return {
    type: "split",
    id: "split-root",
    direction: "col",
    ratio: 0.44,
    first: {
      type: "split",
      id: "split-top-tier",
      direction: "row",
      ratio: 0.6,
      first: { type: "leaf", id: "v2-leaf-equity", cardId: "equity" },
      second: { type: "leaf", id: "v2-leaf-allocation", cardId: "allocation" },
    },
    second: {
      type: "split",
      id: "split-bottom-tier",
      direction: "row",
      ratio: 0.58,
      first: {
        type: "split",
        id: "split-bottom-left",
        direction: "col",
        ratio: 0.52,
        first: { type: "leaf", id: "v2-leaf-bots", cardId: "bots" },
        second: { type: "leaf", id: "v2-leaf-pipeline", cardId: "pipeline" },
      },
      second: { type: "leaf", id: "v2-leaf-audit", cardId: "activity_deck" },
    },
  };
}

/**
 * 全景監控 7 卡（3A 分頁疊合）：核心 4 格＋同格頁籤堆疊其餘 3 張卡，單屏零捲動
 */
export function createFull7TabbedTree(): LayoutNode {
  return {
    type: "split",
    id: "v2-split-root",
    direction: "col",
    ratio: 0.46,
    first: {
      type: "split",
      id: "v2-split-top",
      direction: "row",
      ratio: 0.62,
      first: { type: "leaf", id: "v2-leaf-equity", cardId: "equity" },
      second: {
        type: "leaf",
        id: "v2-leaf-allocation",
        cardId: "allocation",
        tabs: ["allocation", "strategy_intents"],
        activeTab: "allocation",
      },
    },
    second: {
      type: "split",
      id: "v2-split-bottom",
      direction: "row",
      ratio: 0.58,
      first: {
        type: "leaf",
        id: "v2-leaf-bots",
        cardId: "bots",
        tabs: ["bots", "pipeline"],
        activeTab: "bots",
      },
      second: {
        type: "leaf",
        id: "v2-leaf-audit",
        cardId: "activity_deck",
        tabs: ["activity_deck", "market_watch"],
        activeTab: "activity_deck",
      },
    },
  };
}

/**
 * 全景監控 7 卡（3C 展開捲動）：首屏核心 4 卡＋下方 3 卡平鋪展開垂直捲動
 */
export function createFull7ScrollTree(): LayoutNode {
  return {
    type: "split",
    id: "v2-scroll-outer",
    direction: "col",
    ratio: 0.72,
    first: {
      type: "split",
      id: "v2-split-root",
      direction: "col",
      ratio: 0.48,
      first: {
        type: "split",
        id: "v2-split-top",
        direction: "row",
        ratio: 0.62,
        first: { type: "leaf", id: "v2-leaf-equity", cardId: "equity" },
        second: { type: "leaf", id: "v2-leaf-allocation", cardId: "allocation" },
      },
      second: {
        type: "split",
        id: "v2-split-bottom",
        direction: "row",
        ratio: 0.58,
        first: { type: "leaf", id: "v2-leaf-bots", cardId: "bots" },
        second: { type: "leaf", id: "v2-leaf-audit", cardId: "activity_deck" },
      },
    },
    second: {
      type: "split",
      id: "v2-scroll-extra-row",
      direction: "row",
      ratio: 0.36,
      first: { type: "leaf", id: "v2-leaf-pipeline", cardId: "pipeline" },
      second: {
        type: "split",
        id: "v2-scroll-extra-right",
        direction: "row",
        ratio: 0.52,
        first: { type: "leaf", id: "v2-leaf-market-watch", cardId: "market_watch" },
        second: { type: "leaf", id: "v2-leaf-risk-guard", cardId: "strategy_intents" },
      },
    },
  };
}

/**
 * 推薦佈局 5：單卡滿版專注 (100% 滿版展示單一卡片)
 */

/**
 * 方案 C：主從聯動固定分區 (Bloomberg Terminal 互鎖視圖)
 * 左側：[帳戶權益 (equity)] + [策略機器人 (bots)]
 * 右側：[機器人深層檢測 (bot_inspector)] + [全域戰情日誌 (activity_deck)]
 */
export function createMasterDetailTree(): LayoutNode {
  return {
    type: "split",
    id: "split-master-detail-root",
    direction: "row",
    ratio: 0.52,
    first: {
      type: "split",
      id: "split-md-left",
      direction: "col",
      ratio: 0.42,
      first: { type: "leaf", id: "leaf-equity", cardId: "equity" },
      second: { type: "leaf", id: "leaf-bots", cardId: "bots" },
    },
    second: {
      type: "split",
      id: "split-md-right",
      direction: "col",
      ratio: 0.58,
      first: { type: "leaf", id: "leaf-bot-inspector", cardId: "bot_inspector" },
      second: { type: "leaf", id: "leaf-activity-deck", cardId: "activity_deck" },
    },
  };
}

/**
 * 對照排版 1：策略機器人 vs 槓桿曝險 (50:50 左右並排比對)
 */
export function createCompareIntentTree(): LayoutNode {
  return {
    type: "split",
    id: "split-compare-intent",
    direction: "row",
    ratio: 0.5,
    first: { type: "leaf", id: "leaf-bots", cardId: "bots" },
    second: { type: "leaf", id: "leaf-allocation", cardId: "allocation" },
  };
}

/**
 * 對照排版 2：策略實例與持倉 vs 待處理與事件審計
 */
export function createCompareActivityTree(): LayoutNode {
  return {
    type: "split",
    id: "split-compare-activity",
    direction: "row",
    ratio: 0.5,
    first: { type: "leaf", id: "leaf-bots", cardId: "bots" },
    second: { type: "leaf", id: "leaf-activity-deck", cardId: "activity_deck" },
  };
}

/**
 * 全景監控：依多卡模式展開全 7 張卡片（3A 分頁疊合 / 3C 平鋪展開捲動）
 */
export function createFull9Tree(mode: "3A" | "3C" = "3A"): LayoutNode {
  return mode === "3C" ? createFull7ScrollTree() : createFull7TabbedTree();
}

export function createFocusTree(cardId: CardId = "bots"): LayoutNode {
  return {
    type: "leaf",
    id: `v2-leaf-${cardId === "activity_deck" ? "audit" : cardId}`,
    cardId,
  };
}


/**
 * 尋找指定 ID 的節點
 */
export function findNode(node: LayoutNode | null | undefined, id: string): LayoutNode | null {
  if (!node) return null;
  if (node.id === id) return node;
  if (node.type === "split") {
    const foundFirst = findNode(node.first, id);
    if (foundFirst) return foundFirst;
    return findNode(node.second, id);
  }
  return null;
}

/**
 * 尋找目標節點的父節點 (必為 SplitNode)
 */
export function findParent(
  root: LayoutNode,
  targetId: string
): { parent: SplitNode; childKey: "first" | "second" } | null {
  if (root.type === "leaf") return null;

  if (root.first.id === targetId) {
    return { parent: root, childKey: "first" };
  }
  if (root.second.id === targetId) {
    return { parent: root, childKey: "second" };
  }

  const inFirst = findParent(root.first, targetId);
  if (inFirst) return inFirst;

  return findParent(root.second, targetId);
}

/**
 * 取得樹中所有的葉子卡片節點
 */
export function getAllLeaves(node: LayoutNode | null | undefined): LeafNode[] {
  if (!node) return [];
  if (node.type === "leaf") return [node];
  return [...getAllLeaves(node.first), ...getAllLeaves(node.second)];
}

/**
 * 統計目前樹中的卡片總數
 */
export function countLeaves(node: LayoutNode | null | undefined): number {
  if (!node) return 0;
  if (node.type === "leaf") return 1;
  return countLeaves(node.first) + countLeaves(node.second);
}

/**
 * 更新指定 Split 節點的分割比例
 */
export function updateRatio(root: LayoutNode, splitId: string, ratio: number): LayoutNode {
  const boundedRatio = Math.min(0.85, Math.max(0.15, Number(ratio.toFixed(4))));
  const next = cloneTree(root);

  function apply(node: LayoutNode): boolean {
    if (node.type === "split") {
      if (node.id === splitId) {
        node.ratio = boundedRatio;
        return true;
      }
      return apply(node.first) || apply(node.second);
    }
    return false;
  }

  apply(next);
  return next;
}

/**
 * 將指定葉子節點分裂為兩個子節點 (插入分裂)
 * @param targetLeafId 目標葉子節點 ID
 * @param direction 分割方向 ("row" 為左右分欄, "col" 為上下分列)
 * @param side "before" (左/上) 或 "after" (右/下)
 * @param newCardId 新增的卡片 ID
 */
export function splitLeaf(
  root: LayoutNode,
  targetLeafId: string,
  direction: SplitDirection,
  side: "before" | "after",
  newCardId: CardId,
  preservedLeafId?: string
): LayoutNode {
  const next = cloneTree(root);
  const targetNode = findNode(next, targetLeafId);
  if (!targetNode || targetNode.type !== "leaf") return next;

  const randSuffix = Math.random().toString(36).substring(2, 7);
  const newSplitId = `split_${Date.now()}_${randSuffix}`;
  const newLeafId = preservedLeafId || `leaf_${Date.now()}_${randSuffix}`;

  const newLeaf: LeafNode = {
    type: "leaf",
    id: newLeafId,
    cardId: newCardId,
  };

  const oldLeafCopy: LeafNode = {
    type: "leaf",
    id: targetNode.id,
    cardId: targetNode.cardId,
    ...(targetNode.tabs ? { tabs: [...targetNode.tabs], activeTab: targetNode.activeTab } : {}),
  };

  const newSplit: SplitNode = {
    type: "split",
    id: newSplitId,
    direction,
    ratio: 0.5,
    first: side === "before" ? newLeaf : oldLeafCopy,
    second: side === "before" ? oldLeafCopy : newLeaf,
  };

  // 如果目標本身就是根節點
  if (next.id === targetLeafId) {
    return newSplit;
  }

  // 否則找到其父節點並替換
  const parentInfo = findParent(next, targetLeafId);
  if (parentInfo) {
    parentInfo.parent[parentInfo.childKey] = newSplit;
  }

  return next;
}

/**
 * 移除指定葉子節點並自動合併兄弟分支 (Auto-Collapse / Merge)
 * 兄弟節點將直接取代父 SplitNode，填滿剩餘空間
 */
export function removeLeaf(root: LayoutNode, leafId: string): LayoutNode | null {
  if (root.type === "leaf") {
    if (root.id === leafId) return null;
    return root;
  }

  const next = cloneTree(root);
  const parentInfo = findParent(next, leafId);
  if (!parentInfo) return next;

  const { parent, childKey } = parentInfo;
  const sibling = childKey === "first" ? parent.second : parent.first;

  // 若父節點就是根節點，則由兄弟節點成為新根節點
  if (parent.id === next.id) {
    return sibling;
  }

  // 否則找到父節點的父節點 (祖父節點)，將祖父節點指向兄弟節點
  const grandParentInfo = findParent(next, parent.id);
  if (grandParentInfo) {
    grandParentInfo.parent[grandParentInfo.childKey] = sibling;
  }

  return next;
}

/**
 * 就地替換指定葉子節點的卡片內容
 */
export function replaceLeafCard(root: LayoutNode, leafId: string, newCardId: CardId): LayoutNode {
  const next = cloneTree(root);
  const node = findNode(next, leafId);
  if (node && node.type === "leaf") {
    node.cardId = newCardId;
    node.id = `leaf-${newCardId}`;
  }
  return next;
}

/**
 * 交換兩張葉子節點的卡片內容與身份 (Center Swap ⇄)
 */
export function swapLeaves(root: LayoutNode, leafIdA: string, leafIdB: string): LayoutNode {
  if (leafIdA === leafIdB) return root;
  const next = cloneTree(root);
  const nodeA = findNode(next, leafIdA);
  const nodeB = findNode(next, leafIdB);

  if (nodeA && nodeB && nodeA.type === "leaf" && nodeB.type === "leaf") {
    const tempCardId = nodeA.cardId;
    const tempId = nodeA.id;
    nodeA.cardId = nodeB.cardId;
    nodeA.id = nodeB.id;
    nodeB.cardId = tempCardId;
    nodeB.id = tempId;
  }

  return next;
}

/**
 * 將卡片作為 Tab 分頁加入目標葉子節點 (Tab Stack / Dock)
 * - 支援可選 insertIndex，將新分頁精準插入指定順位；若該分頁已存在則原地重排至該順位。
 */
export function addTabToLeaf(
  root: LayoutNode,
  targetLeafId: string,
  cardId: CardId,
  insertIndex?: number
): LayoutNode {
  const next = cloneTree(root);
  const target = findNode(next, targetLeafId);
  if (target && target.type === "leaf") {
    const existingTabs = target.tabs && target.tabs.length > 0 ? [...target.tabs] : [target.cardId];
    const withoutCard = existingTabs.filter((id) => id !== cardId);
    if (typeof insertIndex === "number" && Number.isFinite(insertIndex)) {
      const clamped = Math.max(0, Math.min(withoutCard.length, Math.round(insertIndex)));
      withoutCard.splice(clamped, 0, cardId);
      target.tabs = withoutCard.length > 1 ? withoutCard : undefined;
    } else if (!existingTabs.includes(cardId)) {
      target.tabs = [...existingTabs, cardId];
    }
    target.activeTab = cardId;
    target.cardId = cardId;
  }
  return next;
}

/**
 * 重排同一葉子節點內的 Tab 分頁順序（支援上層頁籤列左右拖曳互換）
 */
export function reorderLeafTabs(
  root: LayoutNode,
  leafId: string,
  movedCardId: CardId,
  targetIndex: number
): LayoutNode {
  const next = cloneTree(root);
  const target = findNode(next, leafId);
  if (!target || target.type !== "leaf" || !target.tabs || target.tabs.length < 2) {
    return root;
  }
  const fromIdx = target.tabs.indexOf(movedCardId);
  if (fromIdx === -1) return root;
  const clamped = Math.max(0, Math.min(target.tabs.length - 1, Math.round(targetIndex)));
  if (fromIdx === clamped) return root;

  const updated = [...target.tabs];
  updated.splice(fromIdx, 1);
  updated.splice(clamped, 0, movedCardId);
  target.tabs = updated;
  target.activeTab = movedCardId;
  target.cardId = movedCardId;
  return next;
}

/**
 * 切換特定葉子節點中目前啟用的分頁 (Switch Active Tab)
 */
export function switchLeafTab(
  root: LayoutNode,
  targetLeafId: string,
  cardId: CardId
): LayoutNode {
  const next = cloneTree(root);
  const target = findNode(next, targetLeafId);
  if (target && target.type === "leaf") {
    target.activeTab = cardId;
    target.cardId = cardId;
  }
  return next;
}

/**
 * 從特定葉子節點中移除單一 Tab 分頁
 * 若移除後僅剩 0 個 Tab，則移除該葉子節點；若剩餘 1 個，則收斂為單卡。
 */
export function removeTabFromLeaf(
  root: LayoutNode,
  targetLeafId: string,
  cardIdToRemove: CardId
): LayoutNode | null {
  const next = cloneTree(root);
  const target = findNode(next, targetLeafId);
  if (!target || target.type !== "leaf") return root;

  const currentTabs = target.tabs && target.tabs.length > 0 ? target.tabs : [target.cardId];
  const nextTabs = currentTabs.filter((t) => t !== cardIdToRemove);

  if (nextTabs.length === 0) {
    // 該容器已空，自動剪除此葉子節點
    return removeLeaf(next, targetLeafId);
  }

  // 決定下一個 activeTab
  const nextActive = target.activeTab === cardIdToRemove
    ? nextTabs[0]
    : (target.activeTab || nextTabs[0]);

  target.tabs = nextTabs.length > 1 ? nextTabs : undefined;
  target.activeTab = nextActive;
  target.cardId = nextActive;

  return next;
}

/**
 * 取得樹中所有已掛載的卡片 ID（含同格 Tab Stack 非活躍分頁，去重保序）
 */
export function getAllCardIds(node: LayoutNode | null | undefined): CardId[] {
  const leaves = getAllLeaves(node);
  const seen = new Set<CardId>();
  const out: CardId[] = [];
  for (const leaf of leaves) {
    const ids = leaf.tabs && leaf.tabs.length > 0 ? leaf.tabs : [leaf.cardId];
    for (const id of ids) {
      if (!seen.has(id)) {
        seen.add(id);
        out.push(id);
      }
    }
  }
  return out;
}

/**
 * 將同格 Tab Stack 中的指定分頁拆出成獨立相鄰窗格
 */
export function popOutTabFromLeaf(
  root: LayoutNode,
  leafId: string,
  cardId: CardId,
  direction: SplitDirection = "row",
  side: "before" | "after" = "after"
): LayoutNode {
  const target = findNode(root, leafId);
  if (!target || target.type !== "leaf") return root;
  const tabs = target.tabs && target.tabs.length > 0 ? target.tabs : [target.cardId];
  if (tabs.length <= 1 || !tabs.includes(cardId)) return root;

  const afterRemove = removeTabFromLeaf(root, leafId, cardId);
  if (!afterRemove) return root;
  return splitLeaf(afterRemove, leafId, direction, side, cardId);
}

/**
 * 拖曳卡片操作 (四向扇區分裂插入 ＋ 中央落點對調換位 / 同格頁籤堆疊)：
 * - centerAction === "swap"（預設，相容舊版）：落點 center 觸發對調換位 (Swap ⇄)
 * - centerAction === "tab"（3A 頁籤堆疊模式）：落點 center 將來源卡疊入目標窗格為新頁籤 (Tab Stack)
 * - 若落點為四周邊界，來源移出（多頁籤時僅拆出該頁籤）並在目標邊界分裂展開 (Dock / Split ⊞)
 */
export function moveAndSplit(
  root: LayoutNode,
  sourceLeafId: string,
  targetLeafId: string,
  dropPosition: DropPosition,
  newLeafId?: string,
  draggedCardId?: CardId,
  centerAction: "swap" | "tab" = "swap",
  tabInsertIndex?: number
): LayoutNode {
  const isGalleryNew = sourceLeafId.startsWith("gallery-new-");
  const sourceNode = isGalleryNew ? null : (findNode(root, sourceLeafId) as LeafNode | null);
  const sourceCardId: CardId | undefined = isGalleryNew
    ? (draggedCardId || (sourceLeafId.replace("gallery-new-", "") as CardId))
    : (draggedCardId || sourceNode?.activeTab || sourceNode?.cardId);

  if (!sourceCardId) return root;

  const sourceHasMultiTabs = Boolean(sourceNode?.tabs && sourceNode.tabs.length > 1);

  // 同格操作：若來源有多頁籤且拖至自身上下左右邊緣，直接自拆成獨立相鄰窗格（零功能退化）
  if (sourceLeafId === targetLeafId) {
    if (!sourceHasMultiTabs || dropPosition === "center") return root;
    const dir: SplitDirection = dropPosition === "left" || dropPosition === "right" ? "row" : "col";
    const side: "before" | "after" = dropPosition === "left" || dropPosition === "top" ? "before" : "after";
    return popOutTabFromLeaf(root, sourceLeafId, sourceCardId, dir, side);
  }

  // 1. 落點為中央區域 (center) 或跨格上層頁籤列指定索引插入
  if (dropPosition === "center") {
    if (centerAction === "tab") {
      if (isGalleryNew) {
        return addTabToLeaf(root, targetLeafId, sourceCardId, tabInsertIndex);
      }
      const treeAfterPrune = sourceHasMultiTabs
        ? removeTabFromLeaf(root, sourceLeafId, sourceCardId)
        : removeLeaf(root, sourceLeafId);
      if (!treeAfterPrune) return root;
      return addTabToLeaf(treeAfterPrune, targetLeafId, sourceCardId, tabInsertIndex);
    }
    if (isGalleryNew) {
      return replaceLeafCard(root, targetLeafId, sourceCardId);
    }
    return swapLeaves(root, sourceLeafId, targetLeafId);
  }

  // 2. 四邊邊界分裂：先從原樹中剪除來源節點（若來源有多個 Tab，僅抽出拖曳中的單一 Tab）
  let treeAfterPrune: LayoutNode | null = root;
  if (!isGalleryNew) {
    treeAfterPrune = sourceHasMultiTabs
      ? removeTabFromLeaf(root, sourceLeafId, sourceCardId)
      : removeLeaf(root, sourceLeafId);
    if (!treeAfterPrune) return root;
  }

  // 3. 決定新分裂的方向與前後位置
  let direction: SplitDirection = "row";
  let side: "before" | "after" = "after";

  switch (dropPosition) {
    case "left":
      direction = "row";
      side = "before";
      break;
    case "right":
      direction = "row";
      side = "after";
      break;
    case "top":
      direction = "col";
      side = "before";
      break;
    case "bottom":
      direction = "col";
      side = "after";
      break;
  }

  // 4. 在剪枝後的樹中對目標節點進行分裂插入
  return splitLeaf(
    treeAfterPrune,
    targetLeafId,
    direction,
    side,
    sourceCardId,
    newLeafId || (isGalleryNew || sourceHasMultiTabs ? `leaf-${sourceCardId}-${Date.now()}` : sourceLeafId)
  );
}

/**
 * 遞迴計算 Layout Tree 在垂直方向上所需的最小安全閱讀高度 (px)
 * 當樹狀分割層級過多導致所需高度大於視窗高度時，以此數值作為畫布高度，觸發外層平滑縱向滾動
 */
export function calculateTreeMinHeight(
  node: LayoutNode | null | undefined,
  minHeights: Partial<Record<CardId, number>> = CARD_DEFAULT_MIN_HEIGHTS
): number {
  if (!node) return 0;
  if (node.type === "leaf") {
    return minHeights[node.cardId] || 150;
  }
  const hFirst = calculateTreeMinHeight(node.first, minHeights);
  const hSecond = calculateTreeMinHeight(node.second, minHeights);
  if (node.direction === "row") {
    return Math.max(hFirst, hSecond);
  }
  // 僅累計子樹實體最小底線，不以 ratio 反推放大畫布，確保使用者拖拉分割線 1:1 貼合視窗縮放
  return hFirst + hSecond + 5;
}


/**
 * 提交落位：將即時流體預演中的 preview-slot-* 節點正式轉化為永久葉子節點
 */
export function finalizeTree(node: LayoutNode): LayoutNode;
export function finalizeTree(node: LayoutNode | null | undefined): LayoutNode | null;
export function finalizeTree(node: LayoutNode | null | undefined): LayoutNode | null {
  if (!node) return null;
  if (node.type === "leaf") {
    if (node.id.startsWith("preview-slot-")) {
      return {
        type: "leaf",
        id: `leaf-${node.cardId}-${Date.now().toString(36)}`,
        cardId: node.cardId,
      };
    }
    return { ...node };
  }
  return {
    ...node,
    first: finalizeTree(node.first),
    second: finalizeTree(node.second),
  };
}

/**
 * 依據啟用的卡片清單建立「卡位恆定」的穩定排版樹 (Slot-Stable Layout Tree)
 * 徹底根治「每次開關卡片就會移位」的痛點：
 * - 上半部固定卡位槽：equity (左) ｜ bots (中) ｜ allocation (右)
 * - 下半部固定卡位槽：positions (左) ｜ activity_deck (右)
 * 開關任何卡片，其他卡片永遠待在其固定槽位，絕不隨機分裂或亂跳！
 */
export function buildStableTreeFromCardIds(
  activeCardIds: CardId[],
  existingTree?: LayoutNode | null
): LayoutNode {
  // 提取既有樹之分割比例，保持使用者調整過之拖拉比例
  const getNodeRatio = (ids: string[], defaultRatio: number) => {
    if (!existingTree) return defaultRatio;
    for (const id of ids) {
      const n = findNode(existingTree, id);
      if (n && n.type === "split") return n.ratio;
    }
    return defaultRatio;
  };

  const rootRatio = getNodeRatio(["v2-split-root", "split-root"], 0.46);
  const topTierRatio = getNodeRatio(["v2-split-top", "split-top-tier"], 0.62);
  const bottomTierRatio = getNodeRatio(["v2-split-bottom", "split-bottom-tier"], 0.58);
  const bottomLeftRatio = getNodeRatio(["split-bottom-left"], 0.52);
  const extraTierRatio = getNodeRatio(["v2-scroll-extra-row", "split-extra-tier"], 0.5);
  const outerExtraRatio = getNodeRatio(["v2-scroll-outer", "split-outer-extra"], 0.72);

  const hasEquity = activeCardIds.includes("equity");
  const hasAllocation = activeCardIds.includes("allocation");
  const hasBots = activeCardIds.includes("bots") || activeCardIds.includes("positions");
  const hasPipeline = activeCardIds.includes("pipeline");
  const hasActivity = activeCardIds.includes("activity_deck");
  const hasMarketWatch = activeCardIds.includes("market_watch");
  const hasRiskGuard = activeCardIds.includes("strategy_intents");

  // 1. 上半部 (equity | allocation 左右 50:50)
  let topNode: LayoutNode | null = null;
  if (hasEquity && hasAllocation) {
    topNode = {
      type: "split",
      id: "split-top-tier",
      direction: "row",
      ratio: topTierRatio,
      first: { type: "leaf", id: "leaf-equity", cardId: "equity" },
      second: { type: "leaf", id: "leaf-allocation", cardId: "allocation" },
    };
  } else if (hasEquity) {
    topNode = { type: "leaf", id: "leaf-equity", cardId: "equity" };
  } else if (hasAllocation) {
    topNode = { type: "leaf", id: "leaf-allocation", cardId: "allocation" };
  }

  // 2. 下半部左欄 (bots / pipeline 上下 52:48)
  let bottomLeftNode: LayoutNode | null = null;
  if (hasBots && hasPipeline) {
    bottomLeftNode = {
      type: "split",
      id: "split-bottom-left",
      direction: "col",
      ratio: bottomLeftRatio,
      first: { type: "leaf", id: "leaf-bots", cardId: "bots" },
      second: { type: "leaf", id: "leaf-pipeline", cardId: "pipeline" },
    };
  } else if (hasBots) {
    bottomLeftNode = { type: "leaf", id: "leaf-bots", cardId: "bots" };
  } else if (hasPipeline) {
    bottomLeftNode = { type: "leaf", id: "leaf-pipeline", cardId: "pipeline" };
  }

  // 3. 下半部 (bottomLeftNode | activity_deck 左右 57:43)
  let bottomNode: LayoutNode | null = null;
  if (bottomLeftNode && hasActivity) {
    bottomNode = {
      type: "split",
      id: "split-bottom-tier",
      direction: "row",
      ratio: bottomTierRatio,
      first: bottomLeftNode,
      second: { type: "leaf", id: "leaf-activity-deck", cardId: "activity_deck" },
    };
  } else if (bottomLeftNode) {
    bottomNode = bottomLeftNode;
  } else if (hasActivity) {
    bottomNode = { type: "leaf", id: "leaf-activity-deck", cardId: "activity_deck" };
  }

  // 4. 選配底層 (market_watch | strategy_intents)
  let extraNode: LayoutNode | null = null;
  if (hasMarketWatch && hasRiskGuard) {
    extraNode = {
      type: "split",
      id: "split-extra-tier",
      direction: "row",
      ratio: extraTierRatio,
      first: { type: "leaf", id: "leaf-market-watch", cardId: "market_watch" },
      second: { type: "leaf", id: "leaf-risk-guard", cardId: "strategy_intents" },
    };
  } else if (hasMarketWatch) {
    extraNode = { type: "leaf", id: "leaf-market-watch", cardId: "market_watch" };
  } else if (hasRiskGuard) {
    extraNode = { type: "leaf", id: "leaf-risk-guard", cardId: "strategy_intents" };
  }

  // 5. 上下結合
  let coreNode: LayoutNode | null = null;
  if (topNode && bottomNode) {
    coreNode = {
      type: "split",
      id: "split-root",
      direction: "col",
      ratio: rootRatio,
      first: topNode,
      second: bottomNode,
    };
  } else {
    coreNode = topNode ?? bottomNode;
  }

  if (coreNode && extraNode) {
    return {
      type: "split",
      id: "split-outer-extra",
      direction: "col",
      ratio: outerExtraRatio,
      first: coreNode,
      second: extraNode,
    };
  }

  if (coreNode) return coreNode;
  if (extraNode) return extraNode;

  return createDefaultTree();
}

const CORE_FOUR_CARDS: readonly CardId[] = ["equity", "allocation", "bots", "activity_deck"];
const ALL_SEVEN_CARDS: readonly CardId[] = [
  "equity",
  "allocation",
  "bots",
  "activity_deck",
  "pipeline",
  "market_watch",
  "strategy_intents",
];

/**
 * 依據分割樹結構精準反推目前所屬之預設佈局 ID（避免假打勾）
 */
export function detectLayoutPreset(root: LayoutNode | null | undefined): LayoutPresetId | null {
  if (!root) return "empty";
  const leaves = getAllLeaves(root);
  const allIds = getAllCardIds(root);

  if (leaves.length === 1 && allIds.length === 1 && allIds[0] === "bots") {
    return "focus_positions";
  }

  if (
    allIds.length === ALL_SEVEN_CARDS.length &&
    ALL_SEVEN_CARDS.every((id) => allIds.includes(id))
  ) {
    return "full9";
  }

  if (
    leaves.length === 4 &&
    allIds.length === 4 &&
    CORE_FOUR_CARDS.every((id) => allIds.includes(id)) &&
    root.type === "split"
  ) {
    if (root.direction === "row") return "quad";
    if (root.direction === "col") return "tsplit";
  }

  return null;
}

/**
 * 從樹中安全移除指定卡片（原位保留其餘所有節點、比例與同格其他頁籤）
 */
export function removeCardFromTree(
  root: LayoutNode | null | undefined,
  cardId: CardId
): LayoutNode | null {
  if (!root) return null;
  const leaves = getAllLeaves(root);
  const owner = leaves.find((leaf) =>
    leaf.tabs && leaf.tabs.length > 0 ? leaf.tabs.includes(cardId) : leaf.cardId === cardId
  );
  if (!owner) return root;
  if (owner.tabs && owner.tabs.length > 1) {
    return removeTabFromLeaf(root, owner.id, cardId);
  }
  return removeLeaf(root, owner.id);
}

/** 決定可選卡片在 3A 分頁模式下優先疊入的語意宿主張卡 */
const TAB_HOST_PREFERENCE: Partial<Record<CardId, CardId[]>> = {
  pipeline: ["bots", "activity_deck", "equity"],
  strategy_intents: ["allocation", "equity", "bots"],
  market_watch: ["activity_deck", "allocation", "bots"],
  equity: ["allocation", "bots", "activity_deck"],
  allocation: ["equity", "strategy_intents", "activity_deck"],
  bots: ["pipeline", "equity", "activity_deck"],
  activity_deck: ["market_watch", "bots", "allocation"],
};

/**
 * 將新卡片安全加入既有樹中，保留既有的分割位置、比例與頁籤
 * - preferTabStack=true 且已有 >= 4 格窗格時：自動疊入對應語意窗格成為同格頁籤（維持單屏零捲動）
 * - 否則：就地分裂適當窗格或補入底部延伸列，絕不回退到舊版 30:70 壓扁樹
 */
export function addCardToTree(
  root: LayoutNode | null | undefined,
  cardId: CardId,
  options?: { preferTabStack?: boolean }
): LayoutNode {
  if (!root) return createFocusTree(cardId);
  const existingIds = getAllCardIds(root);
  if (existingIds.includes(cardId)) return root;

  const leaves = getAllLeaves(root);
  const preferTabStack = Boolean(options?.preferTabStack);

  // 3A 單屏分頁模式且已有 >= 4 個獨立窗格：疊入最適合的語意窗格
  if (preferTabStack && leaves.length >= 4) {
    const prefs = TAB_HOST_PREFERENCE[cardId] ?? [];
    let targetLeaf: LeafNode | undefined;
    for (const hostCard of prefs) {
      targetLeaf = leaves.find((l) =>
        l.tabs && l.tabs.length > 0 ? l.tabs.includes(hostCard) : l.cardId === hostCard
      );
      if (targetLeaf) break;
    }
    targetLeaf ??= leaves[leaves.length - 1];
    return addTabToLeaf(root, targetLeaf.id, cardId);
  }

  // 若加上這張卡剛好齊集 7 張全卡
  const nextIds = [...existingIds, cardId];
  if (
    !preferTabStack &&
    nextIds.length === ALL_SEVEN_CARDS.length &&
    ALL_SEVEN_CARDS.every((id) => nextIds.includes(id))
  ) {
    return createFull7ScrollTree();
  }

  // 已有 1~3 格時，對語意鄰居做自然分裂，保留現有所有分割比例與位置
  const topCards: CardId[] = ["equity", "allocation"];
  const isNewTop = topCards.includes(cardId);

  if (leaves.length === 1) {
    const only = leaves[0];
    const isOnlyTop = topCards.includes(only.cardId);
    if (isNewTop !== isOnlyTop) {
      return {
        type: "split",
        id: "v2-split-root",
        direction: "col",
        ratio: 0.46,
        first: isNewTop ? createFocusTree(cardId) : cloneTree(only),
        second: isNewTop ? cloneTree(only) : createFocusTree(cardId),
      };
    }
    return splitLeaf(root, only.id, "row", isNewTop && cardId === "equity" ? "before" : "after", cardId);
  }

  // 3C 超過 4 格：若已有下方擴充列就並排加入，否則在最底部新增一列不擠壓首屏 4 卡
  if (leaves.length >= 4) {
    const extraRow = findNode(root, "v2-scroll-extra-row");
    if (extraRow) {
      const extraLeaves = getAllLeaves(extraRow);
      const anchor = extraLeaves[extraLeaves.length - 1];
      if (anchor) {
        return splitLeaf(root, anchor.id, "row", "after", cardId);
      }
    }
    return {
      type: "split",
      id: "v2-scroll-outer",
      direction: "col",
      ratio: 0.72,
      first: cloneTree(root),
      second: {
        type: "leaf",
        id: `v2-leaf-${cardId === "activity_deck" ? "audit" : cardId}`,
        cardId,
      },
    };
  }

  // 2~3 格：優先找同排鄰居左右分裂，否則在根部上下對齊
  const sameRowLeaf = leaves.find((l) => topCards.includes(l.cardId) === isNewTop);
  if (sameRowLeaf) {
    const placeBefore =
      (isNewTop && cardId === "equity") || (!isNewTop && cardId === "bots");
    return splitLeaf(root, sameRowLeaf.id, "row", placeBefore ? "before" : "after", cardId);
  }

  return {
    type: "split",
    id: `v2-split-${Date.now().toString(36)}`,
    direction: "col",
    ratio: 0.46,
    first: isNewTop ? createFocusTree(cardId) : cloneTree(root),
    second: isNewTop ? cloneTree(root) : createFocusTree(cardId),
  };
}

/**
 * 3A → 3C 轉換：將所有同格頁籤無損展開為獨立平鋪窗格（不覆蓋非頁籤的單卡／4卡佈局）
 */
export function expandTabbedTreeToScroll(root: LayoutNode | null | undefined): LayoutNode | null {
  if (!root) return null;
  const leaves = getAllLeaves(root);
  const hasTabs = leaves.some((l) => l.tabs && l.tabs.length > 1);
  if (!hasTabs) return root;

  const allIds = getAllCardIds(root);
  if (
    allIds.length === ALL_SEVEN_CARDS.length &&
    ALL_SEVEN_CARDS.every((id) => allIds.includes(id))
  ) {
    return createFull7ScrollTree();
  }

  // 展開所有多頁籤：保留各格主頁籤原位，將其餘頁籤抽至下方延伸列
  const extraCardIds: CardId[] = [];
  function stripSecondaryTabs(node: LayoutNode): LayoutNode {
    if (node.type === "leaf") {
      if (node.tabs && node.tabs.length > 1) {
        const primary = node.activeTab && node.tabs.includes(node.activeTab)
          ? node.activeTab
          : node.tabs[0];
        for (const tid of node.tabs) {
          if (tid !== primary && !extraCardIds.includes(tid)) {
            extraCardIds.push(tid);
          }
        }
        return { type: "leaf", id: node.id, cardId: primary };
      }
      return { ...node };
    }
    return {
      ...node,
      first: stripSecondaryTabs(node.first),
      second: stripSecondaryTabs(node.second),
    };
  }

  let baseTree: LayoutNode = stripSecondaryTabs(root);
  for (const cid of extraCardIds) {
    baseTree = addCardToTree(baseTree, cid, { preferTabStack: false });
  }
  return baseTree;
}

/**
 * 3C → 3A 轉換：將超過 4 個獨立窗格的平鋪佈局收斂為單屏 4 格分頁疊合（不動 1–4 格佈局）
 */
export function collapseTreeToTabbed(root: LayoutNode | null | undefined): LayoutNode | null {
  if (!root) return null;
  const leaves = getAllLeaves(root);
  if (leaves.length <= 4) return root;

  const allIds = getAllCardIds(root);
  if (
    allIds.length === ALL_SEVEN_CARDS.length &&
    ALL_SEVEN_CARDS.every((id) => allIds.includes(id))
  ) {
    return createFull7TabbedTree();
  }

  // 先建立最多 4 個獨立窗格基底（優先保留核心 4 卡），再把其餘卡片疊入對應分頁
  const corePresent = CORE_FOUR_CARDS.filter((id) => allIds.includes(id));
  const nonCore = allIds.filter((id) => !CORE_FOUR_CARDS.includes(id));
  const baseCards = [...corePresent, ...nonCore].slice(0, 4);
  const overflowCards = [...corePresent, ...nonCore].slice(4);

  let nextTree: LayoutNode =
    baseCards.length === 4 && CORE_FOUR_CARDS.every((id) => baseCards.includes(id))
      ? createDefaultTree()
      : createFocusTree(baseCards[0]);

  if (!(baseCards.length === 4 && CORE_FOUR_CARDS.every((id) => baseCards.includes(id)))) {
    for (let i = 1; i < baseCards.length; i++) {
      nextTree = addCardToTree(nextTree, baseCards[i], { preferTabStack: false });
    }
  }

  for (const cid of overflowCards) {
    nextTree = addCardToTree(nextTree, cid, { preferTabStack: true });
  }
  return nextTree;
}

