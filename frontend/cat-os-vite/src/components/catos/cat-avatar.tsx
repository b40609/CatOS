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

function renderPresetSvg(id: AvatarPresetId) {
  switch (id) {
    case "titanium-cat":
      return (
        <svg viewBox="0 0 64 64" className="size-full" aria-hidden="true">
          <rect width="64" height="64" rx="32" fill="#141820" />
          <circle cx="32" cy="32" r="30.5" fill="none" stroke="rgba(226,232,240,0.22)" strokeWidth="1.5" />
          <path
            d="M17 44V21l9.5 7.5h11L47 21v23c0 5-6.5 9-15 9s-15-4-15-9Z"
            fill="#1f2633"
            stroke="#cbd5e1"
            strokeWidth="2"
            strokeLinejoin="round"
          />
          <path d="M23.5 34.5h5.5M35 34.5h5.5" stroke="#f8fafc" strokeWidth="2.4" strokeLinecap="round" />
          <path d="M32 39.5l-2.4-2.2h4.8L32 39.5Z" fill="#94a3b8" />
        </svg>
      );

    case "cyber-lynx":
      return (
        <svg viewBox="0 0 64 64" className="size-full" aria-hidden="true">
          <rect width="64" height="64" rx="32" fill="#071318" />
          <circle cx="32" cy="32" r="30.5" fill="none" stroke="rgba(34,211,238,0.38)" strokeWidth="1.5" />
          <polygon
            points="16,42 18,17 28,26 36,26 46,17 48,42 32,52"
            fill="#0d222b"
            stroke="#22d3ee"
            strokeWidth="2"
            strokeLinejoin="round"
          />
          <polygon points="22,34 28,32 27,36" fill="#67e8f9" />
          <polygon points="42,34 36,32 37,36" fill="#67e8f9" />
          <path d="M29 41h6" stroke="#22d3ee" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
      );

    case "noir-prism":
      return (
        <svg viewBox="0 0 64 64" className="size-full" aria-hidden="true">
          <rect width="64" height="64" rx="32" fill="#0c0d11" />
          <circle cx="32" cy="32" r="30.5" fill="none" stroke="rgba(255,255,255,0.16)" strokeWidth="1.5" />
          <polygon
            points="32,12 50,24 44,47 20,47 14,24"
            fill="#15171e"
            stroke="#e2e8f0"
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
          <polygon points="32,19 43,27 32,43 21,27" fill="none" stroke="#f08a3e" strokeWidth="1.8" />
          <circle cx="32" cy="30" r="3" fill="#f08a3e" />
        </svg>
      );

    case "emerald-sig":
      return (
        <svg viewBox="0 0 64 64" className="size-full" aria-hidden="true">
          <rect width="64" height="64" rx="32" fill="#06140f" />
          <circle cx="32" cy="32" r="30.5" fill="none" stroke="rgba(16,185,129,0.38)" strokeWidth="1.5" />
          <path
            d="M17 44V20l9 7h12l9-7v24c0 4.5-6.5 8-15 8s-15-3.5-15-8Z"
            fill="#0b241b"
            stroke="#10b981"
            strokeWidth="1.9"
            strokeLinejoin="round"
          />
          <path
            d="M21 37l6-5 4.5 4.5L38 30l5 4"
            fill="none"
            stroke="#34d399"
            strokeWidth="2.3"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );

    case "kline-crest":
      return (
        <svg viewBox="0 0 64 64" className="size-full" aria-hidden="true">
          <rect width="64" height="64" rx="32" fill="#0d0e13" />
          <circle cx="32" cy="32" r="30.5" fill="none" stroke="rgba(255,255,255,0.16)" strokeWidth="1.5" />
          {/* Three crisp candlesticks */}
          <line x1="21" y1="18" x2="21" y2="46" stroke="#ef4a5c" strokeWidth="1.8" strokeLinecap="round" />
          <rect x="17.5" y="25" width="7" height="14" rx="1.5" fill="#ef4a5c" />
          <line x1="32" y1="15" x2="32" y2="49" stroke="#f08a3e" strokeWidth="1.8" strokeLinecap="round" />
          <rect x="28.5" y="22" width="7" height="17" rx="1.5" fill="#f08a3e" />
          <line x1="43" y1="14" x2="43" y2="44" stroke="#24c078" strokeWidth="1.8" strokeLinecap="round" />
          <rect x="39.5" y="19" width="7" height="16" rx="1.5" fill="#24c078" />
        </svg>
      );

    case "obsidian-cat":
    default:
      return (
        <svg viewBox="0 0 64 64" className="size-full" aria-hidden="true">
          <rect width="64" height="64" rx="32" fill="#0c0d12" />
          <circle cx="32" cy="32" r="30.5" fill="none" stroke="rgba(240,138,62,0.45)" strokeWidth="1.6" />
          {/* Crisp geometric black cat silhouette */}
          <path
            d="M16.5 43.5V19.5l10 8h11l10-8v24c0 5-6.8 9-15.5 9s-15.5-4-15.5-9Z"
            fill="#181922"
            stroke="#e5e7eb"
            strokeWidth="1.9"
            strokeLinejoin="round"
          />
          {/* Inner ear accents */}
          <polygon points="19.5,24 24,27.5 19.5,29.5" fill="#f08a3e" opacity="0.85" />
          <polygon points="44.5,24 40,27.5 44.5,29.5" fill="#f08a3e" opacity="0.85" />
          {/* Sharp golden eyes */}
          <polygon points="22.5,34 28.5,33 26.5,37.2" fill="#ffbe6b" />
          <polygon points="41.5,34 35.5,33 37.5,37.2" fill="#ffbe6b" />
          {/* Nose & subtle whiskers */}
          <polygon points="32,40.5 29.5,38 34.5,38" fill="#f08a3e" />
          <path d="M12.5 37.5h6M45.5 37.5h6" stroke="rgba(255,255,255,0.35)" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      );
  }
}

export function CatAvatar({
  avatarId = "obsidian-cat",
  customUrl,
  size = "md",
  className,
}: {
  avatarId?: AvatarPresetId | string;
  customUrl?: string;
  size?: "sm" | "md" | "lg" | "xl";
  className?: string;
}) {
  const sizeCls =
    size === "sm"
      ? "size-8"
      : size === "md"
      ? "size-[34px]"
      : size === "lg"
      ? "size-11"
      : "size-14";

  const validId: AvatarPresetId = AVATAR_PRESETS.some((p) => p.id === avatarId)
    ? (avatarId as AvatarPresetId)
    : "obsidian-cat";

  return (
    <span
      className={cn(
        "relative inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-[#0c0d12] ring-1 ring-white/[0.12] shadow-sm select-none",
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
        renderPresetSvg(validId)
      )}
    </span>
  );
}
