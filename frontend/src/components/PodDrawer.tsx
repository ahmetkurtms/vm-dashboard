import { Check, Minus, X } from "lucide-react";
import { useEffect } from "react";
import { age, bytes, clockTime, cores, ver } from "../format";
import type { PodInfo, ServiceInfo } from "../types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  pod: PodInfo;
  service: ServiceInfo | undefined;
  onClose: () => void;
}

export function PodDrawer({ pod, service, onClose }: Props) {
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
          <StatusBadge status={pod.status} size="lg" />
          {pod.reason && <strong>{pod.reason}</strong>}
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
          <dt>Image</dt>
          <dd className="mono small">{pod.images.join(", ") || "–"}</dd>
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
            {age(pod.created_at)} (created {clockTime(pod.created_at)})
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
