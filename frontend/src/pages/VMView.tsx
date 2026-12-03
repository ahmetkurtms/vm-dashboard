import { Container, LayoutGrid, Lightbulb, Rows3, Search, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, usePolling } from "../api";
import { Donut, type Slice } from "../components/Donut";
import { ImagesTable } from "../components/ImagesTable";
import { ChangesList, EventFilter, eventNamespace, EventsList } from "../components/Lists";
import { NodeCard } from "../components/NodeCard";
import { PodDrawer } from "../components/PodDrawer";
import { adviceForPod, flatten, podForAdvice, vmAdvice, VMAdviceDrawer } from "../components/Recommendations";
import { ServiceBox } from "../components/ServiceBox";
import { ServiceList } from "../components/ServiceList";
import { StatusBadge } from "../components/StatusBadge";
import { usePersistent } from "../hooks";
import { SEVERITY, shortDigest, timeAgo, ver } from "../format";
import type { PodInfo, Recommendation, ServiceInfo, Status } from "../types";

interface Props {
  clusterId: string;
  node: string;
  openPod?: string | null; // "namespace/name" from the URL: open that pod's side panel
  defaultNamespace: string; // shown first when this VM has it (config: default_namespace)
  intervalMinutes: number;
  refreshKey: number;
}

type SortMode = "problems" | "name";

export function VMView({ clusterId, node, openPod, defaultNamespace, intervalMinutes, refreshKey }: Props) {
  const detail = usePolling(() => api.vm(clusterId, node), 30_000, [clusterId, node, refreshKey]);
  const changes = usePolling(() => api.clusterChanges(clusterId), 30_000, [clusterId, refreshKey]);
  const [storedOnlyProblems, setOnlyProblems] = usePersistent<boolean>("onlyProblems", false);
  const onlyProblems = !!storedOnlyProblems; // older versions stored "1"/"0"
  const [chosenNamespace, setNamespace] = useState<string | null>(null); // null: not chosen, use the default
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortMode>("problems");
  const [podStatus, setPodStatus] = useState<Status | null>(null);
  const [storedView, setView] = usePersistent<"list" | "cards" | "images">("serviceView", "list");
  const view = storedView === "cards" || storedView === "images" ? storedView : "list";
  const [selected, setSelected] = useState<PodInfo | null>(null);
  const [vmAdviceOpen, setVmAdviceOpen] = useState(false);
  const [eventFilter, setEventFilter] = useState(""); // "" = all, else one namespace (eventNamespace)

  // ignore the previous VM's data while switching
  const vm = detail.data && detail.data.cluster_id === clusterId && (detail.data.node ?? "_") === node ? detail.data : null;
  const findPod = (id: string): PodInfo | undefined =>
    vm?.services.flatMap((s) => s.pods).find((p) => `${p.namespace}/${p.name}` === id);

  // A link such as a recent change opened this page for one pod: open its side panel once the data is here,
  // then drop ?pod= from the address so closing the panel (or reloading) does not open it again.
  const openedPod = useRef<string | null>(null);
  useEffect(() => {
    if (!openPod || !vm || openedPod.current === openPod) return;
    openedPod.current = openPod;
    const pod = findPod(openPod);
    if (pod) setSelected(pod);
    // keep history.state: it holds the page depth the Back button uses
    window.history.replaceState(window.history.state, "", `#/vm/${encodeURIComponent(clusterId)}/${encodeURIComponent(node)}`);
  }, [openPod, vm, clusterId, node]);

  const namespaces = useMemo(() => [...new Set(vm?.services.map((x) => x.namespace) ?? [])].sort(), [vm]);
  // "" = all namespaces. Until one is chosen: the default namespace if this VM has it, else all.
  const namespace =
    chosenNamespace !== null && (chosenNamespace === "" || namespaces.includes(chosenNamespace))
      ? chosenNamespace
      : namespaces.includes(defaultNamespace)
        ? defaultNamespace
        : "";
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
      .filter((s) => !podStatus || s.pods.some((p) => p.status === podStatus))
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
  }, [vm, namespace, search, onlyProblems, podStatus, sort, nsOrder]);

  if (detail.error) return <div className="error-box">Could not load VM: {detail.error}</div>;
  if (!vm) return <p className="muted pad">Loading…</p>;

  const allRecs = flatten(vm.recommendations);
  const adviceFor = (s: ServiceInfo) => allRecs.find((r) => r.services.includes(s.id));
  const selectedService = selected
    ? vm.services.find((s) => s.pods.some((p) => p.name === selected.name && p.namespace === selected.namespace))
    : undefined;
  const selectedAdvice = selected ? adviceForPod(vm.recommendations, selected, selectedService?.id) : [];
  const vmRecs = vmAdvice(vm.recommendations);
  // a namespace that no longer has events (next check, or another VM) falls back to all events
  const eventFilterValue = eventFilter && vm.events.some((e) => eventNamespace(e) === eventFilter) ? eventFilter : "";
  const shownEvents = eventFilterValue ? vm.events.filter((e) => eventNamespace(e) === eventFilterValue) : vm.events;
  // a service's "What to do" opens the side panel of a pod the advice is about
  const openAdvice = (s: ServiceInfo, advice: Recommendation) => {
    const pod = podForAdvice(s.pods, advice);
    if (pod) setSelected(pod);
  };
  const c = vm.counts;
  const podSlices: Slice[] = [
    { key: "healthy", label: "Running", value: c.pods - c.pods_unhealthy - c.pods_warning - c.pods_evicted, status: "healthy" },
    { key: "warning", label: "Warning", value: c.pods_warning, status: "warning" },
    { key: "unhealthy", label: "Unhealthy", value: c.pods_unhealthy, status: "unhealthy" },
    { key: "evicted", label: "Evicted", value: c.pods_evicted, status: "evicted" },
  ];
  const meta = [
    vm.subtitle,
    vm.internal_ip,
    vm.server_version && `Kubernetes ${vm.server_version}`,
    vm.latency_ms != null && `API ${vm.latency_ms} ms`,
    vm.checked_at && `checked ${timeAgo(vm.checked_at)}`,
  ].filter(Boolean) as string[];

  return (
    <>
      <section className={`vm-header s-${vm.status}`}>
        <div style={{ minWidth: 0 }}>
          <h1>{vm.name}</h1>
          <div className="meta">
            {meta.map((m) => (
              <span key={m}>{m}</span>
            ))}
          </div>
          {vm.reachable && vm.node && vm.key_versions.length > 0 && (
            <dl className="key-versions">
              {vm.key_versions.map((k) => (
                <div className="key-version" key={k.label}>
                  <dt>{k.label}:</dt>
                  <dd>
                    {k.found ? (
                      <span
                        className={`version-tag big ${k.usual ? "drift" : ""}`}
                        title={`${k.service}${k.usual ? `\nMost VMs run ${ver(k.usual)}` : ""}`}
                      >
                        {ver(k.version)}
                      </span>
                    ) : (
                      <span className="faint" title={`${k.service} is not running on this VM`}>
                        not found
                      </span>
                    )}
                    {k.usual && <span className="drift-note small">≠ most VMs run {ver(k.usual)}</span>}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </div>
        <div className="vm-header-status">
          <StatusBadge status={vm.status} size="lg" />
          {vm.reason && vm.status !== "healthy" && <div className="reason">{vm.reason}</div>}
          {(vmRecs.length > 0 || vm.recommendations_error) && (
            <button type="button" className="btn small-btn" onClick={() => setVmAdviceOpen(true)} title={vmRecs[0]?.title}>
              <Lightbulb size={15} aria-hidden /> What to do{vmRecs.length > 1 ? ` (${vmRecs.length})` : ""}
            </button>
          )}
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

      {/* Pods chart top left, the node on the right: the two things to see first */}
      {vm.node_info && (
        <section className="vm-top">
          <article className="panel">
            <header className="card-head">
              <h3 className="panel-title">
                Workloads <span className="faint" style={{ fontWeight: 400 }}>· {c.services} services</span>
              </h3>
              <span className="vm-version small muted">
                Version <span className="version-tag big">{ver(vm.main_version)}</span>
              </span>
            </header>
            <div className="workloads">
              <Donut
                slices={podSlices}
                centerLabel="pods"
                unit={["pod", "pods"]}
                selected={podStatus}
                onSelect={(k) => setPodStatus(k as Status | null)}
                size={136}
              />
            </div>
            {vm.version_drift.length > 0 ? (
              <div className="version-notes small">
                <strong>Different from most VMs:</strong>
                <ul className="drift-list">
                  {vm.version_drift.map((d) =>
                    d.kind === "build" ? (
                      <li key={d.service} title={`This VM: ${d.digest}\nMost VMs: ${d.usual_digest}`}>
                        {d.service}: <strong>{ver(d.version)}</strong>, but a different image build {shortDigest(d.digest)}{" "}
                        <span className="muted">(most have {shortDigest(d.usual_digest)})</span>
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
              <div className="small faint">All services run the same versions and image builds as the other VMs.</div>
            )}
          </article>
          <NodeCard node={vm.node_info} metricsAvailable={vm.metrics_available} checkedAt={vm.checked_at} />
        </section>
      )}

      {vm.reachable && (
        <section style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="section-bar">
            <div className="toolbar">
              <h2 className="section-title">
                Services <span className="count">{services.length === vm.services.length ? vm.services.length : `${services.length} of ${vm.services.length}`}</span>
              </h2>
              <label className="toggle">
                <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} />
                Only problems
              </label>
              {podStatus && (
                <button type="button" className="chip plain" onClick={() => setPodStatus(null)} title="Clear filter">
                  With {podSlices.find((s) => s.key === podStatus)?.label.toLowerCase()} pods <X size={13} aria-hidden />
                </button>
              )}
            </div>
            <div className="toolbar">
              <label className="search">
                <Search size={14} aria-hidden />
                <input className="input" type="search" placeholder="Service, version, image or pod…" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Filter services" />
              </label>
              <select className="select" value={namespace} onChange={(e) => setNamespace(e.target.value)} aria-label="Namespace">
                <option value="">All namespaces</option>
                {namespaces.map((ns) => (
                  <option key={ns}>{ns}</option>
                ))}
              </select>
              <select className="select" value={sort} onChange={(e) => setSort(e.target.value as SortMode)} aria-label="Sort">
                <option value="problems">Sort: problems first</option>
                <option value="name">Sort: name</option>
              </select>
              <div className="segmented" role="group" aria-label="Layout">
                <button type="button" aria-pressed={view === "list"} onClick={() => setView("list")} title="List">
                  <Rows3 size={15} aria-hidden /> List
                </button>
                <button type="button" aria-pressed={view === "cards"} onClick={() => setView("cards")} title="Cards">
                  <LayoutGrid size={15} aria-hidden /> Cards
                </button>
                <button type="button" aria-pressed={view === "images"} onClick={() => setView("images")} title="Images: what each service runs and pulled">
                  <Container size={15} aria-hidden /> Images
                </button>
              </div>
            </div>
          </div>
          {services.length > 0 && view === "list" && (
            <ServiceList
              services={services}
              fleetVersions={vm.fleet_versions}
              fleetDigests={vm.fleet_digests}
              adviceFor={adviceFor}
              onAdvice={openAdvice}
              onPodClick={setSelected}
              onlyProblems={onlyProblems}
              checkedAt={vm.checked_at}
            />
          )}
          {services.length > 0 && view === "cards" && (
            <section className="grid services-grid">
              {services.map((s) => (
                <ServiceBox
                  key={s.id}
                  service={s}
                  usualVersion={vm.fleet_versions[s.id]}
                  usualDigest={vm.fleet_digests[s.id]}
                  advice={adviceFor(s)}
                  onAdvice={() => {
                    const a = adviceFor(s);
                    if (a) openAdvice(s, a);
                  }}
                  onPodClick={setSelected}
                  onlyProblems={onlyProblems}
                />
              ))}
            </section>
          )}
          {services.length > 0 && view === "images" && (
            <ImagesTable services={services} fleetVersions={vm.fleet_versions} fleetDigests={vm.fleet_digests} onPodClick={setSelected} />
          )}
          {services.length === 0 && (
            <div className="panel empty-inline">{onlyProblems ? "No problems in any service." : "No services match."}</div>
          )}
          <div className="small faint">
            {view === "images"
              ? "The image each service should run, the digest this VM pulled, and whether other VMs on the same version pulled the same build. Click a row to open one of its pods."
              : `${view === "list" ? "Click a service to see its pods, or a pod square for its details." : "Click a pod for its details."} A dashed outline marks an evicted pod; an amber version differs from most VMs.`}
          </div>
        </section>
      )}

      <section className="two-col">
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">
              Warning events <span className="faint" style={{ fontWeight: 400 }}>· last {intervalMinutes} min</span>
            </h2>
            {vm.events.length > 0 && <EventFilter events={vm.events} value={eventFilterValue} onChange={setEventFilter} />}
          </div>
          <EventsList events={shownEvents} windowMinutes={intervalMinutes} />
        </div>
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Recent changes{vm.shared_cluster ? ` · cluster ${vm.cluster_name}` : ""}</h2>
          </div>
          <div className="list scroll">
            <ChangesList
              changes={changes.data ?? []}
              canSelect={(ch) => ch.kind === "pod" && !!findPod(ch.name)}
              onSelect={(ch) => setSelected(findPod(ch.name) ?? null)}
            />
          </div>
        </div>
      </section>

      {vmAdviceOpen && (
        <VMAdviceDrawer name={vm.name} recs={vmRecs} error={vm.recommendations_error} onClose={() => setVmAdviceOpen(false)} />
      )}
      {selected && (
        <PodDrawer
          pod={selected}
          service={selectedService}
          advice={selectedAdvice}
          adviceError={vm.recommendations_error}
          checkedAt={vm.checked_at}
          onClose={() => setSelected(null)}
        />
      )}
    </>
  );
}
