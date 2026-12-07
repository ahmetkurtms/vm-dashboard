import { Info, Server } from "lucide-react";
import { age, clockTime, STATUS_LABEL } from "../format";
import type { Change, Status, KubeEvent } from "../types";
import { StatusIcon } from "./StatusBadge";

/** The namespace an event belongs to, as a filter key. Node and other cluster-wide events have none. */
export const NO_NAMESPACE = "~none";
export const eventNamespace = (e: KubeEvent) => e.namespace || NO_NAMESPACE;

/** Dropdown that narrows events to one namespace. Lists every namespace, also those without events. */
export function EventFilter({ events, namespaces: all, value, onChange }: { events: KubeEvent[]; namespaces: string[]; value: string; onChange: (v: string) => void }) {
  const counts = new Map<string, number>([...all, NO_NAMESPACE].map((ns) => [ns, 0]));
  for (const e of events) counts.set(eventNamespace(e), (counts.get(eventNamespace(e)) ?? 0) + 1);
  // most events first, then by name; events without a namespace (the node itself) last
  const namespaces = [...counts.entries()].sort(
    (a, b) => Number(a[0] === NO_NAMESPACE) - Number(b[0] === NO_NAMESPACE) || b[1] - a[1] || a[0].localeCompare(b[0]),
  );
  return (
    <select className="select" value={value} onChange={(e) => onChange(e.target.value)} aria-label="Filter events by namespace">
      <option value="">All namespaces ({events.length})</option>
      {namespaces.map(([ns, n]) => (
        <option key={ns} value={ns}>
          {ns === NO_NAMESPACE ? "No namespace (node, cluster)" : ns} ({n})
        </option>
      ))}
    </select>
  );
}

/** Event types to filter by. Kubernetes has Normal and Warning; Critical is a Warning that means something broke. */
export type EventType = "all" | "Normal" | "Warning" | "Critical";
const EVENT_TYPES: { value: EventType; label: string }[] = [
  { value: "all", label: "All types" },
  { value: "Normal", label: "Normal" },
  { value: "Warning", label: "Warning" },
  { value: "Critical", label: "Critical" },
];
export const isEventType = (v: unknown): v is EventType => EVENT_TYPES.some((t) => t.value === v);
export const matchesEventType = (e: KubeEvent, t: EventType) =>
  t === "all" || (t === "Critical" ? e.critical : e.type === t);
const eventTypeOf = (e: KubeEvent): Exclude<EventType, "all"> => (e.critical ? "Critical" : e.type);

/** Dropdown that narrows events to one type. Warning includes the critical ones. */
export function EventTypeFilter({ events, value, onChange }: { events: KubeEvent[]; value: EventType; onChange: (v: EventType) => void }) {
  return (
    <select className="select" value={value} onChange={(e) => onChange(e.target.value as EventType)} aria-label="Filter events by type">
      {EVENT_TYPES.map((t) => (
        <option key={t.value} value={t.value}>
          {t.label} ({events.filter((e) => matchesEventType(e, t.value)).length})
        </option>
      ))}
    </select>
  );
}

function EventIcon({ e }: { e: KubeEvent }) {
  if (e.critical) return <StatusIcon status="unhealthy" label="Critical" />;
  if (e.type === "Warning") return <StatusIcon status="warning" label="Warning" />;
  return <Info className="status-icon event-normal" size={16} strokeWidth={2.25} aria-label="Normal" role="img" />;
}

/** Events, newest first, each with its type and how long ago it last happened. */
export function EventsList({ events, empty, checkedAt }: { events: KubeEvent[]; empty: string; checkedAt: string | null }) {
  if (!events.length) return <p className="muted">{empty}</p>;
  return (
    <ul className="list scroll">
      {events.map((e, i) => {
        const type = eventTypeOf(e);
        // a repeated event: over how long it kept happening
        const span = e.count > 1 && e.first_seen && e.last_seen ? age(e.first_seen, e.last_seen) : null;
        const when = [
          e.first_seen && `First seen: ${clockTime(e.first_seen)} (${age(e.first_seen, checkedAt)} before the check)`,
          e.last_seen && `Last seen: ${clockTime(e.last_seen)}`,
        ].filter(Boolean).join("\n");
        return (
          <li key={i} className="list-row">
            <EventIcon e={e} />
            <div className="list-main">
              <div>
                <span className={`event-type ${type.toLowerCase()}`}>{type}</span> <strong>{e.reason}</strong> · {e.object_kind}{" "}
                {e.namespace ? `${e.namespace}/` : ""}
                {e.object_name}
                {e.count > 1 && <span className="muted"> ×{e.count}{span && span !== "<1m" ? ` over ${span}` : ""}</span>}
              </div>
              <div className="muted small clamp">{e.message}</div>
            </div>
            {/* the same age as a pod's (how long before the check it last happened), and the time it happened */}
            <span className="event-when" title={when}>
              <time className="event-age" dateTime={e.last_seen ?? undefined}>
                {age(e.last_seen, checkedAt)}
              </time>
              {e.last_seen && <span className="event-clock">{clockTime(e.last_seen)}</span>}
            </span>
          </li>
        );
      })}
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
