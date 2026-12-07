import { ChevronDown, ChevronRight, ChevronsUpDown, ChevronUp, Loader2, ScrollText, Trash2 } from "lucide-react";
import { Fragment, type MouseEvent, useState } from "react";
import { age, byName, clockTime, containerTone, finishedKind, IMAGE_LABEL, newestPod, podText, podTone, serviceWord, shortDigest, ver, WORD_TONE } from "../format";
import type { FinishedKind, PodInfo, Recommendation, ServiceInfo, Status } from "../types";
import { DeletePods } from "./DeletePods";
import { AdviceLink } from "./Recommendations";
import { StatusIcon } from "./StatusBadge";

interface Props {
  services: ServiceInfo[];
  fleetVersions: Record<string, string>; // service id -> version most VMs run
  fleetDigests: Record<string, string>; // service id -> image digest most VMs on that version pulled
  adviceFor: (s: ServiceInfo) => Recommendation | undefined;
  onAdvice: (s: ServiceInfo, advice: Recommendation) => void; // opens the side panel with that advice
  onPodClick: (pod: PodInfo) => void;
  onPodLogs: (pod: PodInfo) => void; // opens the pod's logs
  onlyProblems: boolean;
  checkedAt: string | null; // the VM's last check: pod ages are measured then
  sort: SvcSortKey;
  dir: SortDir;
  onSort: (k: SvcSortKey) => void; // a column header was clicked
  // set when the VM's pods may be deleted: the finished ones of a service, or any one pod
  deletePods?: {
    kinds: FinishedKind[]; // the kinds ticked (shared with the VM's own control)
    onKinds: (kinds: FinishedKind[]) => void;
    onDelete: (s: ServiceInfo) => void;
    onDeletePod: (p: PodInfo) => void; // one pod, whatever its state
    // what is being deleted: "" the whole VM, a service id, "ns:<namespace>", or "pod:<namespace>/<name>"
    deleting: string | null;
  };
}

const MAX_SQUARES = 30;

/* ---------------------------------------------------------------- sorting, by clicking a column header */

export type SvcSortKey = "name" | "status" | "version" | "ready" | "restarts" | "age";
export type SortDir = "asc" | "desc";
export const SVC_SORT_KEYS: SvcSortKey[] = ["name", "status", "version", "ready", "restarts", "age"];

/** Name and Ready start ascending (A→Z, least ready first); the rest start with the biggest / worst. */
export const svcDefaultDir = (k: SvcSortKey): SortDir => (k === "name" || k === "ready" ? "asc" : "desc");

/**
 * Sorts services by a column, using the same numbers the row shows. Status uses rank (how bad, worst first when
 * descending). Missing values (no version, no replicas, no pods) go last; ties: worst first, then name.
 */
export function sortServices(list: ServiceInfo[], k: SvcSortKey, dir: SortDir, rank: (s: ServiceInfo) => number, checkedAt: string | null): ServiceInfo[] {
  const ref = checkedAt ? Date.parse(checkedAt) : Date.now();
  const active = (s: ServiceInfo) => s.pods.filter((p) => p.status !== "evicted");
  const value = (s: ServiceInfo): number | string | null => {
    switch (k) {
      case "name": return s.name;
      case "status": return rank(s);
      case "version": return s.version ? s.version.replace(/^v(?=\d)/i, "") : null; // "v1.2" and "1.2" alike
      case "ready": return s.desired ? (s.ready ?? 0) / s.desired : null;
      case "restarts": return active(s).length ? active(s).reduce((n, p) => n + p.restarts, 0) : null;
      case "age": {
        const newest = newestPod(active(s));
        return newest?.created_at ? ref - Date.parse(newest.created_at) : null;
      }
    }
  };
  const sign = dir === "asc" ? 1 : -1;
  return [...list].sort((a, b) => {
    const va = value(a);
    const vb = value(b);
    if (va == null && vb != null) return 1;
    if (vb == null && va != null) return -1;
    if (va != null && vb != null && va !== vb) {
      const c =
        typeof va === "string"
          ? va.localeCompare(vb as string, undefined, { numeric: true, sensitivity: "base" })
          : va - (vb as number);
      if (c) return sign * c;
    }
    return rank(b) - rank(a) || byName(a, b) || a.namespace.localeCompare(b.namespace);
  });
}

/** A column header: click to sort by it, click again to turn the order around. */
function SortTh({ k, label, sort, dir, onSort, className, title }: { k: SvcSortKey; label: string; sort: SvcSortKey; dir: SortDir; onSort: (k: SvcSortKey) => void; className?: string; title?: string }) {
  const active = sort === k;
  const Icon = !active ? ChevronsUpDown : dir === "asc" ? ChevronUp : ChevronDown;
  return (
    <th className={className} title={title} aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" onClick={() => onSort(k)}>
        {label}
        <Icon size={13} className="sort-icon" aria-hidden />
      </button>
    </th>
  );
}

/** Status word with its icon and colour (which always fit the word). */
function WordBadge({ word, tone, title }: { word: string; tone: Status; title?: string }) {
  return (
    <span className={`badge badge-md s-${tone}`} title={title}>
      <StatusIcon status={tone} size={14} />
      {word}
    </span>
  );
}

/** "Available · Progressing" as OpenLens lists a Deployment's conditions: the ones that are true. */
const activeConditions = (s: ServiceInfo) => (s.conditions ?? []).filter((c) => c.status === "True").map((c) => c.type);

/**
 * One square per container, grouped by pod, as OpenLens shows them: green running, amber not ready yet,
 * grey outline waiting, red broken, grey finished; an evicted pod is one dashed square. Click one for its pod.
 */
function Containers({ pods, onPodClick }: { pods: PodInfo[]; onPodClick: (pod: PodInfo) => void }) {
  let shown = 0;
  const total = pods.reduce((n, p) => n + (p.status === "evicted" ? 1 : Math.max(p.containers.filter((c) => !c.init).length, p.total_containers, 1)), 0);
  return (
    <div className="ctr-groups">
      {pods.map((p) => {
        if (shown >= MAX_SQUARES) return null;
        const open = (e: MouseEvent) => {
          e.stopPropagation();
          onPodClick(p);
        };
        if (p.status === "evicted") {
          shown++;
          return <button key={p.name} type="button" className="ctr evicted" title={`${p.name}\nEvicted`} aria-label={`Pod ${p.name}, evicted`} onClick={open} />;
        }
        const main = p.containers.filter((c) => !c.init);
        // not started yet: no container statuses, one waiting square per container in the spec
        const squares = main.length
          ? main.map((c) => ({ key: c.name, tone: containerTone(c), label: `${c.name}: ${c.state}${c.reason ? ` (${c.reason})` : ""}${c.restarts ? `, ${c.restarts} restarts` : ""}` }))
          : Array.from({ length: Math.max(p.total_containers, 1) }, (_, i) => ({ key: String(i), tone: "waiting" as const, label: "not started" }));
        return (
          <span key={p.name} className="ctr-group">
            {squares.map((sq) => {
              if (shown >= MAX_SQUARES) return null;
              shown++;
              return (
                <button
                  key={sq.key}
                  type="button"
                  className={`ctr ${sq.tone}`}
                  title={`${p.name}\n${sq.label}\nImage: ${IMAGE_LABEL[p.image_status]}`}
                  aria-label={`Pod ${p.name}, container ${sq.label}`}
                  onClick={open}
                />
              );
            })}
          </span>
        );
      })}
      {total > MAX_SQUARES && <span className="small faint">+{total - MAX_SQUARES}</span>}
      {pods.length === 0 && <span className="small faint">no pods</span>}
    </div>
  );
}

/**
 * Services as a calm, scannable list, with the columns OpenLens shows for pods: containers, restarts, age and
 * the status in Kubernetes words (Running, Pending, CrashLoopBackOff...). Click a row to see its pods; click a
 * pod or a container square for its details.
 */
export function ServiceList({ services, fleetVersions, fleetDigests, adviceFor, onAdvice, onPodClick, onPodLogs, onlyProblems, checkedAt, sort, dir, onSort, deletePods }: Props) {
  const by = { sort, dir, onSort };
  const [open, setOpen] = useState<Set<string>>(new Set());
  const toggle = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="panel table-wrap" style={{ padding: 0 }}>
      <table className="svc-table">
        <colgroup>
          <col />
          <col style={{ width: 175 }} />
          <col style={{ width: 140 }} />
          <col style={{ width: 75 }} />
          <col style={{ width: "16%" }} />
          <col style={{ width: 85 }} />
          <col style={{ width: 95 }} />
          <col style={{ width: "22%" }} />
        </colgroup>
        <thead>
          <tr>
            <SortTh k="name" label="Service" {...by} />
            <SortTh k="status" label="Status" {...by} title="Problems first" />
            <SortTh k="version" label="Version" {...by} />
            <SortTh k="ready" label="Ready" {...by} />
            <th>Containers</th>
            <SortTh k="restarts" label="Restarts" className="num" {...by} />
            <SortTh k="age" label="Age" {...by} title="Age of its newest pod when the VM was last checked" />
            <th>Notes</th>
          </tr>
        </thead>
        <tbody>
          {services.map((s) => {
            const isOpen = open.has(s.id);
            const usual = fleetVersions[s.id];
            const drift = !!usual && s.version !== usual;
            const mixed = s.pod_versions.length > 1;
            const usualDigest = fleetDigests[s.id];
            const buildDrift = !drift && !!usualDigest && !!s.image_digest && s.image_digest !== usualDigest;
            const advice = adviceFor(s);
            const pods = onlyProblems ? s.pods.filter((p) => p.status !== "healthy") : s.pods;
            const hidden = s.pods.length - pods.length;
            const active = s.pods.filter((p) => p.status !== "evicted");
            const restarts = active.reduce((n, p) => n + p.restarts, 0);
            const newest = newestPod(active);
            const notes = [
              s.status !== "healthy" && s.reason,
              s.evicted_count > 0 && `${s.evicted_count} evicted`,
              drift && `most VMs run ${ver(usual)}`,
              mixed && `pods on ${s.pod_versions.map(ver).join(", ")}`,
              s.condition_note,
              s.suspended && "Suspended: no new runs",
              s.pods_pull_failed > 0 && `image pull failed on ${s.pods_pull_failed} pod(s)`,
              buildDrift && `different image build than most VMs (they have ${shortDigest(usualDigest)})`,
              s.mixed_builds && s.builds_note,
            ].filter((n, i, all): n is string => !!n && all.indexOf(n) === i); // the builds note may also be the reason
            const flagged = drift || mixed || buildDrift || s.mixed_builds || !!s.condition_note || !!s.suspended;
            return (
              <Fragment key={s.id}>
                <tr
                  className={`svc-row ${isOpen ? "open" : ""}`}
                  onClick={() => toggle(s.id)}
                  tabIndex={0}
                  aria-expanded={isOpen}
                  onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), toggle(s.id))}
                >
                  <td>
                    <div className="svc-name">
                      <ChevronRight size={18} className="chev" aria-hidden />
                      <div style={{ minWidth: 0 }}>
                        <strong className="wrap" style={{ display: "block" }}>
                          {s.name}
                        </strong>
                        <span className="svc-sub">
                          {s.namespace} · {s.kind}
                          {s.schedule && <span title="Schedule (cron)"> · {s.schedule}</span>}
                        </span>
                      </div>
                    </div>
                  </td>
                  <td>
                    <WordBadge word={serviceWord(s)} tone={WORD_TONE[serviceWord(s)]} title={s.reason ?? undefined} />
                  </td>
                  <td>
                    <span className={`version-tag ${drift ? "drift" : ""}`} title={[ver(s.version) + (drift ? ` (most VMs run ${ver(usual)})` : ""), ...s.images].join("\n")}>
                      {ver(s.version)}
                    </span>
                  </td>
                  <td className="tabular big-num">{s.desired != null ? `${s.ready}/${s.desired}` : <span className="faint">—</span>}</td>
                  <td>
                    <Containers pods={s.pods} onPodClick={onPodClick} />
                  </td>
                  <td className={`num tabular ${restarts ? "" : "faint"}`}>{active.length ? restarts : "—"}</td>
                  <td
                    className="tabular muted"
                    title={active.length > 1 ? active.map((p) => `${p.name}: ${age(p.created_at, checkedAt)}`).join("\n") : undefined}
                  >
                    {newest ? age(newest.created_at, checkedAt) : <span className="faint">—</span>}
                  </td>
                  <td>
                    {notes.length ? (
                      <span className={`small wrap ${s.status !== "healthy" ? `text-${s.status}` : flagged ? "text-warning" : "muted"}`} style={{ display: "block", fontWeight: 500 }} title={notes.join(" · ")}>
                        {notes.join(" · ")}
                      </span>
                    ) : (
                      !advice && <span className="faint">—</span>
                    )}
                    {advice && <AdviceLink advice={advice} onOpen={() => onAdvice(s, advice)} />}
                  </td>
                </tr>
                {isOpen && (
                  <tr className="svc-pods">
                    <td colSpan={8}>
                      {(s.conditions?.length || s.schedule) && (
                        <div className="svc-facts small">
                          {s.conditions && s.conditions.length > 0 && (
                            <span title={s.conditions.map((c) => `${c.type}: ${c.status}${c.reason ? ` (${c.reason})` : ""}${c.message ? ` - ${c.message}` : ""}`).join("\n")}>
                              <span className="faint">Conditions:</span> {activeConditions(s).join(" · ") || "none true"}
                              {s.condition_note && <span className="text-warning"> · {s.condition_note}</span>}
                            </span>
                          )}
                          {s.schedule && (
                            <span>
                              <span className="faint">Schedule:</span> <span className="mono">{s.schedule}</span>
                              {s.suspended && <span className="text-warning"> · suspended</span>}
                              {" · "}
                              <span className="faint">last run</span> {s.last_schedule ? `${age(s.last_schedule, checkedAt)} ago` : "never"}
                              {" · "}
                              <span className="faint">active jobs</span> {s.active_jobs ?? 0}
                            </span>
                          )}
                        </div>
                      )}
                      <table className="pod-rows">
                        <colgroup>
                          <col />
                          <col style={{ width: "12%" }} />
                          <col style={{ width: 240 }} />
                          <col style={{ width: "22%" }} />
                          <col style={{ width: 90 }} />
                          <col style={{ width: 130 }} />
                          <col style={{ width: 110 }} />
                          <col style={{ width: deletePods ? 92 : 56 }} />
                        </colgroup>
                        <thead>
                          <tr>
                            <th>
                              <span className="pod-cell">Pod</span>
                            </th>
                            <th>Containers</th>
                            <th>Status</th>
                            <th>Reason</th>
                            <th>Restarts</th>
                            <th>Version</th>
                            <th title="How old the pod was when the VM was last checked">Age</th>
                            <th aria-label="Actions" />
                          </tr>
                        </thead>
                        <tbody>
                          {pods.map((p) => {
                            const word = podText(p);
                            const tone = podTone(p);
                            // the reason when it adds to the status word, else what is wrong in the pod's own words
                            const why =
                              p.reason && p.reason !== word && p.reason !== p.phase
                                ? p.reason
                                : p.status !== "healthy" && p.message
                                  ? p.message
                                  : null;
                            return (
                              <tr key={p.name} onClick={() => onPodClick(p)} title="Show pod details">
                                <td>
                                  <span className="pod-cell">
                                    <StatusIcon status={tone} />
                                    <span className="wrap">{p.name}</span>
                                  </span>
                                </td>
                                <td>
                                  <Containers pods={[p]} onPodClick={onPodClick} />
                                </td>
                                <td>
                                  <WordBadge word={word} tone={tone} title={p.message ?? undefined} />
                                </td>
                                <td className="muted" title={p.message ?? p.reason ?? ""}>
                                  <span className="pod-why">{why ?? "—"}</span>
                                </td>
                                <td className="muted tabular">{p.restarts}</td>
                                <td>
                                  <span className={`version-tag ${p.version && p.version !== s.version ? "drift" : ""}`}>{ver(p.version)}</span>
                                </td>
                                <td className="muted tabular" title={p.created_at ? `Created ${clockTime(p.created_at)}` : undefined}>
                                  {age(p.created_at, checkedAt)}
                                </td>
                                <td className="pod-actions">
                                  <button
                                    type="button"
                                    className="btn ghost"
                                    title={`Logs of ${p.name}`}
                                    aria-label={`Logs of pod ${p.name}`}
                                    onClick={(e) => {
                                      e.stopPropagation(); // not the row's click: that opens the pod's details
                                      onPodLogs(p);
                                    }}
                                  >
                                    <ScrollText size={15} aria-hidden />
                                  </button>
                                  {deletePods && (
                                    <button
                                      type="button"
                                      className="btn ghost danger"
                                      title={`Delete pod ${p.name}`}
                                      aria-label={`Delete pod ${p.name}`}
                                      disabled={deletePods.deleting !== null}
                                      onClick={(e) => {
                                        e.stopPropagation(); // not the row's click: that opens the pod's details
                                        deletePods.onDeletePod(p);
                                      }}
                                    >
                                      {deletePods.deleting === `pod:${p.namespace}/${p.name}` ? (
                                        <Loader2 size={15} className="spin" aria-hidden />
                                      ) : (
                                        <Trash2 size={15} aria-hidden />
                                      )}
                                    </button>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                          {pods.length === 0 && (
                            <tr>
                              <td colSpan={8} className="faint">
                                <span className="pod-cell">{s.pods.length ? "No problem pods." : "No pods."}</span>
                              </td>
                            </tr>
                          )}
                          {hidden > 0 && pods.length > 0 && (
                            <tr>
                              <td colSpan={8} className="faint small">
                                <span className="pod-cell">+{hidden} healthy pod(s) hidden</span>
                              </td>
                            </tr>
                          )}
                          {deletePods && s.pods.some((p) => finishedKind(p) !== null) && (
                            <tr className="svc-delete-row">
                              <td colSpan={8}>
                                <span className="pod-cell">
                                  <DeletePods
                                    pods={s.pods}
                                    kinds={deletePods.kinds}
                                    onKinds={deletePods.onKinds}
                                    onDelete={() => deletePods.onDelete(s)}
                                    busy={deletePods.deleting === s.id}
                                    disabled={deletePods.deleting !== null}
                                    scope={`of ${s.name}`}
                                  />
                                  <span className="small faint">Finished pods have already stopped; this removes what is left of them.</span>
                                </span>
                              </td>
                            </tr>
                          )}
                        </tbody>
                      </table>
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
