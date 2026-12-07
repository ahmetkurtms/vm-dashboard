import { ArrowLeft, ChevronRight, CircleAlert, Clock, FlaskConical, KeyRound, Loader2, Plus, RefreshCw, Server, Settings } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, useNavifyJobs, usePolling } from "./api";
import { Intro } from "./components/Intro";
import { timeAgo, timeLeft, timeUntil } from "./format";
import { useTheme } from "./hooks";
import { AddPage } from "./pages/AddPage";
import { OverviewPage } from "./pages/Overview";
import { SettingsPage } from "./pages/Settings";
import { VMView } from "./pages/VMView";
import { jobPending } from "./types";

function useHashRoute(): string {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const on = () => setHash(window.location.hash);
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash;
}

/**
 * Back that stays inside the dashboard: returns to the previous dashboard page, or to the overview
 * when this page was opened directly (a link, a bookmark) and there is no dashboard page to go back to.
 * Each history entry remembers how many dashboard pages came before it (history.state.depth), so this
 * also works after a reload and with the browser's own back/forward buttons.
 */
function useInAppBack(hash: string): () => void {
  const depth = useRef(0);
  const started = useRef(false);
  useEffect(() => {
    const state = window.history.state as { depth?: number } | null;
    if (typeof state?.depth === "number") {
      depth.current = state.depth; // back/forward or reload onto a known page
    } else {
      depth.current = started.current ? depth.current + 1 : 0; // a new page (or the first one)
      window.history.replaceState({ ...state, depth: depth.current }, "");
    }
    started.current = true;
  }, [hash]);
  return () => {
    if (depth.current > 0) window.history.back();
    else window.location.hash = "#/";
  };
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
  const goBack = useInAppBack(hash);
  const now = useNow();
  const [theme, setTheme] = useTheme();
  const overview = usePolling(api.overview, 30_000);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  // Navify downloads run in the backend: the overview picks up each VM as its job moves on
  const navify = useNavifyJobs(!!overview.data && !overview.data.demo, () => overview.reload());
  const navifyPending = navify.jobs.filter(jobPending).length;
  const navifyFailed = navify.jobs.filter((j) => j.state === "failed").length;

  // #/vm/<cluster>/<node>, optionally ?pod=<namespace/name> to open that pod's side panel
  const match = hash.match(/^#\/vm\/([^/?]+)\/([^/?]+)(?:\?pod=(.+))?$/);
  const clusterId = match ? decodeURIComponent(match[1]) : null;
  const node = match ? decodeURIComponent(match[2]) : null;
  const podParam = match?.[3] ? decodeURIComponent(match[3]) : null;
  const onSettings = hash === "#/settings";
  const onAdd = hash === "#/add";
  const o = overview.data;
  const activeKey = clusterId && node ? `${clusterId}/${node}` : null;
  const activeVM = o?.vms.find((v) => v.key === activeKey);
  // No VM yet (and not demo data): the home page is the Add VMs page, greeting. It stays while VMs come in, so
  // the progress of the ones still downloading does not vanish, until "Go to the dashboard" or another page.
  const firstRun = !!o && !o.demo && o.vms.length === 0;
  const onHome = !onSettings && !onAdd && !clusterId;
  const [welcome, setWelcome] = useState(false);
  useEffect(() => {
    if (firstRun && onHome) setWelcome(true);
    if (!onHome) setWelcome(false);
  }, [firstRun, onHome]);
  const showWelcome = onHome && (firstRun || welcome);
  const crumb = activeKey ? activeVM?.name ?? node : onSettings ? "Settings" : onAdd ? "Add VMs" : null;
  const openAdd = () => (window.location.hash = "#/add");
  const reloadAll = () => {
    overview.reload();
    setRefreshKey((k) => k + 1);
  };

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

  // Check all VMs waits while all VMs are being checked; Check this VM only while this VM is being checked (a check
  // of one VM, such as after a kubeconfig renewal, holds up no other).
  const busy = refreshing || (clusterId ? !!o?.checking?.includes(clusterId) : o?.running);
  // the Navify token: expired (Navify refused it, or it says so), or expiring within a day if it says when
  const token = o?.navify_token;
  const tokenLeftMs = token?.expires_at ? Date.parse(token.expires_at) - now : NaN;
  const tokenNote =
    !token || onAdd || showWelcome // the Add VMs page shows it in its Connect card
      ? null
      : token.state === "expired"
        ? "expired"
        : token.state !== "none" && tokenLeftMs > 0 && tokenLeftMs < 24 * 3600_000
          ? "soon"
          : null;

  return (
    <div className="main">
      <Intro />
      <header className="topbar">
        {crumb && (
          <button type="button" className="btn back-btn" onClick={goBack} title="Back to the previous page">
            <ArrowLeft size={16} aria-hidden /> Back
          </button>
        )}
        <a className="brand" href="#/" title="All VMs">
          <span className="brand-mark" aria-hidden>
            <Server size={17} />
          </span>
          VM Dashboard
        </a>
        {crumb && (
          <h1 className="page-title">
            <ChevronRight size={16} className="crumb-sep" aria-hidden />
            <span className="ellipsis" title={crumb ?? ""}>
              {crumb}
            </span>
          </h1>
        )}
        {o && !showWelcome && (
          <span className="check-info" title={o.last_run_at ?? ""}>
            <Clock size={15} aria-hidden />
            {o.running ? "Checking now…" : `Checked ${timeAgo(o.last_run_at, now)} · next in ${timeUntil(o.next_run_at, now)}`}
          </span>
        )}
        {/* the welcome page is the landing page: nothing to set or check yet, and adding VMs is the page itself */}
        {!showWelcome && (
          <div className="topbar-actions">
            {/* on the Add VMs page the progress and the adding are on the page itself */}
            {!onAdd && (navifyPending > 0 || navifyFailed > 0) && (
              <button
                className={`btn ${navifyPending ? "" : "text-unhealthy"}`}
                onClick={openAdd}
                title="VMs being added from Navify in the background: show their progress"
              >
                {navifyPending ? <Loader2 size={15} className="spin" aria-hidden /> : <CircleAlert size={15} aria-hidden />}
                {navifyPending ? `Adding ${navifyPending} VM${navifyPending > 1 ? "s" : ""}…` : `${navifyFailed} not added`}
              </button>
            )}
            <a className={`btn ${onSettings ? "active" : ""}`} href="#/settings" title="Settings" aria-current={onSettings ? "page" : undefined}>
              <Settings size={16} aria-hidden /> Settings
            </a>
            {!onAdd && (
              <button
                className="btn"
                onClick={openAdd}
                disabled={!o || o.demo}
                title={o?.demo ? "Not available with demo data" : "Add VMs from Navify or from a kubeconfig"}
              >
                <Plus size={16} aria-hidden /> Add VM
              </button>
            )}
            {!onSettings && !onAdd && (
              <button className="btn primary" onClick={refresh} disabled={!!busy}>
                <RefreshCw size={15} className={busy ? "spin" : undefined} aria-hidden />
                {busy ? "Checking…" : clusterId ? "Check this VM" : "Check all VMs"}
              </button>
            )}
          </div>
        )}
      </header>

      {tokenNote && token && (
        <div className={`token-banner is-${tokenNote}`} role={tokenNote === "expired" ? "alert" : "note"} title={token.message ?? undefined}>
          <KeyRound size={15} aria-hidden />
          {tokenNote === "expired" ? (
            <span>
              <strong>Navify token expired.</strong> Kubeconfigs from Navify cannot be renewed, and no VM can be added from it, until you
              paste a new token.
            </span>
          ) : (
            <span>
              <strong>Navify token expires in {timeLeft(token.expires_at, now)}.</strong> Paste a new one before then to keep kubeconfigs
              renewing.
            </span>
          )}
          <a className="btn small-btn" href="#/add">
            Paste a new token
          </a>
        </div>
      )}
      {o?.demo && (
        <div className="demo-banner" role="note">
          <FlaskConical size={14} aria-hidden /> Demo data: a simulated fleet. Start without <code>--demo</code> to see your clusters.
        </div>
      )}
      <main className="content">
        {overview.error && <div className="error-box">Cannot reach the dashboard backend: {overview.error}</div>}
        {refreshError && <div className="error-box">Check failed: {refreshError}</div>}
        {onSettings ? (
          <SettingsPage theme={theme} setTheme={setTheme} onSaved={reloadAll} />
        ) : onAdd || showWelcome ? (
          <AddPage
            first={showWelcome}
            onDone={showWelcome && !firstRun ? () => setWelcome(false) : undefined}
            jobs={navify.jobs}
            onJobs={navify.show}
            onAdded={reloadAll}
          />
        ) : clusterId && node ? (
          <VMView
            clusterId={clusterId}
            node={node}
            openPod={podParam}
            defaultNamespace={o?.default_namespace ?? ""}
            refreshKey={refreshKey + (o?.last_run_at ? Date.parse(o.last_run_at) : 0)}
            allVMs={o?.vms ?? []}
            onChanged={() => overview.reload()}
            onRemoved={() => {
              window.location.hash = "#/";
              overview.reload();
              setRefreshKey((k) => k + 1);
            }}
          />
        ) : (
          <OverviewPage overview={o} onAddVM={openAdd} onRemoved={reloadAll} key={refreshKey} />
        )}
      </main>
    </div>
  );
}
