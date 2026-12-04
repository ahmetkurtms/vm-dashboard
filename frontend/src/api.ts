import { useCallback, useEffect, useRef, useState } from "react";
import type { AddKubeconfigResult, Change, DeleteEvictedResult, EditableSettings, HistoryPoint, KubeconfigCheck, NavifyEdges, Overview, SettingsView, VMDetail } from "./types";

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
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  // Navify: list the edges (signs in first if needed), use a pasted token, add one edge (slow)
  navifyEdges: () => request<NavifyEdges>("/api/navify/edges", json({})),
  navifyToken: (token: string | null) => request<{ pasted_token: boolean }>("/api/navify/token", json({ token })),
  navifyAdd: (id: string, name: string) => request<AddKubeconfigResult>("/api/navify/add", json({ id, name })),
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
  // service: one service's evicted pods (its id); null: every evicted pod on the VM
  deleteEvicted: (clusterId: string, node: string, service: string | null) =>
    request<DeleteEvictedResult>(
      `/api/vms/${encodeURIComponent(clusterId)}/${encodeURIComponent(node)}/delete-evicted`,
      json({ service }),
    ),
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
