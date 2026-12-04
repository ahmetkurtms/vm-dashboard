import { KeyRound, Loader2, LogIn, RefreshCw, RotateCcw, Search } from "lucide-react";
import { useState } from "react";
import { api } from "../api";
import { jobPending } from "../types";
import type { AddKubeconfigResult, NavifyEdge, NavifyEdges, NavifyJob } from "../types";
import { StatusBadge, StatusIcon } from "./StatusBadge";

interface Props {
  jobs: NavifyJob[]; // edges being added in the background, and the ones that finished
  onJobs: (jobs: NavifyJob[]) => void; // the backend answered with the new list of jobs
  onClose: () => void;
}

const vmHref = (v: AddKubeconfigResult["vms"][number]) => `#/vm/${encodeURIComponent(v.cluster_id)}/${encodeURIComponent(v.node ?? "_")}`;
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

const JOB_TEXT: Record<NavifyJob["state"], string> = {
  waiting: "Waiting…",
  downloading: "Getting the kubeconfig from Navify…",
  checking: "Saved; checking the VM…",
  done: "",
  failed: "",
};

/**
 * Pick VMs from Navify's edge list, then add them. The backend fetches the kubeconfigs in the background,
 * so this window can be closed (or the page reloaded) while they come in.
 */
export function NavifyPicker({ jobs, onJobs, onClose }: Props) {
  const [data, setData] = useState<NavifyEdges | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [view, setView] = useState<"jobs" | "pick">(jobs.length ? "jobs" : "pick");
  const [tokenOpen, setTokenOpen] = useState(false);
  const [token, setToken] = useState("");
  const pendingIds = new Set(jobs.filter(jobPending).map((j) => j.id));

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const d = await api.navifyEdges();
      setData(d);
      setSelected((prev) => new Set([...prev].filter((id) => d.edges.some((e) => e.id === id && !e.added))));
    } catch (e) {
      setError(message(e));
      if (/refused|sign in/i.test(message(e))) setTokenOpen(true);
    } finally {
      setLoading(false);
    }
  }

  async function applyToken(value: string | null) {
    setError(null);
    try {
      await api.navifyToken(value);
      setToken("");
      setTokenOpen(false);
      await load();
    } catch (e) {
      setError(message(e));
    }
  }

  async function start(edges: { id: string; name: string }[]) {
    setError(null);
    try {
      onJobs(await api.navifyStart(edges.map(({ id, name }) => ({ id, name }))));
      setSelected(new Set());
      setView("jobs");
    } catch (e) {
      setError(message(e));
    }
  }

  async function addMore() {
    setError(null);
    if (!jobs.some(jobPending)) {
      try {
        onJobs(await api.navifyClearFinished());
      } catch {
        /* only tidying up */
      }
    }
    setView("pick");
    load();
  }

  async function finish() {
    try {
      onJobs(await api.navifyClearFinished()); // seen: forget the finished ones
    } catch {
      /* only tidying up */
    }
    onClose();
  }

  const tokenForm = (
    <div className="navify-token">
      {!tokenOpen ? (
        <button type="button" className="btn link small" onClick={() => setTokenOpen(true)}>
          <KeyRound size={14} aria-hidden /> {data?.pasted_token ? "Change the pasted token" : "Use a token instead"}
        </button>
      ) : (
        <form
          className="navify-token-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (token.trim()) applyToken(token);
          }}
        >
          <label className="field">
            <span>Navify API token</span>
            <input
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="na-cpapi-… (Control Plane Console > Tokens > Create Token)"
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <div className="toolbar">
            <button type="submit" className="btn" disabled={!token.trim()}>
              Use this token
            </button>
            {data?.pasted_token && (
              <button type="button" className="btn link small" onClick={() => applyToken(null)}>
                Sign in with kubelogin again
              </button>
            )}
          </div>
          <span className="faint small">Kept in this app's memory only, never saved: paste it again after restarting the app.</span>
        </form>
      )}
    </div>
  );

  // ---- adding: one row per picked VM, with its progress
  if (view === "jobs" && jobs.length) {
    const pending = pendingIds.size;
    const done = jobs.filter((j) => j.state === "done").length;
    return (
      <>
        <div className={`note-box small ${pending ? "" : "ok-box"}`}>
          {pending
            ? `Getting ${pending} kubeconfig(s) from Navify. Navify builds each one on request, which can take a few minutes. ` +
              "You can close this window: they keep coming in the background, and each VM shows up on the dashboard as soon as it is saved."
            : `Done: ${done} of ${jobs.length} VM(s) added. They are checked every interval from now on.`}
        </div>
        {error && <div className="error-box small">{error}</div>}
        <ul className="list navify-jobs">
          {jobs.map((j) => (
            <li key={j.id} className="list-row">
              {jobPending(j) ? (
                <Loader2 size={18} className={j.state === "waiting" ? "faint" : "spin faint"} aria-hidden />
              ) : (
                <StatusIcon status={j.state === "done" ? "healthy" : "unhealthy"} size={18} />
              )}
              <div className="list-main">
                <strong>{j.name}</strong>
                <div className="small muted">
                  {JOB_TEXT[j.state]}
                  {j.state === "done" && j.result && `Saved as kubeconfigs/${j.result.file}`}
                  {j.state === "failed" && <span className="text-unhealthy">{j.error}</span>}
                </div>
              </div>
              {j.state === "failed" && (
                <button className="btn small-btn" onClick={() => start([j])} title="Ask Navify for this kubeconfig again">
                  <RotateCcw size={14} aria-hidden /> Retry
                </button>
              )}
              {j.state === "done" &&
                j.result?.vms.map((v) => (
                  <span key={v.key} className="toolbar">
                    <StatusBadge status={v.status} size="sm" title={v.error ?? v.reason ?? undefined} />
                    <a className="btn small-btn" href={vmHref(v)} onClick={onClose}>
                      Open
                    </a>
                  </span>
                ))}
            </li>
          ))}
        </ul>
        <footer className="modal-foot">
          <button className="btn" onClick={addMore}>
            Add more
          </button>
          {pending ? (
            <button className="btn primary" onClick={onClose} title="The VMs keep being added in the background">
              Close
            </button>
          ) : (
            <button className="btn primary" onClick={finish}>
              Done
            </button>
          )}
        </footer>
      </>
    );
  }

  const progressButton = jobs.length > 0 && (
    <button className="btn" onClick={() => setView("jobs")}>
      {pendingIds.size > 0 && <Loader2 size={14} className="spin" aria-hidden />}
      {pendingIds.size > 0 ? `Adding ${pendingIds.size}…` : "Progress"}
    </button>
  );

  // ---- before the list is loaded
  if (!data) {
    return (
      <>
        <div className="navify-start">
          <p className="muted">
            List the VMs (edge clusters) in Navify and pick the ones to add. This signs in with your Navify account:
            the first time, a browser window opens for you to log in.
          </p>
          <button className="btn primary" onClick={load} disabled={loading}>
            {loading ? <Loader2 size={16} className="spin" aria-hidden /> : <LogIn size={16} aria-hidden />}
            {loading ? "Signing in and loading…" : "Sign in and list VMs"}
          </button>
          {loading && <span className="faint small">If a browser window opened, log in there; this continues by itself.</span>}
        </div>
        {error && <div className="error-box small">{error}</div>}
        {tokenForm}
        <footer className="modal-foot">
          {progressButton}
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
        </footer>
      </>
    );
  }

  // ---- the list
  const q = query.trim().toLowerCase();
  const shown = data.edges.filter((e) => !q || e.name.toLowerCase().includes(q));
  const selectable = shown.filter((e) => !e.added && !pendingIds.has(e.id));
  const allShownSelected = selectable.length > 0 && selectable.every((e) => selected.has(e.id));
  const toggle = (e: NavifyEdge) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(e.id)) next.delete(e.id);
      else next.add(e.id);
      return next;
    });

  return (
    <>
      <div className="section-bar">
        <label className="search">
          <Search size={14} aria-hidden />
          <input className="input" type="search" placeholder="Filter by name…" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Filter VMs" />
        </label>
        <button className="btn ghost" onClick={load} disabled={loading} title="Load the list again" aria-label="Reload">
          <RefreshCw size={16} className={loading ? "spin" : ""} aria-hidden />
        </button>
      </div>
      {error && <div className="error-box small">{error}</div>}
      <div className="navify-list" role="group" aria-label="Navify VMs">
        {selectable.length > 0 && (
          <label className="navify-row navify-all">
            <input
              type="checkbox"
              checked={allShownSelected}
              onChange={() =>
                setSelected((prev) => {
                  const next = new Set(prev);
                  for (const e of selectable) {
                    if (allShownSelected) next.delete(e.id);
                    else next.add(e.id);
                  }
                  return next;
                })
              }
            />
            <span>Select all{q ? " shown" : ""} ({selectable.length})</span>
          </label>
        )}
        {shown.map((e) => {
          const adding = pendingIds.has(e.id);
          return (
            <label
              key={e.id}
              className={`navify-row ${e.added || adding ? "added" : ""}`}
              title={e.added ? "Already on the dashboard" : adding ? "Being added in the background" : e.id}
            >
              <input type="checkbox" checked={selected.has(e.id)} disabled={e.added || adding} onChange={() => toggle(e)} />
              <span className="navify-name">{e.name}</span>
              {e.added ? <span className="chip plain">already added</span> : adding && <span className="chip plain">adding…</span>}
            </label>
          );
        })}
        {shown.length === 0 && (
          <div className="faint small navify-empty">
            {data.edges.length ? "No VM matches the filter." : `No Navify edge has a name containing ${data.filters.map((f) => `"${f}"`).join(" or ")}.`}
          </div>
        )}
      </div>
      {tokenForm}
      <footer className="modal-foot">
        <span className="muted small foot-note">
          {data.edges.length} VM(s) named {data.filters.map((f) => `${f}…`).join(" or ")}. Kubeconfigs are saved only on this computer.
        </span>
        {progressButton}
        <button className="btn" onClick={onClose}>
          Cancel
        </button>
        <button
          className="btn primary"
          onClick={() => start(data.edges.filter((e) => selected.has(e.id) && !pendingIds.has(e.id)))}
          disabled={selected.size === 0}
        >
          {selected.size > 1 ? `Add ${selected.size} VMs` : "Add VM"}
        </button>
      </footer>
    </>
  );
}
