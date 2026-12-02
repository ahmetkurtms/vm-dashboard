import { api, usePolling } from "../api";
import { ChangesList } from "../components/Lists";
import { Meter } from "../components/Meter";
import { StatusBadge } from "../components/StatusBadge";
import { byName, driftText, isProblem, timeAgo, ver } from "../format";
import type { Overview as OverviewData, Status, VMSummary } from "../types";

export const vmHref = (vm: { cluster_id: string; node: string | null }) =>
  `#/vm/${encodeURIComponent(vm.cluster_id)}/${encodeURIComponent(vm.node ?? "_")}`;

function Stat({ label, value, tone }: { label: string; value: number; tone?: Status }) {
  return (
    <div className="stat">
      <div className={`stat-value ${value > 0 && tone ? `text-${tone}` : ""}`}>{value}</div>
      <div className="stat-label">{label}</div>
    </div>
  );
}

function VMCard({ vm }: { vm: VMSummary }) {
  const n = vm.counts;
  const known = vm.reachable && vm.node;
  return (
    <a className={`card vm-card border-${vm.status}`} href={vmHref(vm)}>
      <header className="card-head">
        <div className="card-title-wrap">
          <h3 className="card-title vm-title" title={vm.name}>
            {vm.name}
          </h3>
          <div className="muted small">
            {[vm.subtitle, vm.internal_ip, vm.server_version].filter(Boolean).join(" · ") || " "}
          </div>
        </div>
        <StatusBadge status={vm.status} />
      </header>

      <div className={`reason text-${vm.status} clamp`} title={vm.reason ?? ""}>
        {vm.reason}
      </div>
      {vm.advice && (
        <div className={`advice small sev-${vm.advice_severity}`} title={vm.advice}>
          <span aria-hidden>💡</span> <span className="clamp">{vm.advice}</span>
          {vm.advice_count > 1 && <span className="muted"> +{vm.advice_count - 1} more</span>}
        </div>
      )}
      {vm.error && (
        <div className="error-box small" title={vm.error}>
          <div className="clamp">{vm.error}</div>
        </div>
      )}

      {known && (
        <>
          {vm.metrics_available ? (
            <div className="meters">
              <Meter label="CPU" percent={vm.cpu_percent} />
              <Meter label="Memory" percent={vm.memory_percent} />
            </div>
          ) : (
            <div className="muted small">CPU/memory: metrics-server not installed</div>
          )}
          <div className="vm-version">
            <span className="muted small">Version</span>
            <span className="version-tag">{ver(vm.main_version)}</span>
            {vm.version_drift.length > 0 && (
              <span
                className="drift-note small"
                title={vm.version_drift.map(driftText).join("\n")}
              >
                ≠ {vm.version_drift.length === 1 ? "1 service differs" : `${vm.version_drift.length} services differ`} from other VMs
              </span>
            )}
          </div>
          <div className="stats">
            <Stat label="services" value={n.services} />
            <Stat label="pods" value={n.pods} />
            <Stat label="unhealthy" value={n.pods_unhealthy} tone="unhealthy" />
            <Stat label="warning" value={n.pods_warning} tone="warning" />
            <Stat label="evicted" value={n.pods_evicted} tone="evicted" />
          </div>
        </>
      )}
      <div className="muted small card-foot">
        checked {timeAgo(vm.checked_at)}
        {vm.latency_ms != null && ` · API ${vm.latency_ms} ms`}
      </div>
    </a>
  );
}

interface Props {
  overview: OverviewData | null;
  onlyProblems: boolean;
  onAddVM: () => void;
}

export function OverviewPage({ overview, onlyProblems, onAddVM }: Props) {
  const changes = usePolling(api.changes, 30_000);

  if (!overview) return <p className="muted pad">Loading…</p>;
  if (!overview.vms.length) {
    return (
      <div className="empty">
        <h2>No VMs yet</h2>
        <p>Add a VM by uploading its kubeconfig file or pasting the kubeconfig text.</p>
        <p>
          <button className="btn primary" onClick={onAddVM}>
            + Add VM
          </button>
        </p>
        <p className="muted small">
          You can also put kubeconfig files in the app's <code>kubeconfigs/</code> folder. To try the dashboard without
          clusters, run <code>start.bat --demo</code>.
        </p>
        <p className="muted small">Currently looking in: {overview.kubeconfig_sources.join(", ") || "nothing"}</p>
      </div>
    );
  }

  const vms = [...overview.vms].sort(byName);
  const shown = onlyProblems
    ? vms.filter((v) => isProblem(v.status) || v.counts.pods_evicted > 0 || v.counts.pods_warning > 0 || v.version_drift.length > 0)
    : vms;

  const by = (s: Status) => vms.filter((v) => v.status === s).length;
  const evicted = vms.reduce((n, v) => n + v.counts.pods_evicted, 0);
  const drifting = vms.filter((v) => v.version_drift.length > 0).length;

  return (
    <>
      <section className="summary-row">
        <strong className="summary-total">{vms.length === 1 ? "1 VM" : `${vms.length} VMs`}</strong>
        <StatusBadge status="healthy" label={`${by("healthy")} healthy`} />
        <StatusBadge status="warning" label={`${by("warning")} warning`} />
        <StatusBadge status="unhealthy" label={`${by("unhealthy")} unhealthy`} />
        <StatusBadge status="unreachable" label={`${by("unreachable")} unreachable`} />
        <StatusBadge status="evicted" label={`${evicted} evicted pods`} />
        {drifting > 0 && <span className="drift-note">≠ {drifting} VM(s) with different service versions</span>}
      </section>

      <section className="grid vms-grid">
        {shown.map((vm) => (
          <VMCard key={vm.key} vm={vm} />
        ))}
        {shown.length === 0 && <p className="muted">No problems: every VM is healthy.</p>}
      </section>

      <section className="panel">
        <h2 className="section-title">Recent changes (all VMs)</h2>
        {changes.error && <div className="error-box">{changes.error}</div>}
        <ChangesList changes={changes.data ?? []} showCluster />
      </section>
    </>
  );
}
