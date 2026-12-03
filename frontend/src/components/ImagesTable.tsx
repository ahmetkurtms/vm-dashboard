import type { ReactNode } from "react";
import { buildsByPod, shortDigest, ver } from "../format";
import type { PodInfo, ServiceInfo, Status } from "../types";
import { StatusIcon } from "./StatusBadge";

interface Props {
  services: ServiceInfo[];
  fleetVersions: Record<string, string>;
  fleetDigests: Record<string, string>;
  onPodClick: (pod: PodInfo) => void;
}

/** One row per service: which image it should run, which build the VM pulled, and whether that matches the fleet. */
/** Lets a long image reference break after "/", ":" or "@" instead of in the middle of a word. */
function breakable(text: string): ReactNode[] {
  return text.split(/(?<=[/:@])/).flatMap((part, i) => (i ? [<wbr key={i} />, part] : [part]));
}

export function ImagesTable({ services, fleetVersions, fleetDigests, onPodClick }: Props) {
  return (
    <div className="panel table-wrap" style={{ padding: 0 }}>
      <table className="svc-table images-table">
        <colgroup>
          <col style={{ width: "18%" }} />
          <col style={{ width: 170 }} />
          <col />
          <col style={{ width: 210 }} />
          <col style={{ width: 200 }} />
          <col style={{ width: "20%" }} />
        </colgroup>
        <thead>
          <tr>
            <th>Service</th>
            <th>Version</th>
            <th>Image</th>
            <th>Digest pulled here</th>
            <th>Pulled</th>
            <th>Same as other VMs</th>
          </tr>
        </thead>
        <tbody>
          {services.map((s) => {
            const active = s.pods.filter((p) => p.status !== "evicted");
            const firstProblem = active.find((p) => p.image_status !== "pulled") ?? active[0];
            return (
              <tr
                key={s.id}
                className={firstProblem ? "svc-row" : undefined}
                onClick={firstProblem ? () => onPodClick(firstProblem) : undefined}
                title={firstProblem ? "Open a pod of this service" : undefined}
              >
                <td>
                  <strong className="wrap" style={{ display: "block" }}>
                    {s.name}
                  </strong>
                  <span className="svc-sub">{s.namespace}</span>
                </td>
                <td>
                  <span className="version-tag">{ver(s.version)}</span>
                  {s.pod_versions.length > 1 && (
                    <div className="small text-warning">pods on {s.pod_versions.map(ver).join(", ")}</div>
                  )}
                </td>
                <td className="small muted">
                  {s.images.length ? s.images.map((i) => <div key={i}>{breakable(i)}</div>) : "—"}
                </td>
                <td className="small" title={s.image_digests.join("\n")}>
                  {s.image_digests.length === 0 ? (
                    <span className="faint">not pulled</span>
                  ) : (
                    s.image_digests.map((d) => <div key={d}>{shortDigest(d)}</div>)
                  )}
                  {s.mixed_builds && (
                    <div className="text-warning" title={buildsByPod(s)}>
                      same tag, {s.image_digests.length} different images
                    </div>
                  )}
                </td>
                <td>
                  <PulledCell service={s} active={active.length} />
                </td>
                <td>
                  <FleetCell service={s} usualVersion={fleetVersions[s.id]} usualDigest={fleetDigests[s.id]} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Cell({ status, children, title }: { status: Status; children: ReactNode; title?: string }) {
  return (
    <span className={`image-status small ${status === "healthy" ? "muted" : `text-${status}`}`} title={title}>
      <StatusIcon status={status} size={15} />
      <span>{children}</span>
    </span>
  );
}

function PulledCell({ service: s, active }: { service: ServiceInfo; active: number }) {
  if (active === 0) return <span className="faint small">no pods</span>;
  if (s.pods_pull_failed > 0)
    return (
      <Cell status="unhealthy">
        failed on {s.pods_pull_failed} of {active} pod{active === 1 ? "" : "s"}
      </Cell>
    );
  if (s.pods_pulled === active) return <Cell status="healthy">{active === 1 ? "1 pod" : `all ${active} pods`}</Cell>;
  const mismatch = s.pods.filter((p) => p.image_status === "mismatch").length;
  if (mismatch > 0) return <Cell status="warning">{mismatch} pod(s) run another tag</Cell>;
  return (
    <Cell status="pending">
      {s.pods_pulled}/{active} pods
    </Cell>
  );
}

function FleetCell({ service: s, usualVersion, usualDigest }: { service: ServiceInfo; usualVersion?: string; usualDigest?: string }) {
  if (!usualVersion) return <span className="faint">—</span>;
  if (s.version !== usualVersion) return <Cell status="warning">different version (most run {ver(usualVersion)})</Cell>;
  if (usualDigest && s.image_digest && s.image_digest !== usualDigest)
    return (
      <Cell status="warning" title={`This VM: ${s.image_digest}\nMost VMs: ${usualDigest}`}>
        different build (most have {shortDigest(usualDigest)})
      </Cell>
    );
  return <Cell status="healthy">same {usualDigest ? "build" : "version"}</Cell>;
}
