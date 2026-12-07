import { Lightbulb, RefreshCw, Search, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, usePolling } from "../api";
import type { Slice } from "../components/Donut";
import { countFinished, DeletePods, finishedText, validKinds } from "../components/DeletePods";
import { ChangesList, EventFilter, eventNamespace, NO_NAMESPACE, EventsList, EventTypeFilter, isEventType, matchesEventType, type EventType } from "../components/Lists";
import { PodDrawer } from "../components/PodDrawer";
import { PodLogs } from "../components/PodLogs";
import { adviceForPod, flatten, podForAdvice, vmAdvice, VMAdviceDrawer } from "../components/Recommendations";
import { ServiceList, sortServices, SVC_SORT_KEYS, svcDefaultDir, type SortDir, type SvcSortKey } from "../components/ServiceList";
import { StatusBadge } from "../components/StatusBadge";
import { VMStrip } from "../components/VMStrip";
import { usePersistent } from "../hooks";
import { finishedKind, podWord, SEVERITY, type StatusWord, timeAgo, WORD_TONE } from "../format";
import { FINISHED_KINDS, type DeletePodsResult, type FinishedKind, type PodDeleteResult, type PodInfo, type Recommendation, type ServiceInfo, type VMSummary } from "../types";

interface Props {
  clusterId: string;
  node: string;
  openPod?: string | null; // "namespace/name" from the URL: open that pod's side panel
  defaultNamespace: string; // shown first when this VM has it (config: default_namespace)
  refreshKey: number;
  allVMs: VMSummary[]; // to name every VM that removing this one's kubeconfig also removes
  onChanged: () => void; // something on the VM changed (finished pods deleted): reload the overview
  onRemoved: () => void;
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "kubeconfig expires in 3 h 20 min", or "kubeconfig expired 2 h ago". The app renews it from Navify before. */
function kubeconfigExpiry(iso: string): string {
  const m = Math.round((Date.parse(iso) - Date.now()) / 60000);
  if (Number.isNaN(m)) return "";
  if (m <= 0) return `kubeconfig expired ${timeAgo(iso)}`;
  return `kubeconfig expires in ${m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`}`;
}

/** What happens to a pod once it is deleted, for the "are you sure" (s: the service it belongs to). */
function podFate(p: PodInfo, s: ServiceInfo | undefined): string {
  if (finishedKind(p)) return "It has already stopped; this removes what is left of it.";
  if (!s || s.kind === "Pod") return "Nothing manages it, so it is gone for good and not started again.";
  if (s.kind === "StaticPod") return "It is a static pod: the node starts it again.";
  return `It is stopped, and ${s.kind} ${s.name} starts a new pod in its place.`;
}

/** What a delete did, in one or two sentences: what was deleted, then what was not and why. */
function deleteSummary(r: DeletePodsResult): { tone: "ok" | "note" | "error"; text: string } {
  const notDone = r.results.filter((x) => x.outcome !== "deleted" && x.outcome !== "gone");
  const parts = [
    r.deleted > 0 &&
      (r.demo
        ? `Deleted ${plural(r.deleted, "pod")} (demo data: nothing was really deleted, they are hidden until the app restarts).`
        : `Deleted ${plural(r.deleted, "pod")}.`),
  ];
  const byReason = new Map<string, PodDeleteResult[]>();
  for (const x of notDone) {
    const why = x.outcome === "forbidden" ? `${x.detail} (${x.namespace})` : (x.detail ?? x.outcome);
    byReason.set(why, [...(byReason.get(why) ?? []), x]);
  }
  for (const [why, pods] of byReason) {
    const names = pods.length <= 3 ? `: ${pods.map((p) => p.name).join(", ")}` : "";
    parts.push(`${plural(pods.length, "pod")} not deleted, ${why}${names}.`);
  }
  if (!r.results.length) parts.push("There were no such pods left to delete.");
  return { tone: !notDone.length ? "ok" : r.deleted ? "note" : "error", text: parts.filter(Boolean).join(" ") };
}

export function VMView({ clusterId, node, openPod, defaultNamespace, refreshKey, allVMs, onChanged, onRemoved }: Props) {
  const detail = usePolling(() => api.vm(clusterId, node), 30_000, [clusterId, node, refreshKey]);
  const changes = usePolling(() => api.clusterChanges(clusterId), 30_000, [clusterId, refreshKey]);
  const [storedOnlyProblems, setOnlyProblems] = usePersistent<boolean>("onlyProblems", false);
  const onlyProblems = !!storedOnlyProblems; // older versions stored "1"/"0"
  const [chosenNamespace, setNamespace] = useState<string | null>(null); // null: not chosen, use the default
  const [search, setSearch] = useState("");
  const [storedSort, setSort] = usePersistent<SvcSortKey>("svcSort", "status"); // problems first
  const sort = SVC_SORT_KEYS.includes(storedSort) ? storedSort : "status";
  const [storedDir, setDir] = usePersistent<SortDir>("svcSortDir", "desc");
  const dir = storedDir === "asc" ? "asc" : "desc";
  const onSort = (k: SvcSortKey) => {
    if (k === sort) setDir(dir === "asc" ? "desc" : "asc");
    else {
      setSort(k);
      setDir(svcDefaultDir(k));
    }
  };
  const [podStatus, setPodStatus] = useState<StatusWord | null>(null);
  const [selected, setSelected] = useState<PodInfo | null>(null);
  const [logsPod, setLogsPod] = useState<PodInfo | null>(null); // the pod whose logs are open at the bottom
  const [vmAdviceOpen, setVmAdviceOpen] = useState(false);
  const [eventFilter, setEventFilter] = useState(""); // "" = all, else one namespace (eventNamespace)
  const [storedEventType, setEventType] = usePersistent<EventType>("eventType", "all");
  const eventType = isEventType(storedEventType) ? storedEventType : "all";
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);
  // what is being deleted: "" the whole VM's finished pods, a service id, "ns:<namespace>", "pod:<namespace>/<name>"
  const [deleting, setDeleting] = useState<string | null>(null);
  // the kinds of finished pods ticked for deleting (the same for the VM and each service), remembered in the browser
  const [storedKinds, setDeleteKinds] = usePersistent<FinishedKind[]>("deleteKinds", FINISHED_KINDS);
  const deleteKinds = validKinds(storedKinds);
  const [deleteNote, setDeleteNote] = useState<{ tone: "ok" | "note" | "error"; text: string } | null>(null);
  useEffect(() => {
    setDeleteNote(null);
    setLogsPod(null);
  }, [clusterId, node]);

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

  // Renewing the kubeconfig by hand: it runs in the backend (minutes), so look every few seconds while it runs, and
  // refresh the page and the overview once it is done (the VM is checked again with the new kubeconfig by then).
  const [renewAsked, setRenewAsked] = useState(false);
  const [renewAskError, setRenewAskError] = useState<string | null>(null);
  useEffect(() => {
    setRenewAsked(false);
    setRenewAskError(null);
  }, [clusterId, node]);
  const renewing = renewAsked || !!vm?.kubeconfig_renewing;
  const wasRenewing = useRef(false);
  useEffect(() => {
    if (wasRenewing.current && !vm?.kubeconfig_renewing) {
      changes.reload();
      onChanged();
    }
    wasRenewing.current = !!vm?.kubeconfig_renewing;
    if (!renewing) return;
    const t = setInterval(() => detail.reload(), 5_000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [renewing, vm?.kubeconfig_renewing]);

  async function renewKubeconfig() {
    setRenewAsked(true);
    setRenewAskError(null);
    try {
      await api.renewKubeconfig(clusterId);
      await detail.reload();
    } catch (e) {
      setRenewAskError(e instanceof Error ? e.message : String(e));
    } finally {
      setRenewAsked(false);
    }
  }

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
    // a real problem: not healthy, evicted pods, a failed image pull or a pod that is not healthy. A version (or build)
    // that differs from most VMs is not one: it is often intended, and the Version column and Notes show it.
    const problem = (s: ServiceInfo) =>
      Math.max(SEVERITY[s.status], s.evicted_count ? 1 : 0, s.pods_pull_failed ? 2 : 0) > 0 || s.pods.some((p) => p.status !== "healthy");
    // sorting by Status still puts a differing version just after the real problems
    const rank = (s: ServiceInfo) =>
      Math.max(SEVERITY[s.status], s.evicted_count ? 1 : 0, differs(s) ? 1 : 0, s.pods_pull_failed ? 2 : 0);
    const shown = vm.services
      .filter((s) => !s.not_running) // scaled to 0: nothing of it runs, so it is not listed
      .filter((s) => !namespace || s.namespace === namespace)
      .filter((s) => !onlyProblems || problem(s))
      .filter((s) => !podStatus || s.pods.some((p) => podWord(p) === podStatus))
      .filter(
        (s) =>
          !q ||
          s.name.toLowerCase().includes(q) ||
          (s.version ?? "").toLowerCase().includes(q) ||
          s.images.some((i) => i.toLowerCase().includes(q)) ||
          s.image_digests.some((d) => d.includes(q)) ||
          s.pods.some((p) => p.name.toLowerCase().includes(q)),
      );
    // by Status, equally bad services keep the project's namespace (the one with the most services) first
    const byStatus = (a: ServiceInfo, b: ServiceInfo) =>
      (dir === "desc" ? rank(b) - rank(a) : rank(a) - rank(b)) ||
      (nsOrder[b.namespace] ?? 0) - (nsOrder[a.namespace] ?? 0) ||
      a.name.localeCompare(b.name);
    return sort === "status" ? [...shown].sort(byStatus) : sortServices(shown, sort, dir, rank, vm.checked_at);
  }, [vm, namespace, search, onlyProblems, podStatus, sort, dir, nsOrder]);

  if (detail.error) return <div className="error-box">Could not load VM: {detail.error}</div>;
  if (!vm) return <p className="muted pad">Loading…</p>;

  const allRecs = flatten(vm.recommendations);
  const adviceFor = (s: ServiceInfo) => allRecs.find((r) => r.services.includes(s.id));
  const selectedService = selected
    ? vm.services.find((s) => s.pods.some((p) => p.name === selected.name && p.namespace === selected.namespace))
    : undefined;
  const selectedAdvice = selected ? adviceForPod(vm.recommendations, selected, selectedService?.id) : [];
  const vmRecs = vmAdvice(vm.recommendations);
  // a namespace that no longer exists (or another VM's) falls back to all events; an empty one stays chosen
  const eventFilterValue =
    eventFilter && (eventFilter === NO_NAMESPACE || vm.namespaces.includes(eventFilter) || vm.events.some((e) => eventNamespace(e) === eventFilter))
      ? eventFilter
      : "";
  const inNamespace = eventFilterValue ? vm.events.filter((e) => eventNamespace(e) === eventFilterValue) : vm.events;
  const shownEvents = inNamespace.filter((e) => matchesEventType(e, eventType));
  const noEvents = !vm.events.length
    ? "No events. Kubernetes keeps events for about an hour."
    : eventType === "all" ? "No events in this namespace." : `No ${eventType.toLowerCase()} events${eventFilterValue ? " in this namespace" : ""}.`;
  // a service's "What to do" opens the side panel of a pod the advice is about
  const openAdvice = (s: ServiceInfo, advice: Recommendation) => {
    const pod = podForAdvice(s.pods, advice);
    if (pod) setSelected(pod);
  };
  // pods by the same words the list shows (Running, Pending, Failed...), so the strip and the list agree
  const listed = vm.services.filter((s) => !s.not_running);
  const wordCount = (w: StatusWord) => listed.reduce((n, s) => n + s.pods.filter((p) => podWord(p) === w).length, 0);
  const podSlices: Slice[] = (["Running", "Completed", "Not ready", "Pending", "Failed", "Evicted"] as StatusWord[]).map((w) => ({
    key: w,
    label: w,
    value: wordCount(w),
    status: WORD_TONE[w],
  }));
  const meta = [
    vm.subtitle,
    vm.internal_ip,
    vm.server_version && `Kubernetes ${vm.server_version}`,
    vm.latency_ms != null && `API ${vm.latency_ms} ms`,
    vm.checked_at && `checked ${timeAgo(vm.checked_at)}`,
    vm.kubeconfig_renewing ? "renewing kubeconfig…" : vm.kubeconfig_expires_at && kubeconfigExpiry(vm.kubeconfig_expires_at),
  ].filter(Boolean) as string[];

  async function remove() {
    const file = vm!.kubeconfig_file;
    // every VM from the same kubeconfig file goes with it (other nodes of its cluster, other contexts)
    const names = [...new Set(allVMs.filter((v) => v.kubeconfig_file === file).map((v) => v.name))];
    if (!names.length) names.push(vm!.name);
    const what = names.length > 1 ? `these ${names.length} VMs (they come from the same kubeconfig):\n\n${names.join("\n")}` : `"${names[0]}"`;
    if (!window.confirm(`Remove ${what}\n\nThis deletes kubeconfigs/${file} and the VM's history. Add it again to bring it back.`)) return;
    setRemoving(true);
    setRemoveError(null);
    try {
      await api.removeCluster(clusterId);
      onRemoved();
    } catch (e) {
      setRemoveError(e instanceof Error ? e.message : String(e));
      setRemoving(false);
    }
  }

  // finished pods (evicted, succeeded, failed), all of the VM's or one service's (as the backend picks them: every
  // service, also hidden ones)
  const finishedOf = (list: ServiceInfo[]) => list.flatMap((s) => s.pods.filter((p) => finishedKind(p) !== null));
  const finishedOnVM = finishedOf(vm.services);

  /** Deletes the ticked kinds of finished pods of one service, or of the whole VM (service null), after a short
   * "are you sure". */
  async function deletePods(service: ServiceInfo | null) {
    const counts = countFinished(finishedOf(service ? [service] : vm!.services));
    const kinds = deleteKinds.filter((k) => counts[k] > 0);
    if (!kinds.length) return;
    const where = service ? `of ${service.name}` : `on ${vm!.name}`;
    if (!window.confirm(`Are you sure you want to delete ${finishedText(counts, kinds)} ${where}?`)) return;
    setDeleting(service ? service.id : "");
    setDeleteNote(null);
    try {
      const r = await api.deletePods(clusterId, node, service ? service.id : null, kinds);
      setDeleteNote(deleteSummary(r));
      await detail.reload();
      changes.reload();
      onChanged();
    } catch (e) {
      setDeleteNote({ tone: "error", text: `Could not delete the pods: ${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setDeleting(null);
    }
  }

  // every pod of a namespace on this VM, whatever its state
  const podsIn = (ns: string) => vm.services.filter((s) => s.namespace === ns).flatMap((s) => s.pods);

  /** Deletes one pod, or every pod of a namespace on this VM (running ones too), after an "are you sure". */
  async function deleteAnyPods(ns: string, pod: PodInfo | null) {
    if (pod) {
      const owner = vm!.services.find((s) => s.pods.some((p) => p.namespace === pod.namespace && p.name === pod.name));
      if (!window.confirm(`Are you sure you want to delete pod ${pod.name} (${ns})?

${podFate(pod, owner)}`)) return;
    } else {
      const n = podsIn(ns).length;
      if (!n) return;
      const msg =
        `Are you sure you want to delete all ${plural(n, "pod")} in namespace ${ns} on ${vm!.name}?

` +
        "Running pods are deleted too. Pods of a Deployment, StatefulSet, DaemonSet or Job are started again; " +
        "pods that nothing manages are gone for good.";
      if (!window.confirm(msg)) return;
    }
    setDeleting(pod ? `pod:${pod.namespace}/${pod.name}` : `ns:${ns}`);
    setDeleteNote(null);
    try {
      const r = await api.deleteNamespacePods(clusterId, node, ns, pod ? pod.name : null);
      setDeleteNote(deleteSummary(r));
      const same = (x: PodInfo | null) => !!pod && x?.namespace === pod.namespace && x.name === pod.name;
      if (same(selected)) setSelected(null);
      if (same(logsPod) || (!pod && logsPod?.namespace === ns)) setLogsPod(null);
      await detail.reload();
      changes.reload();
      onChanged();
    } catch (e) {
      setDeleteNote({ tone: "error", text: `Could not delete the ${pod ? "pod" : "pods"}: ${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setDeleting(null);
    }
  }
  const nsPods = namespace ? podsIn(namespace).length : 0;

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
        </div>
        <div className="vm-header-status">
          <StatusBadge status={vm.status} size="lg" />
          {vm.reason && vm.reason !== "All healthy" && <div className="reason">{vm.reason}</div>}
          {(vmRecs.length > 0 || vm.recommendations_error) && (
            <button type="button" className="btn small-btn" onClick={() => setVmAdviceOpen(true)} title={vmRecs[0]?.title}>
              <Lightbulb size={15} aria-hidden /> What to do{vmRecs.length > 1 ? ` (${vmRecs.length})` : ""}
            </button>
          )}
          {vm.kubeconfig_file && vm.kubeconfig_renewable && (
            <button
              type="button"
              className="btn small-btn"
              onClick={renewKubeconfig}
              disabled={renewing}
              title={`Get kubeconfigs/${vm.kubeconfig_file} from Navify again now, then check the VM with it`}
            >
              <RefreshCw size={15} className={renewing ? "spin" : undefined} aria-hidden />
              {renewing ? "Renewing kubeconfig…" : "Renew kubeconfig"}
            </button>
          )}
          {vm.kubeconfig_file && (
            <button type="button" className="btn small-btn danger" onClick={remove} disabled={removing} title={`Delete kubeconfigs/${vm.kubeconfig_file} and stop checking this VM`}>
              <Trash2 size={15} aria-hidden /> {removing ? "Removing…" : "Remove VM"}
            </button>
          )}
        </div>
      </section>

      {removeError && <div className="error-box">Could not remove the VM: {removeError}</div>}
      {renewAskError && <div className="error-box">Could not renew the kubeconfig: {renewAskError}</div>}
      {vm.kubeconfig_renew_result && !renewing && Date.now() - Date.parse(vm.kubeconfig_renew_result_at ?? "") < 3_600_000 && (
        <div className="ok-box small">
          {vm.kubeconfig_renew_result}
          {vm.kubeconfig_renew_result_at && <span className="faint"> ({timeAgo(vm.kubeconfig_renew_result_at)})</span>}
        </div>
      )}
      {vm.kubeconfig_renew_error && !vm.kubeconfig_renewing && (
        <div className="note-box small">Could not renew the kubeconfig from Navify (tried again in a while): {vm.kubeconfig_renew_error}</div>
      )}
      {!vm.reachable && vm.kubeconfig_renewing && (
        <div className="note-box small">
          Getting a new kubeconfig from Navify, in case this one has expired. The VM is checked again as soon as it
          arrives (this can take a few minutes).
        </div>
      )}
      {!vm.reachable && !vm.kubeconfig_renewing && vm.kubeconfig_confirmed_at && (
        <div className="note-box small">
          The kubeconfig is not the problem: Navify confirmed it {timeAgo(vm.kubeconfig_confirmed_at)}. The VM itself
          cannot be reached.
        </div>
      )}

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

      {/* The whole VM in one row, so the services list starts high on the page */}
      {vm.node_info && <VMStrip key={vm.key} vm={vm} podSlices={podSlices} podStatus={podStatus} onPodStatus={setPodStatus} />}

      {vm.reachable && (
        <section style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="section-bar">
            <div className="toolbar">
              <h2 className="section-title">
                Services <span className="count">{services.length === listed.length ? listed.length : `${services.length} of ${listed.length}`}</span>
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
              {vm.can_delete_evicted && finishedOnVM.length > 0 && (
                <span className="toolbar" title="Finished pods have stopped for good; deleting them removes what is left of them.">
                  <span className="small muted">Finished pods on this VM:</span>
                  <DeletePods
                    pods={finishedOnVM}
                    kinds={deleteKinds}
                    onKinds={setDeleteKinds}
                    onDelete={() => deletePods(null)}
                    busy={deleting === ""}
                    disabled={deleting !== null}
                    scope="on this VM, in all namespaces"
                  />
                </span>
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
              {vm.can_delete_evicted && (
                <button
                  type="button"
                  className="btn small-btn danger"
                  onClick={() => deleteAnyPods(namespace, null)}
                  disabled={!namespace || !nsPods || deleting !== null}
                  title={
                    !namespace
                      ? "Choose a namespace first"
                      : `Delete every pod of ${namespace} on this VM, running ones too. Pods of a Deployment, StatefulSet... are started again.`
                  }
                >
                  <Trash2 size={15} aria-hidden />
                  {deleting === `ns:${namespace}` ? "Deleting…" : namespace ? `Delete all ${plural(nsPods, "pod")} in ${namespace}` : "Delete namespace pods"}
                </button>
              )}
            </div>
          </div>
          {deleteNote && (
            <div className={`${deleteNote.tone === "error" ? "error-box" : deleteNote.tone === "note" ? "note-box" : "message ok-box"} dismissable`} role="status">
              <span>{deleteNote.text}</span>
              <button type="button" className="btn ghost small-btn" onClick={() => setDeleteNote(null)} aria-label="Dismiss">
                <X size={15} aria-hidden />
              </button>
            </div>
          )}
          {services.length > 0 && (
            <ServiceList
              deletePods={
                vm.can_delete_evicted
                  ? { kinds: deleteKinds, onKinds: setDeleteKinds, onDelete: deletePods, onDeletePod: (p) => deleteAnyPods(p.namespace, p), deleting }
                  : undefined
              }
              services={services}
              fleetVersions={vm.fleet_versions}
              fleetDigests={vm.fleet_digests}
              adviceFor={adviceFor}
              onAdvice={openAdvice}
              onPodClick={setSelected}
              onPodLogs={setLogsPod}
              onlyProblems={onlyProblems}
              checkedAt={vm.checked_at}
              sort={sort}
              dir={dir}
              onSort={onSort}
            />
          )}
          {services.length === 0 && (
            <div className="panel empty-inline">{onlyProblems ? "No problems in any service." : "No services match."}</div>
          )}
          <div className="small faint">
            Click a service to see its pods, or a pod square for its details. A dashed outline marks an evicted pod; an amber version differs from most VMs.
          </div>
        </section>
      )}

      <section className="two-col">
        <div className="panel">
          <div className="panel-head">
            <h2 className="panel-title">
              Events <span className="faint" style={{ fontWeight: 400 }}>· newest first</span>
            </h2>
            {vm.events.length > 0 && (
              <div className="toolbar">
                <EventTypeFilter events={inNamespace} value={eventType} onChange={setEventType} />
                <EventFilter events={vm.events} namespaces={vm.namespaces} value={eventFilterValue} onChange={setEventFilter} />
              </div>
            )}
          </div>
          <EventsList events={shownEvents} empty={noEvents} checkedAt={vm.checked_at} />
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
          events={vm.events}
          onClose={() => setSelected(null)}
          onLogs={() => {
            setLogsPod(selected);
            setSelected(null);
          }}
        />
      )}
      {logsPod && (
        <PodLogs key={`${logsPod.namespace}/${logsPod.name}`} clusterId={clusterId} node={node} pod={logsPod} onClose={() => setLogsPod(null)} />
      )}
    </>
  );
}
