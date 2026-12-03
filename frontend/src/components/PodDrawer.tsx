import { Check, Minus, X } from "lucide-react";
import { useEffect } from "react";
import { IMAGE_LABEL, IMAGE_TONE, age, bytes, clockTime, cores, podWord, shortDigest, ver, WORD_TONE } from "../format";
import type { PodInfo, ServiceInfo } from "../types";
import { AdviceSection, type PodAdvice } from "./Recommendations";
import { StatusBadge, StatusIcon } from "./StatusBadge";

interface Props {
  pod: PodInfo;
  service: ServiceInfo | undefined;
  advice: PodAdvice[]; // root cause, the pod's own advice, then its service's
  adviceError?: string | null; // recommendations.yaml could not be read
  checkedAt: string | null; // the VM's last check: the age is measured then
  onClose: () => void;
}

export function PodDrawer({ pod, service, advice, adviceError, checkedAt, onClose }: Props) {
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
          <button className="btn ghost" onClick={onClose} aria-label="Close">
            <X size={18} aria-hidden />
          </button>
        </header>

        <div className="drawer-status">
          {/* the same words as the service list: Running, Pending, CrashLoopBackOff... (colour = how bad) */}
          <StatusBadge status={WORD_TONE[podWord(pod)]} size="lg" label={podWord(pod)} />
          {pod.reason && pod.reason !== podWord(pod) && pod.reason !== pod.phase && <span className="muted">{pod.reason}</span>}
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
        {service && pod.image_digest && service.image_digest && pod.image_digest !== service.image_digest && (
          <p className="message box-warning small">
            This pod runs a different image than most pods of {service.name}, though they have the same tag. This pod
            has <span className="mono">{shortDigest(pod.image_digest)}</span>, the others{" "}
            <span className="mono">{shortDigest(service.image_digest)}</span>. The tag was probably pushed again with
            new content after some pods had started.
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

        <p className="muted small hint">
          To inspect further: <code>kubectl -n {pod.namespace} describe pod {pod.name}</code>
        </p>
      </aside>
    </div>
  );
}
