import { Check, Minus, ScrollText, X } from "lucide-react";
import { useEffect } from "react";
import { IMAGE_LABEL, IMAGE_TONE, age, bytes, clockTime, cores, podText, podTone, shortDigest, ver } from "../format";
import type { KubeEvent, PodInfo, ServiceInfo } from "../types";
import { EventsList } from "./Lists";
import { AdviceSection, type PodAdvice } from "./Recommendations";
import { StatusBadge, StatusIcon } from "./StatusBadge";

interface Props {
  pod: PodInfo;
  service: ServiceInfo | undefined;
  advice: PodAdvice[]; // root cause, the pod's own advice, then its service's
  adviceError?: string | null; // recommendations.yaml could not be read
  checkedAt: string | null; // the VM's last check: the age is measured then
  events: KubeEvent[]; // the VM's events: the panel lists this pod's
  onClose: () => void;
  onLogs: () => void; // opens the pod's logs (and closes this panel)
}

/** Conditions in the order the kubelet goes through them. */
const CONDITION_ORDER = ["PodScheduled", "PodReadyToStartContainers", "Initialized", "ContainersReady", "Ready"];

export function PodDrawer({ pod, service, advice, adviceError, checkedAt, events, onClose, onLogs }: Props) {
  const podEvents = events.filter((e) => e.object_kind === "Pod" && e.object_name === pod.name && e.namespace === pod.namespace);
  const conditions = [...(pod.conditions ?? [])].sort(
    (a, b) => (CONDITION_ORDER.indexOf(a.type) + 1 || 99) - (CONDITION_ORDER.indexOf(b.type) + 1 || 99),
  );
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" role="dialog" aria-label={`Pod ${pod.name}`} onClick={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <div className="muted small">
              {pod.namespace}
              {service ? ` · ${service.kind} ${service.name}` : ""}
            </div>
            <h2 className="drawer-title">{pod.name}</h2>
          </div>
          <div className="toolbar">
            <button type="button" className="btn small-btn" onClick={onLogs} title="Open this pod's logs at the bottom of the page">
              <ScrollText size={15} aria-hidden /> Logs
            </button>
            <button className="btn ghost" onClick={onClose} aria-label="Close">
              <X size={18} aria-hidden />
            </button>
          </div>
        </header>

        <div className="drawer-status">
          {/* the word kubectl shows: Running, CrashLoopBackOff, Init:0/1... (colour = how bad) */}
          <StatusBadge status={podTone(pod)} size="lg" label={podText(pod)} />
          {pod.reason && pod.reason !== podText(pod) && pod.reason !== pod.phase && <span className="muted">{pod.reason}</span>}
        </div>
        {pod.message && <p className={`message box-${pod.status}`}>{pod.message}</p>}

        <dl className="facts">
          <dt>Version</dt>
          <dd>
            {ver(pod.version)}
            {service && service.version && pod.version !== service.version && (
              <span className="text-warning"> (service is on {ver(service.version)})</span>
            )}
          </dd>
          <dt>Phase</dt>
          <dd>{pod.phase ?? "–"}</dd>
          <dt>Node (VM)</dt>
          <dd>{pod.node ?? "not scheduled"}</dd>
          <dt>Ready</dt>
          <dd>
            {pod.ready_containers}/{pod.total_containers} containers
          </dd>
          <dt>Restarts</dt>
          <dd>{pod.restarts}</dd>
          {pod.qos_class && (
            <>
              <dt title="Quality of Service: which pods the node evicts first when it runs short (BestEffort, then Burstable, then Guaranteed)">QoS class</dt>
              <dd>{pod.qos_class}</dd>
            </>
          )}
          <dt>Age</dt>
          <dd>
            {age(pod.created_at, checkedAt)} (created {clockTime(pod.created_at)})
          </dd>
          {pod.cpu_millicores != null && (
            <>
              <dt>Usage</dt>
              <dd>
                {cores(pod.cpu_millicores)} CPU · {bytes(pod.memory_bytes)} memory
              </dd>
            </>
          )}
        </dl>

        <AdviceSection items={advice} error={adviceError} />

        <h3 className="section-title">Image</h3>
        {pod.containers.filter((c) => !c.init).map((c) => (
          <dl className="facts image-facts" key={c.name}>
            <dt>Container</dt>
            <dd>{c.name}</dd>
            <dt>Image</dt>
            <dd className="mono small">{c.image ?? "–"}</dd>
            {c.running_image && c.running_image !== c.image && (
              <>
                <dt>VM runs</dt>
                <dd className="mono small">{c.running_image}</dd>
              </>
            )}
            <dt>Digest</dt>
            <dd className="mono small">{c.image_digest ?? <span className="muted">none (image not pulled)</span>}</dd>
            <dt>Pulled</dt>
            <dd className={`image-status text-${IMAGE_TONE[c.image_status]}`}>
              <StatusIcon status={IMAGE_TONE[c.image_status]} size={15} /> {IMAGE_LABEL[c.image_status]}
              {c.image_status !== "pulled" && c.state === "waiting" && c.reason ? ` (${c.reason})` : ""}
            </dd>
            <dt>Pull policy</dt>
            <dd>{c.pull_policy ?? "–"}</dd>
          </dl>
        ))}
        {/* only against pods with the same image and tag (never across different programs or versions) */}
        {service && pod.odd_build && pod.image_digest && (
          <p className="message box-warning small">
            This pod runs a different build than the other pods of {service.name}, though they have the same image and
            tag. This pod has <span className="mono">{shortDigest(pod.image_digest)}</span>
            {service.image_digest && service.image_digest !== pod.image_digest && (
              <>
                , the others <span className="mono">{shortDigest(service.image_digest)}</span>
              </>
            )}
            . The tag was probably pushed again with new content after some pods had started.
          </p>
        )}
        {pod.containers.filter((c) => !c.init).length === 0 && (
          <dl className="facts image-facts">
            <dt>Image</dt>
            <dd className="mono small">{pod.images.join(", ") || "–"}</dd>
            <dt>Pulled</dt>
            <dd className="muted">No container status ({pod.status === "evicted" ? "pod was evicted" : "not started"})</dd>
          </dl>
        )}

        <h3 className="section-title">Containers</h3>
        <table className="table">
          <thead>
            <tr>
              <th>Name</th>
              <th>State</th>
              <th>Ready</th>
              <th>Restarts</th>
              <th>Last exit</th>
            </tr>
          </thead>
          <tbody>
            {pod.containers.map((c) => (
              <tr key={`${c.init}-${c.name}`}>
                <td>
                  {c.name}
                  {c.init && <span className="kind-tag">init</span>}
                </td>
                <td title={c.message ?? ""}>
                  {c.state}
                  {c.reason ? ` (${c.reason})` : ""}
                </td>
                <td>{c.ready ? <span className="text-healthy"><Check size={13} aria-hidden /> yes</span> : <span className="text-unhealthy"><Minus size={13} aria-hidden /> no</span>}</td>
                <td className="num">{c.restarts}</td>
                <td>{c.last_termination_reason ?? "–"}</td>
              </tr>
            ))}
            {pod.containers.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  No container status (pod {pod.status === "evicted" ? "was evicted" : "has not started"})
                </td>
              </tr>
            )}
          </tbody>
        </table>

        {conditions.length > 0 && (
          <>
            <h3 className="section-title">Conditions</h3>
            <table className="table">
              <tbody>
                {conditions.map((c) => (
                  <tr key={c.type} title={c.message ?? ""}>
                    <td>{c.type}</td>
                    <td>
                      {c.status === "True" ? (
                        <span className="text-healthy"><Check size={13} aria-hidden /> True</span>
                      ) : (
                        <span className={c.status === "False" ? "text-warning" : "muted"}><Minus size={13} aria-hidden /> {c.status}</span>
                      )}
                    </td>
                    <td className="muted small">{[c.reason, c.message].filter(Boolean).join(": ") || ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}

        <h3 className="section-title">Events</h3>
        <EventsList events={podEvents} empty="No events for this pod. Kubernetes keeps events for about an hour." checkedAt={checkedAt} />

        <p className="muted small hint">
          To inspect further: <code>kubectl -n {pod.namespace} describe pod {pod.name}</code>
        </p>
      </aside>
    </div>
  );
}
