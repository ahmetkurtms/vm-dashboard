import { ChevronRight } from "lucide-react";
import { Fragment, useState } from "react";
import { age, clockTime, IMAGE_LABEL, shortDigest, STATUS_LABEL, ver } from "../format";
import type { PodInfo, Recommendation, ServiceInfo } from "../types";
import { AdviceLink } from "./Recommendations";
import { StatusBadge, StatusIcon } from "./StatusBadge";

interface Props {
  services: ServiceInfo[];
  fleetVersions: Record<string, string>; // service id -> version most VMs run
  fleetDigests: Record<string, string>; // service id -> image digest most VMs on that version pulled
  adviceFor: (s: ServiceInfo) => Recommendation | undefined;
  onAdvice: (s: ServiceInfo, advice: Recommendation) => void; // opens the side panel with that advice
  onPodClick: (pod: PodInfo) => void;
  onlyProblems: boolean;
  checkedAt: string | null; // the VM's last check: pod ages are measured then
}

const MAX_DOTS = 24;

/**
 * Services as a calm, scannable list: one row per service, its pods as small status squares.
 * Click a row to see its pods; click a pod (square or row) for its details.
 */
export function ServiceList({ services, fleetVersions, fleetDigests, adviceFor, onAdvice, onPodClick, onlyProblems, checkedAt }: Props) {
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
          <col style={{ width: 160 }} />
          <col style={{ width: 170 }} />
          <col style={{ width: 100 }} />
          <col style={{ width: "22%" }} />
          <col style={{ width: "24%" }} />
        </colgroup>
        <thead>
          <tr>
            <th>Service</th>
            <th>Status</th>
            <th>Version</th>
            <th>Ready</th>
            <th>Pods</th>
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
            const notes = [
              s.status !== "healthy" && s.reason,
              s.evicted_count > 0 && `${s.evicted_count} evicted`,
              drift && `most VMs run ${ver(usual)}`,
              mixed && `pods on ${s.pod_versions.map(ver).join(", ")}`,
              s.pods_pull_failed > 0 && `image pull failed on ${s.pods_pull_failed} pod(s)`,
              buildDrift && `different image build than most VMs (they have ${shortDigest(usualDigest)})`,
              s.mixed_builds && `${s.image_digests.length} image builds on one version`,
            ].filter(Boolean) as string[];
            const flagged = drift || mixed || buildDrift || s.mixed_builds;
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
                        <strong className="ellipsis" style={{ display: "block" }} title={s.name}>
                          {s.name}
                        </strong>
                        <span className="svc-sub">
                          {s.namespace} · {s.kind}
                        </span>
                      </div>
                    </div>
                  </td>
                  <td>
                    <StatusBadge status={s.status} />
                  </td>
                  <td>
                    <span className={`version-tag ${drift ? "drift" : ""}`} title={[ver(s.version) + (drift ? ` (most VMs run ${ver(usual)})` : ""), ...s.images].join("\n")}>
                      {ver(s.version)}
                    </span>
                  </td>
                  <td className="tabular big-num">{s.desired != null ? `${s.ready}/${s.desired}` : <span className="faint">—</span>}</td>
                  <td>
                    <div className="pod-dots">
                      {s.pods.slice(0, MAX_DOTS).map((p) => (
                        <button
                          key={p.name}
                          type="button"
                          className={`pod-dot s-${p.status}`}
                          title={`${p.name}\n${STATUS_LABEL[p.status]}: ${p.reason ?? ""}\nImage: ${IMAGE_LABEL[p.image_status]}`}
                          aria-label={`Pod ${p.name}, ${STATUS_LABEL[p.status]}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            onPodClick(p);
                          }}
                        />
                      ))}
                      {s.pods.length > MAX_DOTS && <span className="small faint">+{s.pods.length - MAX_DOTS}</span>}
                      {s.pods.length === 0 && <span className="small faint">no pods</span>}
                    </div>
                  </td>
                  <td>
                    {notes.length ? (
                      <span className={`small ellipsis ${s.status !== "healthy" ? `text-${s.status}` : flagged ? "text-warning" : "muted"}`} style={{ display: "block", fontWeight: 600 }} title={notes.join(" · ")}>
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
                    <td colSpan={6}>
                      <table className="pod-rows">
                        <colgroup>
                          <col />
                          <col style={{ width: 140 }} />
                          <col style={{ width: "26%" }} />
                          <col style={{ width: 110 }} />
                          <col style={{ width: 130 }} />
                          <col style={{ width: 120 }} />
                        </colgroup>
                        <thead>
                          <tr>
                            <th>
                              <span className="pod-cell">Pod</span>
                            </th>
                            <th>Status</th>
                            <th>Reason</th>
                            <th>Restarts</th>
                            <th>Version</th>
                            <th title="How old the pod was when the VM was last checked">Age</th>
                          </tr>
                        </thead>
                        <tbody>
                          {pods.map((p) => (
                            <tr key={p.name} onClick={() => onPodClick(p)} title="Show pod details">
                              <td>
                                <span className="pod-cell">
                                  <StatusIcon status={p.status} />
                                  <span className="ellipsis" title={p.name}>{p.name}</span>
                                </span>
                              </td>
                              <td className={`text-${p.status}`} style={{ fontWeight: 600 }}>
                                {STATUS_LABEL[p.status]}
                              </td>
                              <td className="muted" title={p.message ?? p.reason ?? ""}>
                                {p.reason ?? "—"}
                              </td>
                              <td className="muted tabular">{p.restarts > 0 ? `${p.restarts} restart${p.restarts > 1 ? "s" : ""}` : "no restarts"}</td>
                              <td>
                                <span className={`version-tag ${p.version && p.version !== s.version ? "drift" : ""}`}>{ver(p.version)}</span>
                              </td>
                              <td className="muted tabular" title={p.created_at ? `Created ${clockTime(p.created_at)}` : undefined}>
                                {age(p.created_at, checkedAt)}
                              </td>
                            </tr>
                          ))}
                          {pods.length === 0 && (
                            <tr>
                              <td colSpan={6} className="faint">
                                <span className="pod-cell">{s.pods.length ? "No problem pods." : "No pods."}</span>
                              </td>
                            </tr>
                          )}
                          {hidden > 0 && pods.length > 0 && (
                            <tr>
                              <td colSpan={6} className="faint small">
                                <span className="pod-cell">+{hidden} healthy pod(s) hidden</span>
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
