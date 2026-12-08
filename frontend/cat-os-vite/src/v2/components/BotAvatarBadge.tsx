import {
  Anchor,
  Compass,
  Cpu,
  Crown,
  Flame,
  Gem,
  Orbit,
  Radar,
  Scale,
  Shield,
  Target,
  Zap,
  type LucideIcon,
} from "lucide-react";
import type { BotIconKey } from "@/v2/store/v2BotRosterStore";

export const BOT_ICON_MAP: Record<BotIconKey, { icon: LucideIcon; label: string }> = {
  compass: { icon: Compass, label: "趨勢羅盤" },
  radar: { icon: Radar, label: "突破雷達" },
  orbit: { icon: Orbit, label: "星軌輪動" },
  shield: { icon: Shield, label: "防禦護盾" },
  zap: { icon: Zap, label: "高頻閃電" },
  gem: { icon: Gem, label: "價值稜鏡" },
  crown: { icon: Crown, label: "主權旗艦" },
  flame: { icon: Flame, label: "動能火焰" },
  target: { icon: Target, label: "精準狙擊" },
  cpu: { icon: Cpu, label: "量化核心" },
  anchor: { icon: Anchor, label: "穩健錨定" },
  scale: { icon: Scale, label: "套利天秤" },
};

export const BOT_ICON_KEYS = Object.keys(BOT_ICON_MAP) as BotIconKey[];

export function BotAvatarBadge({
  icon,
  color,
  size = "md",
  statusDot,
}: {
  icon: BotIconKey;
  color: string;
  size?: "sm" | "md" | "lg";
  statusDot?: "running" | "paused" | "stopped" | "idle";
}) {
  const Icon = BOT_ICON_MAP[icon]?.icon ?? Cpu;
  const dim = size === "sm" ? "size-6" : size === "lg" ? "size-10" : "size-8";
  const icDim = size === "sm" ? "size-3.5" : size === "lg" ? "size-5" : "size-4";

  const dotColor =
    statusDot === "running"
      ? "var(--v2-up)"
      : statusDot === "paused"
      ? "var(--v2-warn)"
      : statusDot === "stopped"
      ? "var(--v2-dim)"
      : undefined;

  return (
    <span
      className={`relative inline-grid shrink-0 place-items-center rounded-md ${dim}`}
      style={{
        background: `${color}1C`,
        border: `1px solid ${color}55`,
        color,
      }}
    >
      <Icon className={icDim} strokeWidth={1.9} />
      {dotColor && (
        <span
          className="absolute -right-0.5 -bottom-0.5 size-2 rounded-full"
          style={{
            background: dotColor,
            boxShadow: "0 0 0 1.5px var(--v2-surface)",
          }}
        />
      )}
    </span>
  );
}
