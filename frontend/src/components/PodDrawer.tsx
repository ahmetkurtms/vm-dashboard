import { useEffect } from "react";
import { IMAGE_ICON, IMAGE_LABEL, IMAGE_TONE, age, bytes, clockTime, cores, ver } from "../format";
import type { PodInfo, Recommendation, ServiceInfo } from "../types";
import { SEVERITY_ICON, Steps } from "./Recommendations";
import { StatusBadge } from "./StatusBadge";

interface Props {
  pod: PodInfo;
  service: ServiceInfo | undefined;
  recommendations: Recommendation[];
  onClose: () => void;
}

export function PodDrawer({ pod, service, recommendations, onClose }: Props) {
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
            ✕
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

        {recommendations.map((r) => (
          <details className={`rec sev-${r.severity}`} key={r.key}>
            <summary>
              <span className={`sev-icon sev-${r.severity}`} aria-hidden>
                {SEVERITY_ICON[r.severity]}
              </span>
              <span className="rec-title">💡 What to do: {r.title}</span>
            </summary>
            <div className="rec-body">
              {r.why.length > 0 && (
                <div>
                  <div className="rec-label">Why</div>
                  <ul className="rec-why">
                    {r.why.map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}
              <div>
                <div className="rec-label">What to do</div>
                <Steps steps={r.steps} />
              </div>
            </div>
          </details>
        ))}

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
            <dd className={`text-${IMAGE_TONE[c.image_status]}`}>
              {IMAGE_ICON[c.image_status]} {IMAGE_LABEL[c.image_status]}
              {c.image_status !== "pulled" && c.state === "waiting" && c.reason ? ` (${c.reason})` : ""}
            </dd>
            <dt>Pull policy</dt>
            <dd>{c.pull_policy ?? "–"}</dd>
          </dl>
        ))}
        {service && pod.image_digest && service.image_digest && pod.image_digest !== service.image_digest && (
          <p className="message box-warning small">
            This pod runs a different image build than most pods of {service.name} ({service.image_digest}).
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
                <td>{c.ready ? "✓ yes" : "✕ no"}</td>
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
