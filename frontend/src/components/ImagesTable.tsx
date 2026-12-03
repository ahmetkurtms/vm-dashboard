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

/**
 * One short row per service: its version, whether its pods pulled their image, and whether it matches the
 * other VMs. Image references and digests are in the row's tooltip and in the pod panel (click the row),
 * so the table stays readable with hundreds of services.
 */
export function ImagesTable({ services, fleetVersions, fleetDigests, onPodClick }: Props) {
  return (
    <div className="panel table-wrap" style={{ padding: 0 }}>
      <table className="svc-table images-table">
        <colgroup>
          <col />
          <col style={{ width: 200 }} />
          <col style={{ width: 220 }} />
          <col style={{ width: "30%" }} />
        </colgroup>
        <thead>
          <tr>
            <th>Service</th>
            <th>Version</th>
            <th>Pulled</th>
            <th>Same as other VMs</th>
          </tr>
        </thead>
        <tbody>
          {services.map((s) => {
            const active = s.pods.filter((p) => p.status !== "evicted");
            const firstProblem = active.find((p) => p.image_status !== "pulled") ?? active[0];
            const details = [
              ...s.images.map((i) => `Image: ${i}`),
              ...s.image_digests.map((d) => `Pulled: ${d}`),
              firstProblem ? "Click to open one of its pods" : "",
            ].filter(Boolean).join("\n");
            return (
              <tr
                key={s.id}
                className={`${firstProblem ? "svc-row" : ""} ${s.not_running ? "idle" : ""}`}
                onClick={firstProblem ? () => onPodClick(firstProblem) : undefined}
                title={details}
              >
                <td>
                  <strong className="wrap">{s.name}</strong>
                  <span className="svc-sub"> · {s.namespace}</span>
                </td>
                <td>
                  <span className="version-tag">{ver(s.version)}</span>
                  {s.pod_versions.length > 1 && (
                    <div className="small text-warning">pods on {s.pod_versions.map(ver).join(", ")}</div>
                  )}
                  {s.mixed_builds && (
                    <div className="small text-warning" title={buildsByPod(s)}>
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

/** Images are pulled per container, so this counts containers (not pods) of the service's running pods. */
function PulledCell({ service: s, active }: { service: ServiceInfo; active: number }) {
  if (active === 0) return <span className="faint small">{s.not_running ? "nothing running" : "no pods"}</span>;
  const containers = s.pods.filter((p) => p.status !== "evicted").flatMap((p) => p.containers.filter((c) => !c.init));
  if (containers.length === 0) return <Cell status="pending">not started</Cell>;
  const n = containers.length;
  const count = (st: string) => containers.filter((c) => c.image_status === st).length;
  const word = (k: number) => (k === 1 ? "container" : "containers");
  const failed = count("failed");
  if (failed > 0) return <Cell status="unhealthy">failed on {failed} of {n} {word(n)}</Cell>;
  const pulled = count("pulled");
  if (pulled === n) return <Cell status="healthy">{n === 1 ? "1 container" : `all ${n} containers`}</Cell>;
  const mismatch = count("mismatch");
  if (mismatch > 0) return <Cell status="warning">{mismatch} {word(mismatch)} run another tag</Cell>;
  return (
    <Cell status="pending">
      {pulled}/{n} {word(n)}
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
