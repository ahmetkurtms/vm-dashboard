import { Server } from "lucide-react";
import { clockTime, STATUS_LABEL, timeAgo } from "../format";
import type { Change, Status, WarningEvent } from "../types";
import { StatusIcon } from "./StatusBadge";

/** The namespace a warning event belongs to, as a filter key. Node and other cluster-wide events have none. */
export const NO_NAMESPACE = "~none";
export const eventNamespace = (e: WarningEvent) => e.namespace || NO_NAMESPACE;

/** Dropdown that narrows warning events to one namespace. */
export function EventFilter({ events, value, onChange }: { events: WarningEvent[]; value: string; onChange: (v: string) => void }) {
  const counts = new Map<string, number>();
  for (const e of events) counts.set(eventNamespace(e), (counts.get(eventNamespace(e)) ?? 0) + 1);
  // most events first; events without a namespace (the node itself) last
  const namespaces = [...counts.entries()].sort(
    (a, b) => Number(a[0] === NO_NAMESPACE) - Number(b[0] === NO_NAMESPACE) || b[1] - a[1] || a[0].localeCompare(b[0]),
  );
  return (
    <select className="select" value={value} onChange={(e) => onChange(e.target.value)} aria-label="Filter warning events by namespace">
      <option value="">All namespaces ({events.length})</option>
      {namespaces.map(([ns, n]) => (
        <option key={ns} value={ns}>
          {ns === NO_NAMESPACE ? "No namespace (node, cluster)" : ns} ({n})
        </option>
      ))}
    </select>
  );
}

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

interface ChangesProps {
  changes: Change[];
  showCluster?: boolean; // changes of several VMs: lead each row with the VM it happened on
  linkFor?: (c: Change) => string | undefined; // the whole row links here (the VM, or the VM with the pod open)
  onSelect?: (c: Change) => void; // the whole row is a button (e.g. opens the pod on this VM page)
  canSelect?: (c: Change) => boolean;
}

/** Status changes, newest first. A row can link to the VM or pod it is about. */
export function ChangesList({ changes, showCluster = false, linkFor, onSelect, canSelect }: ChangesProps) {
  if (!changes.length) return <p className="muted">No status changes recorded yet.</p>;
  return (
    <ul className="list">
      {changes.map((c, i) => {
        const href = linkFor?.(c);
        const selectable = !href && onSelect && (canSelect?.(c) ?? true);
        const body = <ChangeRow c={c} showCluster={showCluster} />;
        const hint = c.kind === "pod" ? "Open this pod" : "Open this VM";
        return (
          <li key={i}>
            {href ? (
              <a className="list-row change-row clickable" href={href} title={hint}>
                {body}
              </a>
            ) : selectable ? (
              <button type="button" className="list-row change-row clickable" onClick={() => onSelect!(c)} title={hint}>
                {body}
              </button>
            ) : (
              <div className="list-row change-row">{body}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function ChangeRow({ c, showCluster }: { c: Change; showCluster: boolean }) {
  const vm = c.cluster_name ?? c.cluster_id;
  // the VM's own status change is named by the VM tag already
  const name = showCluster && c.kind === "cluster" ? null : c.name;
  return (
    <>
      <StatusIcon status={c.new_status} label={STATUS_LABEL[c.new_status]} />
      <div className="list-main">
        <div className="change-head">
          {showCluster && (
            <span className="vm-tag">
              <Server size={14} aria-hidden /> {vm}
            </span>
          )}
          {name && <strong className="change-name">{name}</strong>}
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
    </>
  );
}
