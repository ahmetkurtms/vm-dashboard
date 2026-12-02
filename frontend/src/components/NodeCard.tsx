import { age, bytes, cores } from "../format";
import type { NodeInfo } from "../types";
import { Meter } from "./Meter";
import { StatusBadge } from "./StatusBadge";

/** "MemoryPressure" + ok -> "Memory OK"; not ok -> "Memory pressure". Avoids a ✓ next to the word "Pressure". */
function conditionLabel(type: string, ok: boolean): string {
  if (type === "Ready") return ok ? "Ready" : "Not ready";
  if (type === "NetworkUnavailable") return ok ? "Network OK" : "Network unavailable";
  const m = type.match(/^(.*)Pressure$/);
  if (m) return ok ? `${m[1]} OK` : `${m[1]} pressure`;
  return type;
}

export function NodeCard({ node, metricsAvailable }: { node: NodeInfo; metricsAvailable: boolean }) {
  return (
    <article className={`card node-card border-${node.status}`}>
      <header className="card-head">
        <div className="card-title-wrap">
          <h3 className="card-title" title={node.name}>
            <span className="kind-tag">VM</span> {node.name}
          </h3>
          <div className="muted small">
            {node.roles.length ? node.roles.join(", ") : "worker"} · {node.internal_ip ?? "no IP"} · up {age(node.created_at)}
          </div>
        </div>
        <StatusBadge status={node.status} />
      </header>
      {node.reason && <div className={`reason text-${node.status}`}>{node.reason}</div>}

      <ul className="conditions">
        {node.conditions.map((c) => (
          <li key={c.type} className={c.ok ? "cond ok" : "cond bad"} title={`${c.type}=${c.status}${c.message ? `: ${c.message}` : ""}`}>
            <span aria-hidden>{c.ok ? "✓" : "✕"}</span> {conditionLabel(c.type, c.ok)}
          </li>
        ))}
        {node.unschedulable && <li className="cond warn">! Cordoned</li>}
      </ul>

      {metricsAvailable ? (
        <div className="meters">
          <Meter
            label="CPU"
            percent={node.cpu_percent}
            detail={`${cores(node.cpu_usage_millicores)} of ${cores(node.cpu_capacity_millicores)}`}
          />
          <Meter
            label="Memory"
            percent={node.memory_percent}
            detail={`${bytes(node.memory_usage_bytes)} of ${bytes(node.memory_capacity_bytes)}`}
          />
        </div>
      ) : (
        <div className="muted small">
          CPU/memory unavailable (metrics-server not installed) · {cores(node.cpu_capacity_millicores)},{" "}
          {bytes(node.memory_capacity_bytes)}
        </div>
      )}
      <footer className="muted small">
        {node.pod_count} pods · kubelet {node.kubelet_version ?? "?"}
      </footer>
    </article>
  );
}
