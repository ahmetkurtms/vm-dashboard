import { ArrowDownWideNarrow, ArrowUpNarrowWide, ChevronDown, ChevronUp, ChevronsUpDown, Lightbulb, Plus, Search, Trash2, X } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { api } from "../api";
import { Donut, type Slice } from "../components/Donut";
import { MiniMeter } from "../components/Meter";
import { StatusBadge } from "../components/StatusBadge";
import { usePersistent } from "../hooks";
import { mostCommon, STATUS_LABEL, timeAgo, ver } from "../format";
import type { KeyVersion, Overview as OverviewData, Status, VMSummary } from "../types";
import { defaultDir, needsAttention, SORT_LABEL, sortVMs, type SortDir, type SortKey } from "../vmSort";

/** A VM's page; with `pod` ("namespace/name") the page opens with that pod's side panel. */
export const vmHref = (vm: { cluster_id: string; node: string | null }, pod?: string) =>
  `#/vm/${encodeURIComponent(vm.cluster_id)}/${encodeURIComponent(vm.node ?? "_")}${pod ? `?pod=${encodeURIComponent(pod)}` : ""}`;

/** "all", "attention" or "vm:<status>" (a slice of the VM health chart). */
type Filter = string;

/** A VM is only ever one of these: warnings on it show as issues, not as its status. Warning: its only unhealthy
 * services are outside the critical namespaces (team-autocu). */
const VM_STATUSES: Status[] = ["healthy", "unhealthy", "warning", "unreachable", "pending"];
const isFilter = (f: unknown): f is Filter =>
  f === "all" || f === "attention" || (typeof f === "string" && VM_STATUSES.some((s) => f === `vm:${s}`));

function matchesFilter(v: VMSummary, f: Filter): boolean {
  if (f === "attention") return needsAttention(v);
  if (f.startsWith("vm:")) return v.status === f.slice(3);
  return true;
}

function matchesSearch(v: VMSummary, q: string): boolean {
  if (!q) return true;
  return [v.name, v.subtitle, v.internal_ip, v.main_version, v.cluster_name, v.node, ...v.key_versions.map((k) => k.version)]
    .some((x) => x && x.toLowerCase().includes(q));
}

/* ---------------------------------------------------------------- issue chips */

/** The suggestions for a cluster: a bulb and their number, in a column of its own (the steps are on its page). */
function SuggestionCell({ vm }: { vm: VMSummary }) {
  if (!vm.advice || !vm.advice_count) return <span className="faint">—</span>;
  const more = vm.advice_count > 1 ? `\n+${vm.advice_count - 1} more` : "";
  return (
    <span className={`suggestion sev-${vm.advice_severity ?? "info"}`} title={`${vm.advice}${more}\nOpen the cluster for the steps.`}>
      <Lightbulb size={14} aria-hidden /> {vm.advice_count}
    </span>
  );
}

/** "DiskPressure" -> "Disk pressure", "PIDPressure" -> "PID pressure", "NetworkUnavailable" -> "Network unavailable". */
const conditionName = (c: string) =>
  c
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/([A-Z])([A-Z][a-z])/g, "$1 $2")
    .replace(/ ([A-Z])([a-z])/g, (_, x: string, y: string) => ` ${x.toLowerCase()}${y}`);

function IssueChips({ vm, evictedLimit, critical, max = 4 }: { vm: VMSummary; evictedLimit: number; critical: string[]; max?: number }) {
  if (!vm.reachable || !vm.node) {
    return (
      <span className="issues">
        <span className={`text-${vm.status} clamp`} style={{ fontWeight: 500 }} title={vm.error ?? vm.reason ?? ""}>
          {vm.reason}
        </span>
        {!vm.reachable && vm.kubeconfig_renewing && (
          <span className="faint small" title="The kubeconfig may have expired: the VM is checked again with the new one">
            getting a new kubeconfig…
          </span>
        )}
        {!vm.reachable && !vm.kubeconfig_renewing && vm.kubeconfig_confirmed_at && (
          <span className="faint small" title={`Navify confirmed this VM's kubeconfig ${timeAgo(vm.kubeconfig_confirmed_at)}`}>
            kubeconfig is fine
          </span>
        )}
      </span>
    );
  }
  const c = vm.counts;
  const chips: { key: string; status: Status | null; text: string; title: string }[] = [];
  for (const cond of vm.bad_conditions) chips.push({ key: cond, status: "unhealthy", text: conditionName(cond), title: `Node condition ${cond}` });
  // unhealthy services in the critical namespaces (team-autocu) make the cluster unhealthy; elsewhere only a warning
  const where = critical.length ? critical.join(", ") : "";
  if (c.services_unhealthy_critical)
    chips.push({
      key: "su",
      status: "unhealthy",
      text: "Unhealthy services",
      title: `${c.services_unhealthy_critical} ${where ? `${where} ` : ""}service(s) with failing pods or no ready replicas: this makes the cluster unhealthy`,
    });
  const otherUnhealthy = c.services_unhealthy - c.services_unhealthy_critical;
  if (otherUnhealthy)
    chips.push({
      key: "so",
      status: "warning",
      text: "Other unhealthy services",
      title: `${otherUnhealthy} service(s) outside ${where} with failing pods or no ready replicas: only a warning for the cluster`,
    });
  if (c.services_warning)
    chips.push({ key: "sw", status: "warning", text: "Degraded services", title: `${c.services_warning} service(s) with fewer ready replicas than wanted, or pods with warnings` });
  if (c.pods_evicted) {
    const tooMany = c.pods_evicted >= evictedLimit; // this alone makes the cluster unhealthy
    chips.push({
      key: "ev",
      status: tooMany ? "unhealthy" : "evicted",
      text: "Evicted pods",
      title: `${c.pods_evicted} evicted pod(s)${tooMany ? `: ${evictedLimit} or more make a cluster unhealthy` : ""}`,
    });
  }
  // versions that differ from most clusters are not listed here: often intended, and the cluster's page shows them
  if (!chips.length) {
    // healthy, but maybe a note such as "Cordoned" or "High CPU (92%)"
    if (vm.reason && vm.reason !== "All healthy")
      return (
        <span className="issues">
          <span className="chip plain">{vm.reason}</span>
        </span>
      );
    return <span className="faint">—</span>;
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
    </span>
  );
}

/** Amber when the VM's main version is not the one most VMs run. */
function VersionTag({ version, fleetVersion }: { version: string; fleetVersion: string | null }) {
  const differs = !!fleetVersion && version !== fleetVersion;
  return (
    <span className={`version-tag ${differs ? "drift" : ""}`} title={differs ? `Most clusters run ${ver(fleetVersion)}` : undefined}>
      {ver(version)}
    </span>
  );
}

/** One of the versions shown at the top of a VM page (e.g. Software Version); amber when most VMs run another. */
function KeyVersionTag({ k }: { k: KeyVersion | undefined }) {
  if (!k || !k.found) return <span className="faint" title={k ? `${k.service} is not running on this cluster` : undefined}>—</span>;
  return (
    <span className={`version-tag ${k.usual ? "drift" : ""}`} title={`${k.service}${k.usual ? `\nMost clusters run ${ver(k.usual)}` : ""}`}>
      {ver(k.version)}
    </span>
  );
}

/** The version shown for a VM: its key versions when the config names some, else its main version. */
function VersionCells({ vm, labels, fleetVersion, cell }: { vm: VMSummary; labels: string[]; fleetVersion: string | null; cell: (label: string, body: ReactNode) => ReactNode }) {
  const known = vm.reachable && vm.node;
  if (!labels.length)
    return <>{cell("Version", vm.main_version ? <VersionTag version={vm.main_version} fleetVersion={fleetVersion} /> : <span className="faint">—</span>)}</>;
  return <>{labels.map((l) => cell(l, known ? <KeyVersionTag k={vm.key_versions.find((k) => k.label === l)} /> : <span className="faint">—</span>))}</>;
}

/* ---------------------------------------------------------------- table view */

// Fixed widths (table-layout: fixed) so columns never jump while searching or filtering. They are shares of the
// width, so the columns spread evenly on any screen; Name takes what is left. "mid" columns are centred.
type Column = { key: SortKey | null; label: string; className?: string; width?: number | string };
const columns = (versionLabels: string[], selectable: boolean): Column[] => [
  { key: null, label: "#", className: "row-num", width: "3%" },
  ...(selectable ? [{ key: null, label: "Select", className: "select-cell", width: "2.5%" }] : []),
  { key: "name", label: "Name" },
  { key: "status", label: "Status", className: "mid", width: "8.5%" },
  { key: "cpu", label: "CPU", className: "mid", width: "8.5%" },
  { key: "memory", label: "Memory", className: "mid", width: "8.5%" },
  ...(versionLabels.length ? versionLabels : ["Version"]).map((label) => ({ key: null, label, className: "mid", width: "10%" })),
  { key: "services", label: "Services", className: "mid", width: "6.5%" },
  { key: "pods", label: "Pods", className: "mid", width: "5.5%" },
  { key: "issues", label: "Issues", width: "18.5%" },
  { key: null, label: "Suggestions", className: "mid", width: "6.5%" },
  { key: "checked", label: "Checked", width: "7%" },
];

function SortHeader({ col, sort, dir, onSort }: { col: Column; sort: SortKey; dir: SortDir; onSort: (k: SortKey) => void }) {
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

interface ListProps {
  vms: VMSummary[];
  fleetVersion: string | null;
  versionLabels: string[];
  evictedLimit: number;
  critical: string[]; // config: critical_namespaces
  selectable: boolean; // some cluster can be removed from the app (its kubeconfig is in the app's folder)
  selected: Set<string>;
  onSelect: (keys: string[], on: boolean) => void;
}

const NOT_REMOVABLE = "Comes from a kubeconfig the app did not add (listed in config.yaml): remove it there";

function VMTable({ vms, sort, dir, onSort, fleetVersion, versionLabels, evictedLimit, critical, selectable, selected, onSelect }: ListProps & { sort: SortKey; dir: SortDir; onSort: (k: SortKey) => void }) {
  const COLUMNS = columns(versionLabels, selectable);
  const removable = vms.filter((v) => v.kubeconfig_file).map((v) => v.key);
  const picked = removable.filter((k) => selected.has(k)).length;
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
            {COLUMNS.map((c) =>
              c.label === "Select" ? (
                <th key={c.label} className={c.className}>
                  <input
                    type="checkbox"
                    aria-label="Select every cluster that can be removed"
                    checked={removable.length > 0 && picked === removable.length}
                    ref={(el) => {
                      if (el) el.indeterminate = picked > 0 && picked < removable.length;
                    }}
                    disabled={!removable.length}
                    onChange={(e) => onSelect(removable, e.target.checked)}
                  />
                </th>
              ) : (
                <SortHeader key={c.label} col={c} sort={sort} dir={dir} onSort={onSort} />
              ),
            )}
          </tr>
        </thead>
        <tbody>
          {vms.map((vm, i) => {
            const known = vm.reachable && vm.node;
            return (
              <tr key={vm.key} onClick={() => (window.location.hash = vmHref(vm))} className={selected.has(vm.key) ? "picked" : undefined}>
                <td className="row-num">{i + 1}</td>
                {selectable && (
                  <td className="select-cell" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      aria-label={`Select ${vm.name}`}
                      checked={selected.has(vm.key)}
                      disabled={!vm.kubeconfig_file}
                      title={vm.kubeconfig_file ? undefined : NOT_REMOVABLE}
                      onChange={(e) => onSelect([vm.key], e.target.checked)}
                    />
                  </td>
                )}
                <td>
                  {/* the name only (its node and IP are on its page); long names wrap instead of being cut off */}
                  <a href={vmHref(vm)} className="vm-name" onClick={(e) => e.stopPropagation()}>
                    {vm.name}
                  </a>
                </td>
                <td className="mid">
                  <StatusBadge status={vm.status} title={vm.reason ?? undefined} />
                </td>
                <td className="mid">{known && vm.metrics_available ? <MiniMeter label="CPU" percent={vm.cpu_percent} /> : <span className="faint" title={known ? "metrics-server not installed" : undefined}>—</span>}</td>
                <td className="mid">{known && vm.metrics_available ? <MiniMeter label="Memory" percent={vm.memory_percent} /> : <span className="faint" title={known ? "metrics-server not installed" : undefined}>—</span>}</td>
                <VersionCells vm={vm} labels={versionLabels} fleetVersion={fleetVersion} cell={(l, body) => <td key={l} className="mid">{body}</td>} />
                <td className="mid big-num">{known ? vm.counts.services : <span className="faint">—</span>}</td>
                <td className="mid big-num">{known ? vm.counts.pods : <span className="faint">—</span>}</td>
                <td>
                  <IssueChips vm={vm} evictedLimit={evictedLimit} critical={critical} max={2} />
                </td>
                <td className="mid">
                  <SuggestionCell vm={vm} />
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

/* ---------------------------------------------------------------- summary */

/** Cluster health in one short strip: a small donut, then one clickable tile per status. */
function Summary({ vms, filter, setFilter }: { vms: VMSummary[]; filter: Filter; setFilter: (f: Filter) => void }) {
  const by = (s: Status) => vms.filter((v) => v.status === s).length;
  const vmSlices: Slice[] = VM_STATUSES.map((s) => ({
    key: `vm:${s}`,
    label: STATUS_LABEL[s],
    value: by(s),
    status: s,
  }));

  return (
    <section className="panel health-strip">
      <h2 className="panel-title">Cluster health</h2>
      <Donut
        row
        size={116}
        slices={vmSlices}
        centerLabel={vms.length === 1 ? "cluster" : "clusters"}
        unit={["cluster", "clusters"]}
        selected={filter.startsWith("vm:") ? filter : null}
        onSelect={(k) => setFilter(k ?? "all")}
        hideZero={["vm:pending"]}
      />
    </section>
  );
}

/* ---------------------------------------------------------------- page */

interface Props {
  overview: OverviewData | null;
  onAddVM: () => void;
  onRemoved: () => void; // clusters were removed: reload the overview
}

export function OverviewPage({ overview, onAddVM, onRemoved }: Props) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const [storedFilter, setFilter] = usePersistent<Filter>("vmFilter", "all");
  const filter = isFilter(storedFilter) ? storedFilter : "all"; // ignore values saved by older versions
  const [sort, setSort] = usePersistent<SortKey>("vmSort", "status");
  const [dir, setDir] = usePersistent<SortDir>("vmSortDir", "desc");
  const [search, setSearch] = useState("");

  const vms = overview?.vms ?? [];
  const fleetVersion = useMemo(() => mostCommon(vms.filter((v) => v.reachable && v.node).map((v) => v.main_version)), [vms]);
  // the key versions the config names (e.g. Software Version, Language Pack Version); every VM has the same labels
  const versionLabels = useMemo(() => vms.find((v) => v.key_versions.length)?.key_versions.map((k) => k.label) ?? [], [vms]);
  const evictedLimit = overview?.evicted_unhealthy_count ?? 10;
  const critical = overview?.critical_namespaces ?? [];
  const q = search.trim().toLowerCase();
  const shown = useMemo(
    () => sortVMs(vms.filter((v) => matchesFilter(v, filter) && matchesSearch(v, q)), sort, dir),
    [vms, filter, q, sort, dir],
  );

  if (!overview) return <p className="muted pad">Loading…</p>;
  if (!vms.length) {
    return (
      <div className="empty">
        <h2>No clusters yet</h2>
        <p className="muted">Add one by uploading its kubeconfig file or pasting the kubeconfig text.</p>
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
  const onSelect = (keys: string[], on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      for (const k of keys) on ? next.add(k) : next.delete(k);
      return next;
    });
  // only what is on screen and can be removed counts as picked (a filter may hide earlier picks)
  const picked = shown.filter((v) => selected.has(v.key) && v.kubeconfig_file);
  const selectable = !overview.demo && vms.some((v) => v.kubeconfig_file);

  /** Removes the kubeconfig file of each picked cluster, as the VM page's Remove VM does. Every cluster from
   *  the same file goes with it, so the confirmation names them all. */
  async function removePicked() {
    const files = [...new Set(picked.map((v) => v.kubeconfig_file!))];
    const going = vms.filter((v) => v.kubeconfig_file && files.includes(v.kubeconfig_file));
    const extra = going.filter((v) => !selected.has(v.key));
    const what = `Remove ${going.length === 1 ? "this cluster" : `these ${going.length} clusters`}?\n\n${going.map((v) => v.name).join("\n")}`;
    const also = extra.length
      ? `\n\n${extra.map((v) => v.name).join(", ")} ${extra.length === 1 ? "comes" : "come"} from the same kubeconfig file as a selected one, so ${extra.length === 1 ? "it goes" : "they go"} too.`
      : "";
    const where = `\n\nThis deletes ${files.length === 1 ? `kubeconfigs/${files[0]}` : `${files.length} files in kubeconfigs/`} and their history. Add them again to bring them back.`;
    if (!window.confirm(what + also + where)) return;
    setRemoving(true);
    setRemoveError(null);
    const failed: string[] = [];
    for (const file of files) {
      const one = going.find((v) => v.kubeconfig_file === file)!;
      try {
        await api.removeCluster(one.cluster_id);
      } catch (e) {
        failed.push(`${file}: ${e instanceof Error ? e.message : String(e)}`);
      }
    }
    setRemoving(false);
    setSelected(new Set());
    if (failed.length) setRemoveError(failed.join("\n"));
    onRemoved();
  }

  const sliceFilter = filter.includes(":");
  const sliceLabel = `${STATUS_LABEL[filter.slice(3) as Status]} clusters`;
  return (
    <>
      <Summary vms={vms} filter={filter} setFilter={setFilter} />

      <section style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div className="section-bar">
          <div className="toolbar">
            <h2 className="section-title">
              Clusters <span className="count">{shown.length === vms.length ? vms.length : `${shown.length} of ${vms.length}`}</span>
            </h2>
            <div className="segmented" role="group" aria-label="Filter clusters">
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
            {picked.length > 0 && (
              <span className="selection-bar">
                <span className="tabular">{picked.length} selected</span>
                <button type="button" className="btn small-btn danger" onClick={removePicked} disabled={removing}>
                  <Trash2 size={15} aria-hidden /> {removing ? "Removing…" : "Remove"}
                </button>
                <button type="button" className="btn link" onClick={() => setSelected(new Set())} disabled={removing}>
                  Clear
                </button>
              </span>
            )}
          </div>
          <div className="toolbar">
            <label className="search">
              <Search size={14} aria-hidden />
              <input className="input" type="search" placeholder="Search name, IP, version…" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search clusters" />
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
          </div>
        </div>

        {removeError && <div className="error-box" style={{ whiteSpace: "pre-line" }}>Could not remove: {removeError}</div>}
        {shown.length === 0 ? (
          <div className="panel empty-inline">
            {q ? "No cluster matches your search." : filter === "attention" ? "Nothing needs attention: every cluster is healthy." : "No clusters in this category."}
          </div>
        ) : (
          <VMTable
            vms={shown}
            sort={sort}
            dir={dir}
            onSort={onSort}
            fleetVersion={fleetVersion}
            versionLabels={versionLabels}
            evictedLimit={evictedLimit}
            critical={critical}
            selectable={selectable}
            selected={selected}
            onSelect={onSelect}
          />
        )}
      </section>
    </>
  );
}
