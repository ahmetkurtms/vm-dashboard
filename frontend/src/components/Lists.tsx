import { clockTime, STATUS_LABEL, timeAgo } from "../format";
import type { Change, HistoryPoint, Status, WarningEvent } from "../types";
import { StatusIcon } from "./StatusBadge";

export function EventsList({ events, windowMinutes }: { events: WarningEvent[]; windowMinutes: number }) {
  if (!events.length) return <p className="muted">No warning events in the last {windowMinutes} minutes.</p>;
  return (
    <ul className="list scroll">
      {events.map((e, i) => (
        <li key={i} className="list-row">
          <StatusIcon status="warning" />
          <div className="list-main">
            <div>
              <strong>{e.reason}</strong> · {e.object_kind} {e.namespace ? `${e.namespace}/` : ""}
              {e.object_name}
              {e.count > 1 && <span className="muted"> ×{e.count}</span>}
            </div>
            <div className="muted small clamp">{e.message}</div>
          </div>
          <time className="muted small" dateTime={e.last_seen ?? undefined}>
            {timeAgo(e.last_seen)}
          </time>
        </li>
      ))}
    </ul>
  );
}

const KIND_LABEL: Record<Change["kind"], string> = { cluster: "Overall", node: "VM", service: "Service", pod: "Pod" };

export function ChangesList({ changes, showCluster = false }: { changes: Change[]; showCluster?: boolean }) {
  if (!changes.length) return <p className="muted">No status changes recorded yet.</p>;
  return (
    <ul className="list">
      {changes.map((c, i) => (
        <li key={i} className="list-row">
          <StatusIcon status={c.new_status} label={STATUS_LABEL[c.new_status]} />
          <div className="list-main">
            <div>
              <span className="kind-tag">{KIND_LABEL[c.kind]}</span> <strong>{c.name}</strong>
              {showCluster && c.kind !== "cluster" && <span className="muted"> on {c.cluster_name ?? c.cluster_id}</span>}
            </div>
            <div className="small">
              {c.old_status ? `${STATUS_LABEL[c.old_status as Status] ?? c.old_status} → ` : ""}
              <span className={`text-${c.new_status}`}>{STATUS_LABEL[c.new_status]}</span>
              {c.reason && <span className="muted"> · {c.reason}</span>}
            </div>
          </div>
          <time className="muted small" dateTime={c.checked_at} title={c.checked_at}>
            {clockTime(c.checked_at)}
          </time>
        </li>
      ))}
    </ul>
  );
}

/** One tick per check over the last 24h, coloured by the cluster's status at that check. */
export function HistoryStrip({ points }: { points: HistoryPoint[] }) {
  if (!points.length) return null;
  return (
    <div className="panel" aria-label="Cluster status at each check over the last 24 hours">
      <div className="history-ticks">
        {points.map((p, i) => (
          <span
            key={i}
            className={`tick s-${p.status}`}
            title={`${clockTime(p.checked_at)}: ${STATUS_LABEL[p.status]}`}
          />
        ))}
      </div>
      <div className="history-axis faint small">
        <span>{clockTime(points[0].checked_at)}</span>
        <span>Status over the last 24 h · {points.length} checks</span>
        <span>now</span>
      </div>
    </div>
  );
}
