import { shortDigest, ver } from "../format";
import type { PodInfo, ServiceInfo } from "../types";

interface Props {
  services: ServiceInfo[];
  fleetVersions: Record<string, string>;
  fleetDigests: Record<string, string>;
  onPodClick: (pod: PodInfo) => void;
}

/** One row per service: which image it should run, which build the VM pulled, and whether that matches the fleet. */
export function ImagesTable({ services, fleetVersions, fleetDigests, onPodClick }: Props) {
  return (
    <div className="panel table-wrap">
      <table className="table images-table">
        <thead>
          <tr>
            <th>Service</th>
            <th>Version</th>
            <th>Image</th>
            <th>Digest pulled on this VM</th>
            <th>Pulled</th>
            <th>Same as other VMs</th>
          </tr>
        </thead>
        <tbody>
          {services.map((s) => {
            const active = s.pods.filter((p) => p.status !== "evicted");
            const firstProblem = active.find((p) => p.image_status !== "pulled") ?? active[0];
            return (
              <tr key={s.id}>
                <td>
                  <div className="muted small">{s.namespace}</div>
                  {firstProblem ? (
                    <button className="link-btn" onClick={() => onPodClick(firstProblem)} title="Open a pod of this service">
                      {s.name}
                    </button>
                  ) : (
                    s.name
                  )}
                </td>
                <td>
                  <span className="version-tag">{ver(s.version)}</span>
                  {s.pod_versions.length > 1 && (
                    <div className="small text-warning">! pods on {s.pod_versions.map(ver).join(", ")}</div>
                  )}
                </td>
                <td className="mono small">{s.images.join("\n") || "–"}</td>
                <td className="mono small" title={s.image_digests.join("\n")}>
                  {s.image_digests.length === 0 ? (
                    <span className="muted">not pulled</span>
                  ) : (
                    s.image_digests.map((d) => <div key={d}>{shortDigest(d)}</div>)
                  )}
                  {s.mixed_builds && <div className="text-warning">! same version, {s.image_digests.length} builds</div>}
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
          {services.length === 0 && (
            <tr>
              <td colSpan={6} className="muted">
                No services match.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

function PulledCell({ service: s, active }: { service: ServiceInfo; active: number }) {
  if (active === 0) return <span className="muted">no pods</span>;
  if (s.pods_pull_failed > 0)
    return (
      <span className="text-unhealthy">
        ✕ failed on {s.pods_pull_failed} of {active} pod{active === 1 ? "" : "s"}
      </span>
    );
  if (s.pods_pulled === active)
    return (
      <span className="text-healthy">
        ✓ {active === 1 ? "1 pod" : `all ${active} pods`}
      </span>
    );
  const mismatch = s.pods.filter((p) => p.image_status === "mismatch").length;
  if (mismatch > 0) return <span className="text-warning">! {mismatch} pod(s) run another tag</span>;
  return (
    <span className="muted">
      … {s.pods_pulled}/{active} pods
    </span>
  );
}

function FleetCell({ service: s, usualVersion, usualDigest }: { service: ServiceInfo; usualVersion?: string; usualDigest?: string }) {
  if (!usualVersion) return <span className="muted">–</span>;
  if (s.version !== usualVersion)
    return (
      <span className="text-warning">
        ≠ version (most run {ver(usualVersion)})
      </span>
    );
  if (usualDigest && s.image_digest && s.image_digest !== usualDigest)
    return (
      <span className="text-warning" title={`This VM: ${s.image_digest}\nMost VMs: ${usualDigest}`}>
        ≠ different build (most have {shortDigest(usualDigest)})
      </span>
    );
  return <span className="text-healthy">✓ same {usualDigest ? "build" : "version"}</span>;
}
