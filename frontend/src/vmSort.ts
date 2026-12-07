import { byName } from "./format";
import type { Status, VMSummary } from "./types";

export type SortKey = "status" | "name" | "cpu" | "memory" | "services" | "pods" | "issues" | "checked";
export type SortDir = "asc" | "desc";

export const SORT_LABEL: Record<SortKey, string> = {
  status: "Status",
  name: "Name",
  cpu: "CPU",
  memory: "Memory",
  services: "Services",
  pods: "Pods",
  issues: "Issues",
  checked: "Last checked",
};

/** Name sorts A→Z by default; everything else shows the biggest / worst first. */
export const defaultDir = (k: SortKey): SortDir => (k === "name" ? "asc" : "desc");

/** Sort order for VM status: worst last when ascending. Not-checked sits just above healthy. */
const STATUS_RANK: Record<Status, number> = { healthy: 0, pending: 1, evicted: 2, warning: 2, unhealthy: 3, unreachable: 4 };

/** How many things on the VM need a look: broken/degraded services and evicted pods. */
export const issueCount = (v: VMSummary) =>
  v.counts.services_unhealthy + v.counts.services_warning + v.counts.pods_evicted + v.bad_conditions.length;

/** A VM worth a look: not healthy, or healthy with evicted/warning pods or a node warning (e.g. high CPU). A version
 * that differs from most VMs is not counted: it is often intended, and the VM page shows it. */
export const needsAttention = (v: VMSummary) =>
  STATUS_RANK[v.status] >= 2 || issueCount(v) > 0 || v.counts.pods_warning > 0 || v.counts.nodes_warning > 0;

function value(v: VMSummary, k: SortKey): number | string | null {
  switch (k) {
    case "status": return STATUS_RANK[v.status];
    case "name": return v.name;
    case "cpu": return v.cpu_percent;
    case "memory": return v.memory_percent;
    case "services": return v.reachable && v.node ? v.counts.services : null;
    case "pods": return v.reachable && v.node ? v.counts.pods : null;
    case "issues": return issueCount(v);
    case "checked": return v.checked_at ? Date.parse(v.checked_at) : null;
  }
}

/** Stable sort; missing values (no metrics, never checked) always go last. Ties: worst status, then name. */
export function sortVMs(vms: VMSummary[], key: SortKey, dir: SortDir): VMSummary[] {
  const sign = dir === "asc" ? 1 : -1;
  return [...vms].sort((a, b) => {
    const va = value(a, key);
    const vb = value(b, key);
    if (va == null && vb != null) return 1;
    if (vb == null && va != null) return -1;
    if (va != null && vb != null && va !== vb) {
      const c = typeof va === "string" ? byName(a, b) : (va as number) - (vb as number);
      if (c) return sign * c;
    }
    return STATUS_RANK[b.status] - STATUS_RANK[a.status] || issueCount(b) - issueCount(a) || byName(a, b);
  });
}
