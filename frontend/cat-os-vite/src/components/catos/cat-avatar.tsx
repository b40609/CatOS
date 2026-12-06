import { Cat } from "lucide-react";
import { cn } from "@/lib/utils";

export type AvatarPresetId =
  | "obsidian-cat"
  | "titanium-cat"
  | "cyber-lynx"
  | "noir-prism"
  | "emerald-sig"
  | "kline-crest";

export interface AvatarPreset {
  id: AvatarPresetId;
  nameZh: string;
  nameEn: string;
  descZh: string;
}

export const AVATAR_PRESETS: AvatarPreset[] = [
  {
    id: "obsidian-cat",
    nameZh: "黑曜金瞳貓",
    nameEn: "Obsidian Cat",
    descZh: "極簡幾何黑貓搭配暖金銳利瞳線（預設）",
  },
  {
    id: "titanium-cat",
    nameZh: "冷鈦銀貓",
    nameEn: "Titanium Cat",
    descZh: "深鈦底色與冷銀銳角貓耳輪廓",
  },
  {
    id: "cyber-lynx",
    nameZh: "賽博山貓",
    nameEn: "Cyber Lynx",
    descZh: "暗夜青光菱形耳標與終端線框",
  },
  {
    id: "noir-prism",
    nameZh: "暗夜稜鏡",
    nameEn: "Noir Prism",
    descZh: "低調精密八角切面量化徽章",
  },
  {
    id: "emerald-sig",
    nameZh: "翡翠信號貓",
    nameEn: "Emerald Signal",
    descZh: "墨玉黑底配翡翠綠折線脈衝",
  },
  {
    id: "kline-crest",
    nameZh: "K 線紋章",
    nameEn: "Kline Crest",
    descZh: "三柱高低 K 線極簡交易員印記",
  },
];

export function CatAvatar({
  avatarId = "obsidian-cat",
  customUrl,
  size = "md",
  className,
}: {
  avatarId?: AvatarPresetId | string;
  customUrl?: string;
  size?: "sm" | "md" | "lg" | "xl" | "2xl";
  className?: string;
}) {
  const sizeCls =
    size === "sm"
      ? "size-8"
      : size === "md"
      ? "size-[34px]"
      : size === "lg"
      ? "size-11"
      : size === "xl"
      ? "size-14"
      : "size-24";

  void avatarId; // 舊版預設插畫頭貼已停用；保留參數相容既有呼叫端
  const iconCls = size === "2xl" ? "size-10" : size === "xl" ? "size-7" : size === "lg" ? "size-5" : "size-4";

  return (
    <span
      className={cn(
        "relative inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-white/[0.06] ring-1 ring-white/[0.1] select-none",
        sizeCls,
        className
      )}
    >
      {customUrl ? (
        <img
          src={customUrl}
          alt="CatOS 頭貼"
          className="size-full object-cover"
        />
      ) : (
        <Cat className={cn(iconCls, "text-primary")} strokeWidth={2} aria-hidden="true" />
      )}
    </span>
  );
}
