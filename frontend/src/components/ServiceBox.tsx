import { Lightbulb } from "lucide-react";
import { IMAGE_LABEL, STATUS_LABEL, shortDigest, ver } from "../format";
import type { PodInfo, Recommendation, ServiceInfo } from "../types";
import { showRecommendation } from "./Recommendations";
import { StatusBadge, StatusIcon } from "./StatusBadge";

/** One compact, full-width row per pod: icon, short name, state on the right. */
function PodRow({ pod, serviceVersion, onClick }: { pod: PodInfo; serviceVersion: string | null; onClick: () => void }) {
  const label = pod.status === "healthy" ? pod.reason ?? "Running" : pod.reason ?? STATUS_LABEL[pod.status];
  const otherVersion = pod.version && pod.version !== serviceVersion ? pod.version : null;
  return (
    <li>
      <button
        type="button"
        className={`pod-row s-${pod.status}`}
        onClick={onClick}
        title={[pod.name, `${STATUS_LABEL[pod.status]}: ${label}`, pod.message, `Version: ${ver(pod.version)}`, `Image: ${IMAGE_LABEL[pod.image_status]} ${pod.image_digest ?? ""}`].filter(Boolean).join("\n")}
      >
        <StatusIcon status={pod.status} />
        <span className="pod-name ellipsis">{shortPodName(pod.name)}</span>
        {otherVersion && <span className="pod-version">{ver(otherVersion)}</span>}
        {pod.restarts > 0 && <span className="pod-restarts">↻ {pod.restarts}</span>}
        <span className={`pod-state ${pod.status === "healthy" ? "" : `text-${pod.status}`}`}>{label}</span>
      </button>
    </li>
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
  return (
    <article className={`card service-box s-${service.status} ${service.status !== "healthy" ? "has-problem" : ""}`}>
      <header className="card-head">
        <div className="card-title-wrap">
          <h3 className="card-title" title={service.name}>
            {service.name}
          </h3>
          <div className="vm-version" style={{ marginTop: 3 }}>
            <span className={`version-tag ${drift ? "drift" : ""}`} title={service.images.join("\n")}>
              {ver(service.version)}
            </span>
            <span className="service-meta">
              {service.namespace} · {service.kind}
            </span>
          </div>
        </div>
        <div className="service-right">
          <StatusBadge status={service.status} />
          {advice && <AdviceLink advice={advice} />}
          {service.desired != null && (
            <span className="replicas" title="ready / desired replicas">
              {service.ready}/{service.desired} ready
            </span>
          )}
        </div>
      </header>
      <ImageLine service={service} />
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
      <ul className="pod-list">
        {pods.map((p) => (
          <PodRow key={p.name} pod={p} serviceVersion={service.version} onClick={() => onPodClick(p)} />
        ))}
        {service.pods.length === 0 && <li className="pod-list-note">No pods</li>}
        {hidden > 0 && <li className="pod-list-note">+{hidden} healthy pod(s) hidden</li>}
      </ul>
    </article>
  );
}

/** "What to do" link that opens the matching item in the Recommended actions panel. */
export function AdviceLink({ advice }: { advice: Recommendation }) {
  return (
    <button
      type="button"
      className="btn link small advice-link"
      onClick={(e) => {
        e.stopPropagation();
        showRecommendation(advice.key);
      }}
      title={advice.title}
    >
      <Lightbulb size={15} aria-hidden /> What to do
    </button>
  );
}

/** Whether this VM pulled the service's image, and the digest it pulled. */
export function ImageLine({ service }: { service: ServiceInfo }) {
  const active = service.pods.filter((p) => p.status !== "evicted").length;
  return (
    <div className="image-line" title={[...service.images, ...service.image_digests].join("\n")}>
      {active === 0 ? (
        <span className="faint">Image: no running pods</span>
      ) : service.pods_pull_failed > 0 ? (
        <span className="text-unhealthy">
          <StatusIcon status="unhealthy" size={15} /> Image pull failed on {service.pods_pull_failed} pod(s)
        </span>
      ) : service.pods_pulled === active ? (
        <span className="muted">
          <StatusIcon status="healthy" size={15} /> Image pulled
        </span>
      ) : (
        <span className="muted">
          <StatusIcon status="pending" size={15} /> Image pulled on {service.pods_pulled}/{active} pods
        </span>
      )}
      {service.image_digest && <span className="faint">{shortDigest(service.image_digest)}</span>}
    </div>
  );
}
