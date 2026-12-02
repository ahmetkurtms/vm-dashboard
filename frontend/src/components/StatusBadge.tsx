import { STATUS_ICON, STATUS_LABEL } from "../format";
import type { Status } from "../types";

interface Props {
  status: Status;
  label?: string;
  size?: "sm" | "md" | "lg";
  title?: string;
}

/** Coloured pill with an icon and a text label (never colour alone). */
export function StatusBadge({ status, label, size = "md", title }: Props) {
  return (
    <span className={`badge badge-${size} s-${status}`} title={title}>
      <span className="badge-icon" aria-hidden>
        {STATUS_ICON[status]}
      </span>
      {label ?? STATUS_LABEL[status]}
    </span>
  );
}

/** Small round status dot with an icon, for dense lists. */
export function StatusDot({ status, title }: { status: Status; title?: string }) {
  return (
    <span className={`dot s-${status}`} title={title ?? STATUS_LABEL[status]} role="img" aria-label={STATUS_LABEL[status]}>
      {STATUS_ICON[status]}
    </span>
  );
}
