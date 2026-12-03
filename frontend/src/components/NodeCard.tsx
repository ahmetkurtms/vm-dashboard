import { Ban, Check, X } from "lucide-react";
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

export function NodeCard({ node, metricsAvailable, checkedAt }: { node: NodeInfo; metricsAvailable: boolean; checkedAt: string | null }) {
  return (
    <article className="panel">
      <header className="card-head">
        <div className="card-title-wrap">
          <h3 className="panel-title ellipsis" title={node.name}>
            Node <span className="muted" style={{ fontWeight: 500 }}>{node.name}</span>
          </h3>
          <div className="facts-row" style={{ marginTop: 3 }}>
            <span>{node.roles.length ? node.roles.join(", ") : "worker"}</span>
            <span>{node.internal_ip ?? "no IP"}</span>
            <span>up {age(node.created_at, checkedAt)}</span>
          </div>
        </div>
        <StatusBadge status={node.status} />
      </header>

      <ul className="conditions">
        {node.conditions.map((c) => (
          <li key={c.type} className={c.ok ? "cond ok" : "cond bad"} title={`${c.type}=${c.status}${c.message ? `: ${c.message}` : ""}`}>
            {c.ok ? <Check size={14} strokeWidth={2.5} aria-hidden /> : <X size={14} strokeWidth={2.5} aria-hidden />}
            {conditionLabel(c.type, c.ok)}
          </li>
        ))}
        {node.unschedulable && (
          <li className="cond warn" title="New pods are not scheduled on this node">
            <Ban size={12} strokeWidth={2.5} aria-hidden /> Cordoned
          </li>
        )}
      </ul>

      {metricsAvailable ? (
        <div className="meters">
          <Meter label="CPU" percent={node.cpu_percent} detail={`${cores(node.cpu_usage_millicores)} of ${cores(node.cpu_capacity_millicores)}`} />
          <Meter label="Memory" percent={node.memory_percent} detail={`${bytes(node.memory_usage_bytes)} of ${bytes(node.memory_capacity_bytes)}`} />
        </div>
      ) : (
        <div className="small faint">
          CPU / memory usage unavailable (metrics-server not installed) · capacity {cores(node.cpu_capacity_millicores)},{" "}
          {bytes(node.memory_capacity_bytes)}
        </div>
      )}
      <footer className="facts-row">
        <span>{node.pod_count} pods</span>
        <span>kubelet {node.kubelet_version ?? "?"}</span>
        {node.os_image && <span>{node.os_image}</span>}
      </footer>
    </article>
  );
}
