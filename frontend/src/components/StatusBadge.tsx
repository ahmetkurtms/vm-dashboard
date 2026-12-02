import { CircleArrowOutUpRight, CircleCheck, CircleDashed, CircleX, TriangleAlert, Unplug, type LucideIcon } from "lucide-react";
import { STATUS_LABEL } from "../format";
import type { Status } from "../types";

const ICONS: Record<Status, LucideIcon> = {
  healthy: CircleCheck,
  warning: TriangleAlert,
  unhealthy: CircleX,
  evicted: CircleArrowOutUpRight,
  unreachable: Unplug,
  pending: CircleDashed,
};

/** Status icon in the status colour. Decorative unless `label` is given. */
export function StatusIcon({ status, size = 16, label }: { status: Status; size?: number; label?: string }) {
  const Icon = ICONS[status];
  return (
    <Icon
      className={`status-icon s-${status}`}
      size={size}
      strokeWidth={2.25}
      aria-hidden={label ? undefined : true}
      aria-label={label}
      role={label ? "img" : undefined}
    />
  );
}

interface Props {
  status: Status;
  label?: string;
  size?: "sm" | "md" | "lg";
  title?: string;
}

/** Soft pill with an icon and a text label (never colour alone). */
export function StatusBadge({ status, label, size = "md", title }: Props) {
  const Icon = ICONS[status];
  return (
    <span className={`badge badge-${size} s-${status}`} title={title}>
      <Icon size={size === "lg" ? 16 : 14} strokeWidth={2.25} aria-hidden />
      {label ?? STATUS_LABEL[status]}
    </span>
  );
}

/** Small round dot for dense lists; labelled for screen readers and on hover. */
export function StatusDot({ status, title }: { status: Status; title?: string }) {
  return <span className={`dot s-${status}`} title={title ?? STATUS_LABEL[status]} role="img" aria-label={STATUS_LABEL[status]} />;
}
