import { useEffect, useState } from "react";
import { api, usePolling } from "./api";
import { clockTime, timeAgo, timeUntil } from "./format";
import { AddVMDialog } from "./components/AddVMDialog";
import { OverviewPage } from "./pages/Overview";
import { VMView } from "./pages/VMView";

function useHashRoute(): string {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const on = () => setHash(window.location.hash);
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash;
}

function useNow(everyMs = 1000): number {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), everyMs);
    return () => clearInterval(t);
  }, [everyMs]);
  return now;
}

export default function App() {
  const hash = useHashRoute();
  const now = useNow();
  const overview = usePolling(api.overview, 30_000);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [onlyProblems, setOnlyProblems] = useState(() => localStorage.getItem("onlyProblems") === "1");
  const [adding, setAdding] = useState(false);

  useEffect(() => localStorage.setItem("onlyProblems", onlyProblems ? "1" : "0"), [onlyProblems]);

  const match = hash.match(/^#\/vm\/([^/]+)\/([^/]+)$/);
  const clusterId = match ? decodeURIComponent(match[1]) : null;
  const node = match ? decodeURIComponent(match[2]) : null;
  const o = overview.data;

  async function refresh() {
    setRefreshing(true);
    setRefreshError(null);
    try {
      await api.refresh(clusterId ?? undefined);
      await overview.reload();
      setRefreshKey((k) => k + 1);
    } catch (e) {
      setRefreshError(e instanceof Error ? e.message : String(e));
    } finally {
      setRefreshing(false);
    }
  }

  const busy = refreshing || o?.running;

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/">
          <span className="brand-mark" aria-hidden>
            ▣
          </span>
          VM Dashboard
        </a>
        <div className="topbar-info">
          {o && (
            <>
              <span title={o.last_run_at ?? ""}>
                Last check <strong>{o.last_run_at ? `${clockTime(o.last_run_at)} (${timeAgo(o.last_run_at, now)})` : "–"}</strong>
              </span>
              <span>
                Next in <strong>{o.running ? "running…" : timeUntil(o.next_run_at, now)}</strong>
                <span className="muted"> · every {o.interval_minutes} min</span>
              </span>
            </>
          )}
        </div>
        <div className="topbar-actions">
          <label className="toggle">
            <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} />
            Only problems
          </label>
          <button
            className="btn"
            onClick={() => setAdding(true)}
            disabled={!o || o.demo}
            title={o?.demo ? "Not available with demo data" : "Add VMs from a kubeconfig file or pasted text"}
          >
            + Add VM
          </button>
          <button className="btn primary" onClick={refresh} disabled={!!busy}>
            {busy ? "Checking…" : clusterId ? "Check this VM now" : "Check all VMs now"}
          </button>
        </div>
      </header>

      {o?.demo && (
        <div className="demo-banner" role="note">
          Demo data: a simulated fleet, not your real VMs. Start without <code>--demo</code> to see your clusters.
        </div>
      )}
      <main className="content">
        {overview.error && <div className="error-box">Cannot reach the dashboard backend: {overview.error}</div>}
        {refreshError && <div className="error-box">Check failed: {refreshError}</div>}
        {clusterId && node ? (
          <VMView
            clusterId={clusterId}
            node={node}
            onlyProblems={onlyProblems}
            intervalMinutes={o?.interval_minutes ?? 15}
            refreshKey={refreshKey + (o?.last_run_at ? Date.parse(o.last_run_at) : 0)}
          />
        ) : (
          <OverviewPage overview={o} onlyProblems={onlyProblems} onAddVM={() => setAdding(true)} key={refreshKey} />
        )}
      </main>
      {adding && (
        <AddVMDialog
          onClose={() => setAdding(false)}
          onAdded={() => {
            overview.reload();
            setRefreshKey((k) => k + 1);
          }}
        />
      )}
    </div>
  );
}
