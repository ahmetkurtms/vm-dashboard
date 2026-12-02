import { useMemo, useState } from "react";
import { api, usePolling } from "../api";
import { ChangesList, EventsList, HistoryStrip } from "../components/Lists";
import { NodeCard } from "../components/NodeCard";
import { PodDrawer } from "../components/PodDrawer";
import { ServiceBox } from "../components/ServiceBox";
import { StatusBadge } from "../components/StatusBadge";
import { SEVERITY, shortDigest, timeAgo, ver } from "../format";
import { ImagesTable } from "../components/ImagesTable";
import { RecommendationsPanel, flatten } from "../components/Recommendations";
import type { PodInfo, ServiceInfo } from "../types";

interface Props {
  clusterId: string;
  node: string;
  onlyProblems: boolean;
  intervalMinutes: number;
  refreshKey: number;
}

type SortMode = "problems" | "name";

export function VMView({ clusterId, node, onlyProblems, intervalMinutes, refreshKey }: Props) {
  const detail = usePolling(() => api.vm(clusterId, node), 30_000, [clusterId, node, refreshKey]);
  const changes = usePolling(() => api.clusterChanges(clusterId), 30_000, [clusterId, refreshKey]);
  const history = usePolling(() => api.clusterHistory(clusterId), 60_000, [clusterId, refreshKey]);
  const [namespace, setNamespace] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortMode>("problems");
  const [view, setView] = useState<"boxes" | "images">("boxes");
  const [selected, setSelected] = useState<PodInfo | null>(null);

  // ignore the previous VM's data while switching
  const vm = detail.data && detail.data.cluster_id === clusterId && (detail.data.node ?? "_") === node ? detail.data : null;
  const namespaces = useMemo(() => [...new Set(vm?.services.map((x) => x.namespace) ?? [])].sort(), [vm]);
  // The namespace with the most services (the project) first; small system namespaces (kube-system...) last.
  const nsOrder = useMemo(() => {
    const n: Record<string, number> = {};
    for (const s of vm?.services ?? []) n[s.namespace] = (n[s.namespace] ?? 0) + 1;
    return n;
  }, [vm]);

  const services = useMemo(() => {
    if (!vm) return [];
    const q = search.trim().toLowerCase();
    const differs = (s: ServiceInfo) =>
      (vm.fleet_versions[s.id] && vm.fleet_versions[s.id] !== s.version) ||
      (vm.fleet_digests[s.id] && s.image_digest && vm.fleet_digests[s.id] !== s.image_digest);
    const rank = (s: ServiceInfo) =>
      Math.max(SEVERITY[s.status], s.evicted_count ? 1 : 0, differs(s) ? 1 : 0, s.pods_pull_failed ? 2 : 0);
    return vm.services
      .filter((s) => !namespace || s.namespace === namespace)
      .filter((s) => !onlyProblems || rank(s) > 0 || s.pods.some((p) => p.status !== "healthy"))
      .filter(
        (s) =>
          !q ||
          s.name.toLowerCase().includes(q) ||
          (s.version ?? "").toLowerCase().includes(q) ||
          s.images.some((i) => i.toLowerCase().includes(q)) ||
          s.image_digests.some((d) => d.includes(q)) ||
          s.pods.some((p) => p.name.toLowerCase().includes(q)),
      )
      .sort((a, b) =>
        sort === "problems"
          ? rank(b) - rank(a) || (nsOrder[b.namespace] ?? 0) - (nsOrder[a.namespace] ?? 0) || a.name.localeCompare(b.name)
          : (nsOrder[b.namespace] ?? 0) - (nsOrder[a.namespace] ?? 0) || a.name.localeCompare(b.name),
      );
  }, [vm, namespace, search, onlyProblems, sort, nsOrder]);

  if (detail.error) return <div className="error-box">Could not load VM: {detail.error}</div>;
  if (!vm) return <p className="muted pad">Loading…</p>;

  const allRecs = flatten(vm.recommendations);
  const adviceFor = (s: ServiceInfo) => allRecs.find((r) => r.services.includes(s.id));
  const selectedRecs = selected ? allRecs.filter((r) => r.pods.includes(`${selected.namespace}/${selected.name}`)) : [];
  const selectedService = selected
    ? vm.services.find((s) => s.pods.some((p) => p.name === selected.name && p.namespace === selected.namespace))
    : undefined;
  const c = vm.counts;

  return (
    <>
      <section className={`cluster-header border-${vm.status}`}>
        <div>
          <a className="back" href="#/">
            ← All VMs
          </a>
          <h1 className="cluster-name">{vm.name}</h1>
          <div className="muted small">
            {[
              vm.subtitle,
              vm.internal_ip,
              vm.server_version && `Kubernetes ${vm.server_version}`,
              vm.latency_ms != null && `API ${vm.latency_ms} ms`,
              vm.checked_at && `checked ${timeAgo(vm.checked_at)}`,
            ]
              .filter(Boolean)
              .join(" · ")}
          </div>
        </div>
        <div className="cluster-status">
          <StatusBadge status={vm.status} size="lg" />
          <div className={`reason text-${vm.status}`}>{vm.reason}</div>
        </div>
      </section>

      {vm.error && (
        <div className="error-box">
          <strong>{vm.reason}:</strong> {vm.error}
        </div>
      )}
      {vm.partial_errors.length > 0 && (
        <div className="note-box small">
          Some data could not be read (check your permissions): {vm.partial_errors.join(" · ")}
        </div>
      )}

      <RecommendationsPanel recommendations={vm.recommendations} error={vm.recommendations_error} />

      <HistoryStrip points={history.data ?? []} />

      {vm.node_info && (
        <section className="vm-top">
          <NodeCard node={vm.node_info} metricsAvailable={vm.metrics_available} />
          <article className="card">
            <h3 className="card-title">Simulation project on this VM</h3>
            <div className="vm-version">
              <span className="muted small">Version</span>
              <span className="version-tag big">{ver(vm.main_version)}</span>
            </div>
            <div className="stats five">
              <div className="stat">
                <div className="stat-value">{c.services}</div>
                <div className="stat-label">services</div>
              </div>
              <div className="stat">
                <div className="stat-value">{c.pods}</div>
                <div className="stat-label">pods</div>
              </div>
              <div className="stat">
                <div className={`stat-value ${c.pods_unhealthy ? "text-unhealthy" : ""}`}>{c.pods_unhealthy}</div>
                <div className="stat-label">unhealthy pods</div>
              </div>
              <div className="stat">
                <div className={`stat-value ${c.pods_warning ? "text-warning" : ""}`}>{c.pods_warning}</div>
                <div className="stat-label">warning pods</div>
              </div>
              <div className="stat">
                <div className={`stat-value ${c.pods_evicted ? "text-evicted" : ""}`}>{c.pods_evicted}</div>
                <div className="stat-label">evicted pods</div>
              </div>
            </div>
            {vm.version_drift.length > 0 ? (
              <div className="version-notes small">
                <strong>≠ Different from most VMs:</strong>
                <ul className="drift-list">
                  {vm.version_drift.map((d) =>
                    d.kind === "build" ? (
                      <li key={d.service} title={`This VM: ${d.digest}\nMost VMs: ${d.usual_digest}`}>
                        {d.service}: <strong>{ver(d.version)}</strong>, but a different image build{" "}
                        <span className="mono">{shortDigest(d.digest)}</span>{" "}
                        <span className="muted">
                          (most have <span className="mono">{shortDigest(d.usual_digest)}</span>)
                        </span>
                      </li>
                    ) : (
                      <li key={d.service}>
                        {d.service}: <strong>{ver(d.version)}</strong> <span className="muted">(most run {ver(d.usual)})</span>
                      </li>
                    ),
                  )}
                </ul>
              </div>
            ) : (
              <div className="muted small">✓ All services run the same versions and image builds as the other VMs.</div>
            )}
          </article>
        </section>
      )}

      {vm.reachable && (
        <>
          <div className="section-bar">
            <h2 className="section-title">
              Services <span className="muted">· {services.length} of {vm.services.length}</span>
            </h2>
            <div className="filters">
              <div className="seg" role="group" aria-label="View">
                <button className={view === "boxes" ? "on" : ""} aria-pressed={view === "boxes"} onClick={() => setView("boxes")}>
                  Services &amp; pods
                </button>
                <button className={view === "images" ? "on" : ""} aria-pressed={view === "images"} onClick={() => setView("images")}>
                  Images
                </button>
              </div>
              <select value={sort} onChange={(e) => setSort(e.target.value as SortMode)} aria-label="Sort">
                <option value="problems">Problems first</option>
                <option value="name">By name</option>
              </select>
              <select value={namespace} onChange={(e) => setNamespace(e.target.value)} aria-label="Namespace">
                <option value="">All namespaces</option>
                {namespaces.map((ns) => (
                  <option key={ns}>{ns}</option>
                ))}
              </select>
              <input
                type="search"
                placeholder="Filter by service, version, image or pod…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                aria-label="Filter"
              />
            </div>
          </div>
          {view === "images" ? (
            <>
              <div className="legend small muted">
                The image each service should run, the digest this VM actually pulled, and whether other VMs on the same
                version pulled the same build. Click a service to open one of its pods.
              </div>
              <ImagesTable
                services={services}
                fleetVersions={vm.fleet_versions}
                fleetDigests={vm.fleet_digests}
                onPodClick={setSelected}
              />
            </>
          ) : (
            <>
              <div className="legend small muted">
                <StatusBadge status="healthy" size="sm" /> <StatusBadge status="warning" size="sm" />{" "}
                <StatusBadge status="unhealthy" size="sm" /> <StatusBadge status="evicted" size="sm" />
                <span className="version-tag drift">≠ version</span> differs from most VMs. Click a pod for details.
              </div>
              <section className="grid services-grid">
                {services.map((s) => (
                  <ServiceBox
                    key={s.id}
                    service={s}
                    usualVersion={vm.fleet_versions[s.id]}
                    usualDigest={vm.fleet_digests[s.id]}
                    advice={adviceFor(s)}
                    onPodClick={setSelected}
                    onlyProblems={onlyProblems}
                  />
                ))}
                {services.length === 0 && (
                  <p className="muted">{onlyProblems ? "No problems in any service." : "No services match."}</p>
                )}
              </section>
            </>
          )}
        </>
      )}

      <section className="two-col">
        <div className="panel">
          <h2 className="section-title">
            Warning events <span className="muted">· last {intervalMinutes} min</span>
          </h2>
          <EventsList events={vm.events} windowMinutes={intervalMinutes} />
        </div>
        <div className="panel">
          <h2 className="section-title">Recent changes{vm.shared_cluster ? ` (cluster ${vm.cluster_name})` : ""}</h2>
          <ChangesList changes={changes.data ?? []} />
        </div>
      </section>

      {selected && (
        <PodDrawer pod={selected} service={selectedService} recommendations={selectedRecs} onClose={() => setSelected(null)} />
      )}
    </>
  );
}
