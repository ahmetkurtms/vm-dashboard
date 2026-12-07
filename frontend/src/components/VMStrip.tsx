import { bytes, cores, ver } from "../format";
import type { StatusWord } from "../format";
import type { VMDetail } from "../types";
import { Donut, type Slice } from "./Donut";
import { MiniMeter } from "./Meter";
import { StatusIcon } from "./StatusBadge";
import { VersionDifferences } from "./VersionDifferences";

interface Props {
  vm: VMDetail;
  podSlices: Slice[];
  podStatus: StatusWord | null;
  onPodStatus: (w: StatusWord | null) => void;
}

/** Bytes as GiB with one decimal, the way OpenLens shows a node's ephemeral-storage (e.g. 63.8 GiB). */
function gib(n: number | null | undefined): string {
  return n == null ? "—" : `${(n / 2 ** 30).toFixed(1)} GiB`;
}

/** "45 GiB" of "48 GiB" -> "45 / 48 GiB"; different units stay spelled out ("512 MiB / 2.0 GiB"). */
function usedOf(used: string, total: string): string {
  const [u, unitU] = used.split(" ");
  const [, unitT] = total.split(" ");
  return unitU && unitU === unitT ? `${u} / ${total}` : `${used} / ${total}`;
}

/**
 * Everything about the VM in one row, so the services list starts high on the page: pods by status (click one to
 * filter the services), its key versions (Software Version, Language Pack Version), CPU, memory and ephemeral
 * storage. A node problem (NotReady, DiskPressure, Cordoned...) is in the VM's status at the top of the page.
 */
export function VMStrip({ vm, podSlices, podStatus, onPodStatus }: Props) {
  const node = vm.node_info!;
  const total = podSlices.reduce((n, s) => n + s.value, 0);
  const counts = podSlices.filter((s) => s.value > 0 || s.key === podStatus);
  const cpu = usedOf(cores(node.cpu_usage_millicores), cores(node.cpu_capacity_millicores));
  const mem = usedOf(bytes(node.memory_usage_bytes), bytes(node.memory_capacity_bytes));

  return (
    <section className="panel vm-strip" aria-label="VM summary">
      <div className="strip-item">
        <span className="strip-label">Pods</span>
        <div className="strip-row">
          <Donut
            bare
            size={30}
            slices={podSlices}
            centerLabel="pods"
            unit={["pod", "pods"]}
            selected={podStatus}
            onSelect={(k) => onPodStatus(k as StatusWord | null)}
          />
          <strong className="strip-total">{total}</strong>
          {counts.map((s) => (
            <button
              key={s.key}
              type="button"
              className={`pod-count s-${s.status}`}
              aria-pressed={podStatus === s.key}
              onClick={() => onPodStatus(podStatus === s.key ? null : (s.key as StatusWord))}
              title={podStatus === s.key ? "Show all services" : `Show only services with ${s.label.toLowerCase()} pods`}
            >
              <StatusIcon status={s.status} size={14} />
              {s.value} {s.label.toLowerCase()}
            </button>
          ))}
        </div>
      </div>

      {/* the versions the config names (key_versions), amber when most VMs run another one */}
      {vm.key_versions.map((k) => (
        <div className="strip-item" key={k.label}>
          <span className="strip-label">{k.label}</span>
          <div className="strip-row">
            {k.found ? (
              <span className={`version-tag big ${k.usual ? "drift" : ""}`} title={`${k.service}${k.usual ? `\nMost VMs run ${ver(k.usual)}` : ""}`}>
                {ver(k.version)}
              </span>
            ) : (
              <span className="faint" title={`${k.service} is not running on this VM`}>
                not found
              </span>
            )}
          </div>
          {/* under the version, so the strip stays one row wide */}
          {k.usual && <span className="strip-drift-note">most VMs: {ver(k.usual)}</span>}
        </div>
      ))}

      <div className="strip-item strip-meter">
        <span className="strip-label">CPU</span>
        <div className="strip-row">
          {vm.metrics_available ? <MiniMeter label="CPU" percent={node.cpu_percent} /> : <span className="faint small">no metrics</span>}
          <span className="strip-detail">{vm.metrics_available ? cpu : cores(node.cpu_capacity_millicores)}</span>
        </div>
      </div>
      <div className="strip-item strip-meter">
        <span className="strip-label">Memory</span>
        <div className="strip-row">
          {vm.metrics_available ? <MiniMeter label="Memory" percent={node.memory_percent} /> : <span className="faint small">no metrics</span>}
          <span className="strip-detail">{vm.metrics_available ? mem : bytes(node.memory_capacity_bytes)}</span>
        </div>
      </div>
      <div className="strip-item">
        <span className="strip-label">Ephemeral storage</span>
        <div className="strip-row">
          <span className="strip-value">{gib(node.disk_capacity_bytes)}</span>
        </div>
      </div>

      {/* only when needed: services whose version or image build differs from most VMs, folded away */}
      <VersionDifferences vm={vm} />
    </section>
  );
}
