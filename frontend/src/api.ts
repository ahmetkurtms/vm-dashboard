import { useCallback, useEffect, useRef, useState } from "react";
import { jobPending } from "./types";
import type { AddKubeconfigResult, Change, DeletePodsResult, EditableSettings, FinishedKind, HistoryPoint, KubeconfigCheck, LogLines, NavifyEdges, NavifyJob, NavifyStatus, Overview, SettingsView, VMDetail } from "./types";

/** A failed request: the backend's message, and its HTTP status (401 when Navify refused the token...). */
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(detail, res.status);
  }
  return res.json() as Promise<T>;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  // Navify: list the edges (signs in first if needed), use a pasted token; edges are added by background jobs
  navifyStatus: () => request<NavifyStatus>("/api/navify/status"),
  navifyEdges: () => request<NavifyEdges>("/api/navify/edges", json({})),
  navifyToken: (token: string | null) => request<{ pasted_token: boolean }>("/api/navify/token", json({ token })),
  navifyJobs: () => request<NavifyJob[]>("/api/navify/jobs"),
  navifyStart: (edges: { id: string; name: string }[]) => request<NavifyJob[]>("/api/navify/jobs", json({ edges })),
  navifyClearFinished: () => request<NavifyJob[]>("/api/navify/jobs", { ...json({}), method: "DELETE" }),
  overview: () => request<Overview>("/api/overview"),
  vm: (clusterId: string, node: string) =>
    request<VMDetail>(`/api/vms/${encodeURIComponent(clusterId)}/${encodeURIComponent(node)}`),
  clusterChanges: (id: string) => request<Change[]>(`/api/clusters/${encodeURIComponent(id)}/changes?limit=300`),
  clusterHistory: (id: string, hours = 24) =>
    request<HistoryPoint[]>(`/api/clusters/${encodeURIComponent(id)}/history?hours=${hours}`),
  changes: () => request<Change[]>("/api/changes?limit=50"),
  checkKubeconfig: (content: string) =>
    request<KubeconfigCheck>("/api/kubeconfigs/check", json({ content })),
  addKubeconfig: (content: string, displayName?: string) =>
    request<AddKubeconfigResult>("/api/kubeconfigs", json({ content, display_name: displayName || null })),
  // Deletes finished pods of these kinds. service: one service's (its id); null: the whole VM's
  deletePods: (clusterId: string, node: string, service: string | null, kinds: FinishedKind[]) =>
    request<DeletePodsResult>(
      `/api/vms/${encodeURIComponent(clusterId)}/${encodeURIComponent(node)}/delete-pods`,
      json({ service, kinds }),
    ),
  /** Gets the VM's kubeconfig from Navify again, in the background: watch the VM's kubeconfig_renewing. */
  renewKubeconfig: (clusterId: string) =>
    request<{ file: string; started: boolean; renewing: boolean }>(
      `/api/clusters/${encodeURIComponent(clusterId)}/renew-kubeconfig`,
      json({}),
    ),
  /** One pod (pod set) or every pod of the namespace on the VM, whatever its state: running ones too. */
  deleteNamespacePods: (clusterId: string, node: string, namespace: string, pod: string | null = null) =>
    request<DeletePodsResult>(
      `/api/vms/${encodeURIComponent(clusterId)}/${encodeURIComponent(node)}/delete-namespace-pods`,
      json({ namespace, pod }),
    ),
  /** A pod's log, as OpenLens' Logs tab reads it: the last `tail` lines of a container (previous: its run before the
   * last restart), the whole log (all), or only the lines after the line timestamped `after`. */
  podLogs: (
    clusterId: string,
    node: string,
    namespace: string,
    pod: string,
    o: { container?: string | null; tail?: number; previous?: boolean; after?: string | null; all?: boolean },
    signal?: AbortSignal,
  ) => {
    const q = new URLSearchParams();
    if (o.container) q.set("container", o.container);
    if (o.tail) q.set("tail_lines", String(o.tail));
    if (o.previous) q.set("previous", "true");
    if (o.after) q.set("after", o.after);
    if (o.all) q.set("all", "true");
    const at = [clusterId, node, "pods", namespace, pod].map(encodeURIComponent).join("/");
    return request<LogLines>(`/api/vms/${at}/logs?${q}`, { signal });
  },
  removeCluster: (clusterId: string) =>
    request<{ file: string; removed: string[] }>(`/api/clusters/${encodeURIComponent(clusterId)}`, { ...json({}), method: "DELETE" }),
  settings: () => request<SettingsView>("/api/settings"),
  saveSettings: (changes: Partial<EditableSettings>) =>
    request<SettingsView>("/api/settings", { ...json(changes), method: "PUT" }),
  refresh: (cluster?: string) =>
    request<{ checked: number }>(`/api/refresh${cluster ? `?cluster=${encodeURIComponent(cluster)}` : ""}`, {
      method: "POST",
    }),
};

/** Fetches `load` now and every `everyMs`; `reload()` fetches again immediately. */
export function usePolling<T>(load: () => Promise<T>, everyMs: number, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;

  const reload = useCallback(async () => {
    try {
      setData(await loadRef.current());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    reload();
    const t = setInterval(reload, everyMs);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [everyMs, reload, ...deps]);

  return { data, error, reload };
}

/**
 * The Navify edges being added in the background. Polls while any is still going (also after a page reload),
 * and calls `onChange` whenever a job moves on, e.g. so the overview shows the VM as soon as it is saved.
 */
export function useNavifyJobs(enabled: boolean, onChange: () => void) {
  const [jobs, setJobs] = useState<NavifyJob[]>([]);
  const signature = useRef<string | null>(null);
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const pending = jobs.some(jobPending);

  const show = useCallback((list: NavifyJob[]) => {
    setJobs(list);
    const sig = list.map((j) => `${j.id}:${j.state}`).join(",");
    if (signature.current !== null && sig !== signature.current) onChangeRef.current();
    signature.current = sig;
  }, []);

  const reload = useCallback(async () => {
    try {
      show(await api.navifyJobs());
    } catch {
      /* the backend is unreachable: the overview already says so */
    }
  }, [show]);

  useEffect(() => {
    if (!enabled) return;
    reload();
    if (!pending) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [enabled, pending, reload]);

  return { jobs, pending, show, reload };
}
