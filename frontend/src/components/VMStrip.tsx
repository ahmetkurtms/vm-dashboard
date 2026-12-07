import { Ban, Check, TriangleAlert, X } from "lucide-react";
import { useState } from "react";
import { age, bytes, cores, driftText, ver } from "../format";
import type { StatusWord } from "../format";
import type { VMDetail } from "../types";
import { Donut, type Slice } from "./Donut";
import { MiniMeter } from "./Meter";
import { StatusBadge, StatusIcon } from "./StatusBadge";

interface Props {
  vm: VMDetail;
  podSlices: Slice[];
  podStatus: StatusWord | null;
  onPodStatus: (w: StatusWord | null) => void;
}

const DRIFT_SHOWN = 3; // differing services listed before "+N more"

/** "MemoryPressure" + ok -> "Memory OK"; not ok -> "Memory pressure". Avoids a ✓ next to the word "Pressure". */
function conditionLabel(type: string, ok: boolean): string {
  if (type === "Ready") return ok ? "Ready" : "Not ready";
  if (type === "NetworkUnavailable") return ok ? "Network OK" : "Network unavailable";
  const m = type.match(/^(.*)Pressure$/);
  if (m) return ok ? `${m[1]} OK` : `${m[1]} pressure`;
  return type;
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
 * Everything about the VM in one row, so the services list starts high on the page:
 * pods by status (click one to filter the services), node conditions, CPU, memory and version.
 * Less used facts (node name, roles, kubelet, OS, uptime) are in the tooltips.
 */
export function VMStrip({ vm, podSlices, podStatus, onPodStatus }: Props) {
  const node = vm.node_info!;
  const [allDrift, setAllDrift] = useState(false);
  const total = podSlices.reduce((n, s) => n + s.value, 0);
  const counts = podSlices.filter((s) => s.value > 0 || s.key === podStatus);
  const nodeFacts = [
    node.name,
    node.roles.length ? node.roles.join(", ") : "worker",
    node.internal_ip,
    `up ${age(node.created_at, vm.checked_at)}`,
    node.kubelet_version && `kubelet ${node.kubelet_version}`,
    node.os_image,
    `${node.pod_count} pods on the node`,
  ].filter(Boolean).join("\n");
  const cpu = usedOf(cores(node.cpu_usage_millicores), cores(node.cpu_capacity_millicores));
  const mem = usedOf(bytes(node.memory_usage_bytes), bytes(node.memory_capacity_bytes));

  return (
    <section className="panel vm-strip" aria-label="VM summary">
      <div className="strip-item">
        <span className="strip-label">Pods</span>
        <div className="strip-row">
          <Donut bare size={30} slices={podSlices} centerLabel="pods" unit={["pod", "pods"]} selected={podStatus} />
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

      <div className="strip-item">
        <span className="strip-label">Node</span>
        <div className="strip-row" title={nodeFacts}>
          <StatusBadge status={node.status} size="sm" />
          <ul className="conditions">
            {node.conditions.map((c) => (
              <li key={c.type} className={c.ok ? "cond ok" : "cond bad"} title={`${c.type}=${c.status}${c.message ? `: ${c.message}` : ""}`}>
                {c.ok ? <Check size={13} strokeWidth={2.5} aria-hidden /> : <X size={13} strokeWidth={2.5} aria-hidden />}
                {conditionLabel(c.type, c.ok)}
              </li>
            ))}
            {node.unschedulable && (
              <li className="cond warn" title="New pods are not scheduled on this node">
                <Ban size={12} strokeWidth={2.5} aria-hidden /> Cordoned
              </li>
            )}
          </ul>
          <span className="strip-detail">up {age(node.created_at, vm.checked_at)}</span>
        </div>
      </div>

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

      <div className="strip-item">
        <span className="strip-label">Version</span>
        <div className="strip-row">
          <span className="version-tag">{ver(vm.main_version)}</span>
        </div>
      </div>

      {/* only when needed: services whose version or image build differs from most VMs */}
      {vm.version_drift.length > 0 && (
        <div className="strip-drift" role="note">
          <TriangleAlert size={15} aria-hidden />
          <strong>Different from most VMs:</strong>
          <span className="wrap">
            {(allDrift ? vm.version_drift : vm.version_drift.slice(0, DRIFT_SHOWN)).map(driftText).join(" · ")}
          </span>
          {vm.version_drift.length > DRIFT_SHOWN && (
            <button type="button" className="btn link" onClick={() => setAllDrift(!allDrift)}>
              {allDrift ? "show less" : `+${vm.version_drift.length - DRIFT_SHOWN} more`}
            </button>
          )}
        </div>
      )}
    </section>
  );
}
