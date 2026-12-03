import { ArrowDownWideNarrow, ArrowUpNarrowWide, ChevronDown, ChevronUp, ChevronsUpDown, Cpu, GitCompareArrows, Layers, LayoutGrid, Lightbulb, MemoryStick, Plus, Rows3, Search, X } from "lucide-react";
import { useMemo, useState } from "react";
import { api, usePolling } from "../api";
import { Donut, type Slice } from "../components/Donut";
import { ChangesList } from "../components/Lists";
import { Meter, MiniMeter } from "../components/Meter";
import { StatusBadge, StatusIcon } from "../components/StatusBadge";
import { usePersistent } from "../hooks";
import { driftText, mostCommon, STATUS_LABEL, timeAgo, ver } from "../format";
import type { Change, Overview as OverviewData, Status, VMSummary } from "../types";
import { defaultDir, needsAttention, SORT_LABEL, sortVMs, type SortDir, type SortKey } from "../vmSort";

/** A VM's page; with `pod` ("namespace/name") the page opens with that pod's side panel. */
export const vmHref = (vm: { cluster_id: string; node: string | null }, pod?: string) =>
  `#/vm/${encodeURIComponent(vm.cluster_id)}/${encodeURIComponent(vm.node ?? "_")}${pod ? `?pod=${encodeURIComponent(pod)}` : ""}`;

/** "all", "attention" or "vm:<status>" (a slice of the VM health chart). */
type Filter = string;
type View = "table" | "grid";

const VM_STATUSES: Status[] = ["healthy", "warning", "unhealthy", "unreachable", "pending"];
const isFilter = (f: unknown): f is Filter =>
  f === "all" || f === "attention" || (typeof f === "string" && VM_STATUSES.some((s) => f === `vm:${s}`));

function matchesFilter(v: VMSummary, f: Filter): boolean {
  if (f === "attention") return needsAttention(v);
  if (f.startsWith("vm:")) return v.status === f.slice(3);
  return true;
}

function matchesSearch(v: VMSummary, q: string): boolean {
  if (!q) return true;
  return [v.name, v.subtitle, v.internal_ip, v.main_version, v.cluster_name, v.node]
    .some((x) => x && x.toLowerCase().includes(q));
}

/* ---------------------------------------------------------------- issue chips */

/** The top suggestion for a VM, as a chip; the VM page has the steps. */
function AdviceChip({ vm }: { vm: VMSummary }) {
  if (!vm.advice) return null;
  const more = vm.advice_count > 1 ? ` (+${vm.advice_count - 1} more)` : "";
  return (
    <span className="chip plain" title={`Suggested: ${vm.advice}${more}. On the VM page, click an affected pod (or What to do at the top) for the steps.`}>
      <Lightbulb size={13} aria-hidden /> {vm.advice_count}
    </span>
  );
}

/** One line under a VM card: what to do first. */
function AdviceLine({ vm }: { vm: VMSummary }) {
  if (!vm.advice) return null;
  return (
    <div className={`card-advice sev-${vm.advice_severity ?? "info"}`} title={vm.advice}>
      <Lightbulb size={16} aria-hidden />
      <span className="ellipsis">{vm.advice}</span>
      {vm.advice_count > 1 && <span className="faint">+{vm.advice_count - 1}</span>}
    </div>
  );
}

function IssueChips({ vm, max = 4, compact = false }: { vm: VMSummary; max?: number; compact?: boolean }) {
  if (!vm.reachable || !vm.node) {
    return (
      <span className="issues">
        <span className={`text-${vm.status} clamp`} style={{ fontWeight: 600 }} title={vm.error ?? vm.reason ?? ""}>
          {vm.reason}
        </span>
        {!compact && <AdviceChip vm={vm} />}
      </span>
    );
  }
  const c = vm.counts;
  const chips: { key: string; status: Status | null; text: string; title: string }[] = [];
  for (const cond of vm.bad_conditions) chips.push({ key: cond, status: "unhealthy", text: cond, title: `Node condition ${cond}` });
  if (c.services_unhealthy)
    chips.push({ key: "su", status: "unhealthy", text: `${c.services_unhealthy} svc unhealthy`, title: `${c.services_unhealthy} service(s) with failing pods or no ready replicas` });
  if (c.services_warning)
    chips.push({ key: "sw", status: "warning", text: `${c.services_warning} svc degraded`, title: `${c.services_warning} service(s) with fewer ready replicas than wanted, or pods with warnings` });
  if (c.pods_evicted)
    chips.push({ key: "ev", status: "evicted", text: `${c.pods_evicted} evicted`, title: `${c.pods_evicted} evicted pod(s)` });
  if (vm.version_drift.length)
    chips.push({
      key: "vd",
      status: null,
      text: `≠ ${vm.version_drift.length} version${vm.version_drift.length > 1 ? "s" : ""}`,
      title: vm.version_drift.map(driftText).join("\n"),
    });
  if (!chips.length) {
    // healthy, but maybe a note such as "Cordoned" or "High CPU (92%)"
    if (vm.reason && vm.reason !== "All healthy")
      return (
        <span className="issues">
          <span className="chip plain">{vm.reason}</span>
          {!compact && <AdviceChip vm={vm} />}
        </span>
      );
    if (!compact && vm.advice) return <span className="issues"><AdviceChip vm={vm} /></span>;
    return compact ? null : <span className="faint">—</span>;
  }
  const shown = chips.slice(0, max);
  return (
    <span className="issues">
      {shown.map((x) => (
        <span key={x.key} className={`chip ${x.status ? `s-${x.status}` : "plain"}`} title={x.title}>
          {x.text}
        </span>
      ))}
      {chips.length > max && (
        <span className="chip plain" title={chips.slice(max).map((x) => x.text).join(", ")}>
          +{chips.length - max}
        </span>
      )}
      {!compact && <AdviceChip vm={vm} />}
    </span>
  );
}

/** Amber when the VM's main version is not the one most VMs run. */
function VersionTag({ version, fleetVersion }: { version: string; fleetVersion: string | null }) {
  const differs = !!fleetVersion && version !== fleetVersion;
  return (
    <span className={`version-tag ${differs ? "drift" : ""}`} title={differs ? `Most VMs run ${ver(fleetVersion)}` : undefined}>
      {ver(version)}
    </span>
  );
}

/* ---------------------------------------------------------------- table view */

// Fixed widths (table-layout: fixed) so columns never jump while searching or filtering; Name and Issues share the rest.
const COLUMNS: { key: SortKey | null; label: string; className?: string; width?: number | string }[] = [
  { key: "name", label: "Name", width: "16%" },
  { key: "status", label: "Status", width: 160 },
  { key: "cpu", label: "CPU", width: 150 },
  { key: "memory", label: "Memory", width: 150 },
  { key: null, label: "Version", width: 140 },
  { key: "services", label: "Services", className: "num", width: 110 },
  { key: "pods", label: "Pods", className: "num", width: 85 },
  { key: "issues", label: "Issues" },
  { key: "checked", label: "Checked", width: 120 },
];

function SortHeader({ col, sort, dir, onSort }: { col: (typeof COLUMNS)[number]; sort: SortKey; dir: SortDir; onSort: (k: SortKey) => void }) {
  if (!col.key) return <th className={col.className}>{col.label}</th>;
  const active = sort === col.key;
  const Icon = !active ? ChevronsUpDown : dir === "asc" ? ChevronUp : ChevronDown;
  return (
    <th className={col.className} aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" onClick={() => onSort(col.key!)}>
        {col.label}
        <Icon size={13} className="sort-icon" aria-hidden />
      </button>
    </th>
  );
}

function VMTable({ vms, sort, dir, onSort, fleetVersion }: { vms: VMSummary[]; sort: SortKey; dir: SortDir; onSort: (k: SortKey) => void; fleetVersion: string | null }) {
  return (
    <div className="panel table-wrap" style={{ padding: 0 }}>
      <table className="vm-table">
        <colgroup>
          {COLUMNS.map((c) => (
            <col key={c.label} style={c.width ? { width: c.width } : undefined} />
          ))}
        </colgroup>
        <thead>
          <tr>
            {COLUMNS.map((c) => (
              <SortHeader key={c.label} col={c} sort={sort} dir={dir} onSort={onSort} />
            ))}
          </tr>
        </thead>
        <tbody>
          {vms.map((vm) => {
            const known = vm.reachable && vm.node;
            const sub = [vm.subtitle, vm.internal_ip].filter(Boolean).join(" · ");
            return (
              <tr key={vm.key} onClick={() => (window.location.hash = vmHref(vm))}>
                <td>
                  <a href={vmHref(vm)} className="vm-name ellipsis" title={vm.name} onClick={(e) => e.stopPropagation()}>
                    {vm.name}
                  </a>
                  {sub && <span className="vm-sub ellipsis" title={sub}>{sub}</span>}
                </td>
                <td>
                  <StatusBadge status={vm.status} title={vm.reason ?? undefined} />
                </td>
                <td>{known && vm.metrics_available ? <MiniMeter label="CPU" percent={vm.cpu_percent} /> : <span className="faint" title={known ? "metrics-server not installed" : undefined}>—</span>}</td>
                <td>{known && vm.metrics_available ? <MiniMeter label="Memory" percent={vm.memory_percent} /> : <span className="faint" title={known ? "metrics-server not installed" : undefined}>—</span>}</td>
                <td>{vm.main_version ? <VersionTag version={vm.main_version} fleetVersion={fleetVersion} /> : <span className="faint">—</span>}</td>
                <td className="num big-num">{known ? vm.counts.services : <span className="faint">—</span>}</td>
                <td className="num big-num">{known ? vm.counts.pods : <span className="faint">—</span>}</td>
                <td>
                  <IssueChips vm={vm} max={3} />
                </td>
                <td className="small muted" style={{ whiteSpace: "nowrap" }} title={vm.checked_at ?? ""}>
                  {timeAgo(vm.checked_at)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/* ---------------------------------------------------------------- grid view */

function VMCard({ vm, fleetVersion }: { vm: VMSummary; fleetVersion: string | null }) {
  const n = vm.counts;
  const known = vm.reachable && vm.node;
  const sub = [vm.subtitle, vm.internal_ip].filter(Boolean).join(" · ");
  return (
    <a className={`card vm-card s-${vm.status}`} href={vmHref(vm)}>
      <header className="card-head">
        <div className="card-title-wrap">
          <h3 className="card-title" title={vm.name}>
            {vm.name}
          </h3>
          <div className="card-sub ellipsis" title={sub}>
            {sub || " "}
          </div>
        </div>
        <StatusBadge status={vm.status} />
      </header>

      {known ? (
        <>
          {vm.metrics_available ? (
            <div className="card-meters">
              <Meter label="CPU" percent={vm.cpu_percent} />
              <Meter label="Memory" percent={vm.memory_percent} />
            </div>
          ) : (
            <div className="small faint">CPU / memory: metrics-server not installed</div>
          )}
          <IssueChips vm={vm} compact />
          <AdviceLine vm={vm} />
        </>
      ) : (
        <>
          <div className="card-reason">
            <StatusIcon status={vm.status} />
            <span>{vm.reason}</span>
          </div>
          {vm.error && (
            <div className="card-error" title={vm.error}>
              <div className="clamp">{vm.error}</div>
            </div>
          )}
          <AdviceLine vm={vm} />
        </>
      )}

      {known && (
        <div className="card-stats">
          <div className="card-stat">
            <span className="card-stat-label">Version</span>
            {vm.main_version ? <VersionTag version={vm.main_version} fleetVersion={fleetVersion} /> : <span className="faint">—</span>}
          </div>
          <div className="card-stat">
            <span className="card-stat-label">Services</span>
            <span className="card-stat-value">{n.services}</span>
          </div>
          <div className="card-stat">
            <span className="card-stat-label">Pods</span>
            <span className="card-stat-value">{n.pods}</span>
          </div>
        </div>
      )}
      <footer className="card-foot">
        <span className="faint small">checked {timeAgo(vm.checked_at)}</span>
      </footer>
    </a>
  );
}

/* ---------------------------------------------------------------- summary */

function Summary({ vms, filter, setFilter, fleetVersion }: { vms: VMSummary[]; filter: Filter; setFilter: (f: Filter) => void; fleetVersion: string | null }) {
  const by = (s: Status) => vms.filter((v) => v.status === s).length;
  const vmSlices: Slice[] = (["healthy", "warning", "unhealthy", "unreachable", "pending"] as Status[]).map((s) => ({
    key: `vm:${s}`,
    label: STATUS_LABEL[s],
    value: by(s),
    status: s,
  }));

  const sum = (f: (v: VMSummary) => number) => vms.reduce((n, v) => n + f(v), 0);

  const reachable = vms.filter((v) => v.reachable && v.node);
  const services = sum((v) => v.counts.services);
  const svcBad = sum((v) => v.counts.services_unhealthy);
  const svcWarn = sum((v) => v.counts.services_warning);
  const drifting = vms.filter((v) => v.version_drift.length > 0).length;
  const withMetrics = reachable.filter((v) => v.metrics_available);
  const top = (f: (v: VMSummary) => number | null) =>
    withMetrics.reduce<VMSummary | null>((best, v) => ((f(v) ?? -1) > (best ? f(best) ?? -1 : -1) ? v : best), null);
  const topCpu = top((v) => v.cpu_percent);
  const topMem = top((v) => v.memory_percent);

  return (
    <section className="summary">
      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">VM health</h2>
        </div>
        <Donut
          big
          size={230}
          slices={vmSlices}
          centerLabel={vms.length === 1 ? "VM" : "VMs"}
          unit={["VM", "VMs"]}
          selected={filter.startsWith("vm:") ? filter : null}
          onSelect={(k) => setFilter(k ?? "all")}
          hideZero={["vm:pending"]}
        />
      </div>
      <div className="panel">
        <div className="panel-head">
          <h2 className="panel-title">At a glance</h2>
        </div>
        <div className="kpis">
          <div className="kpi">
            <div className="kpi-label">
              <Layers size={16} aria-hidden /> Services
            </div>
            <div className="kpi-value">{services}</div>
            <div className="kpi-sub">
              {svcBad || svcWarn ? (
                <>
                  {svcBad > 0 && <span className="text-unhealthy">{svcBad} unhealthy</span>}
                  {svcBad > 0 && svcWarn > 0 && " · "}
                  {svcWarn > 0 && <span className="text-warning">{svcWarn} degraded</span>}
                </>
              ) : (
                "all running"
              )}
            </div>
          </div>
          <div className="kpi">
            <div className="kpi-label">
              <GitCompareArrows size={16} aria-hidden /> Main version
            </div>
            <div className="kpi-value">
              <span className="version-tag big">{ver(fleetVersion)}</span>
            </div>
            <div className="kpi-sub">
              {drifting ? (
                <button type="button" className="btn link small" onClick={() => setFilter("attention")} title="Show VMs that need attention">
                  {drifting} VM{drifting > 1 ? "s" : ""} with differing services
                </button>
              ) : (
                "same services on every VM"
              )}
            </div>
          </div>
          <div className="kpi">
            <div className="kpi-label">
              <Cpu size={16} aria-hidden /> Highest CPU
            </div>
            <div className="kpi-value">{topCpu?.cpu_percent != null ? `${Math.round(topCpu.cpu_percent)}%` : "n/a"}</div>
            <div className="kpi-sub ellipsis" title={topCpu?.name}>
              {topCpu ? <a href={vmHref(topCpu)}>{topCpu.name}</a> : "no metrics"}
            </div>
          </div>
          <div className="kpi">
            <div className="kpi-label">
              <MemoryStick size={16} aria-hidden /> Highest memory
            </div>
            <div className="kpi-value">{topMem?.memory_percent != null ? `${Math.round(topMem.memory_percent)}%` : "n/a"}</div>
            <div className="kpi-sub ellipsis" title={topMem?.name}>
              {topMem ? <a href={vmHref(topMem)}>{topMem.name}</a> : "no metrics"}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

/* ---------------------------------------------------------------- page */

interface Props {
  overview: OverviewData | null;
  onAddVM: () => void;
}

export function OverviewPage({ overview, onAddVM }: Props) {
  const changes = usePolling(api.changes, 30_000);
  const [storedFilter, setFilter] = usePersistent<Filter>("vmFilter", "all");
  const filter = isFilter(storedFilter) ? storedFilter : "all"; // ignore values saved by older versions
  const [sort, setSort] = usePersistent<SortKey>("vmSort", "status");
  const [dir, setDir] = usePersistent<SortDir>("vmSortDir", "desc");
  const [view, setView] = usePersistent<View>("vmView", "table");
  const [search, setSearch] = useState("");
  const [allChanges, setAllChanges] = useState(false);

  const vms = overview?.vms ?? [];
  const fleetVersion = useMemo(() => mostCommon(vms.filter((v) => v.reachable && v.node).map((v) => v.main_version)), [vms]);
  const q = search.trim().toLowerCase();
  const shown = useMemo(
    () => sortVMs(vms.filter((v) => matchesFilter(v, filter) && matchesSearch(v, q)), sort, dir),
    [vms, filter, q, sort, dir],
  );

  if (!overview) return <p className="muted pad">Loading…</p>;
  if (!vms.length) {
    return (
      <div className="empty">
        <h2>No VMs yet</h2>
        <p className="muted">Add a VM by uploading its kubeconfig file or pasting the kubeconfig text.</p>
        <p>
          <button className="btn primary" onClick={onAddVM} disabled={overview.demo}>
            <Plus size={15} aria-hidden /> Add VM
          </button>
        </p>
        <p className="muted small">
          You can also put kubeconfig files in the app's <code>kubeconfigs/</code> folder. To try the dashboard without
          clusters, run <code>start.bat --demo</code>.
        </p>
        <p className="faint small">Currently looking in: {overview.kubeconfig_sources.join(", ") || "nothing"}</p>
      </div>
    );
  }

  const onSort = (k: SortKey) => {
    if (k === sort) setDir(dir === "asc" ? "desc" : "asc");
    else {
      setSort(k);
      setDir(defaultDir(k));
    }
  };
  const sliceFilter = filter.includes(":");
  const sliceLabel = `${STATUS_LABEL[filter.slice(3) as Status]} VMs`;
  const changeList = changes.data ?? [];
  // A change opens its VM, and a pod change opens that pod on it. In a cluster of several VMs the change
  // of a node opens that node's VM; any other change opens the cluster's first VM.
  const changeLink = (c: Change) => {
    const inCluster = vms.filter((v) => v.cluster_id === c.cluster_id);
    const vm = (c.kind === "node" && inCluster.find((v) => v.node === c.name)) || inCluster[0];
    if (!vm) return undefined;
    return vmHref(vm, c.kind === "pod" ? c.name : undefined);
  };

  return (
    <>
      <Summary vms={vms} filter={filter} setFilter={setFilter} fleetVersion={fleetVersion} />

      <section style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div className="section-bar">
          <div className="toolbar">
            <h2 className="section-title">
              VMs <span className="count">{shown.length === vms.length ? vms.length : `${shown.length} of ${vms.length}`}</span>
            </h2>
            <div className="segmented" role="group" aria-label="Filter VMs">
              <button type="button" aria-pressed={filter === "all"} onClick={() => setFilter("all")}>
                All
              </button>
              <button type="button" aria-pressed={filter === "attention"} onClick={() => setFilter("attention")}>
                Needs attention
              </button>
            </div>
            {sliceFilter && (
              <button type="button" className="chip plain" onClick={() => setFilter("all")} title="Clear filter">
                {sliceLabel} <X size={13} aria-hidden />
              </button>
            )}
          </div>
          <div className="toolbar">
            <label className="search">
              <Search size={14} aria-hidden />
              <input className="input" type="search" placeholder="Search name, IP, version…" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search VMs" />
            </label>
            <select className="select" value={sort} onChange={(e) => { const k = e.target.value as SortKey; setSort(k); setDir(defaultDir(k)); }} aria-label="Sort by">
              {(Object.keys(SORT_LABEL) as SortKey[]).map((k) => (
                <option key={k} value={k}>
                  Sort: {SORT_LABEL[k]}
                </option>
              ))}
            </select>
            <button type="button" className="btn" style={{ height: 36 }} onClick={() => setDir(dir === "asc" ? "desc" : "asc")} title={dir === "asc" ? "Ascending" : "Descending"} aria-label={`Sort direction: ${dir === "asc" ? "ascending" : "descending"}`}>
              {dir === "asc" ? <ArrowUpNarrowWide size={15} aria-hidden /> : <ArrowDownWideNarrow size={15} aria-hidden />}
            </button>
            <div className="segmented" role="group" aria-label="Layout">
              <button type="button" aria-pressed={view === "table"} onClick={() => setView("table")} title="Table">
                <Rows3 size={15} aria-hidden /> Table
              </button>
              <button type="button" aria-pressed={view === "grid"} onClick={() => setView("grid")} title="Cards">
                <LayoutGrid size={15} aria-hidden /> Cards
              </button>
            </div>
          </div>
        </div>

        {shown.length === 0 ? (
          <div className="panel empty-inline">
            {q ? "No VM matches your search." : filter === "attention" ? "Nothing needs attention: every VM is healthy." : "No VMs in this category."}
          </div>
        ) : view === "table" ? (
          <VMTable vms={shown} sort={sort} dir={dir} onSort={onSort} fleetVersion={fleetVersion} />
        ) : (
          <div className="grid vms-grid">
            {shown.map((vm) => (
              <VMCard key={vm.key} vm={vm} fleetVersion={fleetVersion} />
            ))}
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Recent changes</h2>
          {changeList.length > 6 && (
            <button type="button" className="btn link small" onClick={() => setAllChanges(!allChanges)}>
              {allChanges ? "Show less" : `Show all ${changeList.length}`}
            </button>
          )}
        </div>
        {changes.error && <div className="error-box">{changes.error}</div>}
        <ChangesList changes={allChanges ? changeList : changeList.slice(0, 6)} showCluster linkFor={changeLink} />
      </section>
    </>
  );
}
