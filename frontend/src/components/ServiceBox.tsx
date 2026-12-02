import { IMAGE_LABEL, STATUS_ICON, STATUS_LABEL, shortDigest, ver } from "../format";
import type { PodInfo, Recommendation, ServiceInfo } from "../types";
import { showRecommendation } from "./Recommendations";
import { StatusBadge } from "./StatusBadge";

function PodChip({ pod, serviceVersion, onClick }: { pod: PodInfo; serviceVersion: string | null; onClick: () => void }) {
  const label = pod.status === "healthy" ? pod.reason ?? "Running" : pod.reason ?? STATUS_LABEL[pod.status];
  const otherVersion = pod.version && pod.version !== serviceVersion ? pod.version : null;
  return (
    <button
      className={`pod-chip s-${pod.status}`}
      onClick={onClick}
      title={`${pod.name}\n${STATUS_LABEL[pod.status]}: ${label}${pod.message ? `\n${pod.message}` : ""}\nVersion: ${ver(pod.version)}\nImage: ${IMAGE_LABEL[pod.image_status]} ${pod.image_digest ?? ""}`}
    >
      <span className="pod-icon" aria-hidden>
        {STATUS_ICON[pod.status]}
      </span>
      <span className="pod-text">
        <span className="pod-name">{shortPodName(pod.name)}</span>
        <span className="pod-meta">
          {label}
          {pod.restarts > 0 && ` · ↻${pod.restarts}`}
          {otherVersion && <span className="pod-version"> · {ver(otherVersion)}</span>}
        </span>
      </span>
    </button>
  );
}

/** "web-7d9f8c6b5-x2k4p" -> "…x2k4p" keeps chips short; the full name is in the tooltip and drawer. */
function shortPodName(name: string): string {
  const parts = name.split("-");
  return parts.length > 2 ? `…${parts.slice(-2).join("-")}` : name;
}

interface Props {
  service: ServiceInfo;
  usualVersion?: string; // version most VMs run for this service
  usualDigest?: string; // image digest most VMs on that version pulled
  advice?: Recommendation; // the recommendation that covers this service, if any
  onPodClick: (pod: PodInfo) => void;
  onlyProblems: boolean;
}

export function ServiceBox({ service, usualVersion, usualDigest, advice, onPodClick, onlyProblems }: Props) {
  const pods = onlyProblems ? service.pods.filter((p) => p.status !== "healthy") : service.pods;
  const hidden = service.pods.length - pods.length;
  const mixed = service.pod_versions.length > 1;
  const drift = usualVersion && service.version !== usualVersion;
  const buildDrift = !drift && usualDigest && service.image_digest && service.image_digest !== usualDigest;
  const active = service.pods.filter((p) => p.status !== "evicted").length;
  return (
    <article className={`card service-box border-${service.status}`}>
      <header className="card-head">
        <div className="card-title-wrap">
          <div className="muted small">
            {service.namespace} · {service.kind}
          </div>
          <h3 className="card-title" title={service.name}>
            {service.name}
          </h3>
          <span className={`version-tag ${drift ? "drift" : ""}`} title={service.images.join("\n")}>
            {ver(service.version)}
          </span>
        </div>
        <div className="service-right">
          <StatusBadge status={service.status} size="sm" />
          {advice && (
            <button className="advice-link small" onClick={() => showRecommendation(advice.key)} title={advice.title}>
              💡 What to do
            </button>
          )}
          {service.desired != null && (
            <span className="replicas" title="ready / desired replicas">
              {service.ready}/{service.desired} ready
            </span>
          )}
        </div>
      </header>
      <div className="image-line small" title={[...service.images, ...service.image_digests].join("\n")}>
        {active === 0 ? (
          <span className="muted">Image: no running pods</span>
        ) : service.pods_pull_failed > 0 ? (
          <span className="text-unhealthy">✕ Image pull failed on {service.pods_pull_failed} pod(s)</span>
        ) : service.pods_pulled === active ? (
          <span className="text-healthy">✓ Image pulled</span>
        ) : (
          <span className="muted">… Image pulled on {service.pods_pulled}/{active} pods</span>
        )}
        {service.image_digest && <span className="mono muted"> {shortDigest(service.image_digest)}</span>}
      </div>
      {(drift || mixed || buildDrift || service.mixed_builds) && (
        <div className="version-notes small">
          {drift && (
            <div>
              <span aria-hidden>≠</span> Most VMs run <strong>{ver(usualVersion)}</strong>
            </div>
          )}
          {mixed && (
            <div>
              <span aria-hidden>!</span> Pods on different versions: {service.pod_versions.map(ver).join(", ")}
            </div>
          )}
          {buildDrift && (
            <div title={`This VM: ${service.image_digest}\nMost VMs: ${usualDigest}`}>
              <span aria-hidden>≠</span> Same version as most VMs, but a different image build (most have{" "}
              <span className="mono">{shortDigest(usualDigest)}</span>)
            </div>
          )}
          {service.mixed_builds && (
            <div title={service.image_digests.join("\n")}>
              <span aria-hidden>!</span> Pods on the same version run {service.image_digests.length} different image builds
            </div>
          )}
        </div>
      )}
      {(service.reason || service.evicted_count > 0) && (
        <div className="service-notes">
          {service.reason && service.status !== "healthy" && (
            <span className={`reason text-${service.status}`}>{service.reason}</span>
          )}
          {service.evicted_count > 0 && (
            <StatusBadge status="evicted" size="sm" label={`${service.evicted_count} evicted`} />
          )}
        </div>
      )}
      <div className="pods">
        {pods.map((p) => (
          <PodChip key={p.name} pod={p} serviceVersion={service.version} onClick={() => onPodClick(p)} />
        ))}
        {service.pods.length === 0 && <span className="muted small">No pods</span>}
        {hidden > 0 && <span className="muted small">+{hidden} healthy pod(s) hidden</span>}
      </div>
    </article>
  );
}
