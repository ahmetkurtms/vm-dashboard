import { KeyRound, Loader2, LogIn, RefreshCw, Search } from "lucide-react";
import { useState } from "react";
import { api } from "../api";
import type { AddKubeconfigResult, NavifyEdge, NavifyEdges } from "../types";
import { StatusBadge, StatusIcon } from "./StatusBadge";

const PARALLEL = 3; // kubeconfigs requested from Navify at the same time

type Job =
  | { state: "waiting" }
  | { state: "running" }
  | { state: "done"; result: AddKubeconfigResult }
  | { state: "failed"; error: string };

interface Props {
  onAdded: () => void; // a VM was added: refresh the overview
  onClose: () => void;
  onBusy: (busy: boolean) => void; // the dialog must not close while kubeconfigs are being fetched
}

const vmHref = (v: AddKubeconfigResult["vms"][number]) => `#/vm/${encodeURIComponent(v.cluster_id)}/${encodeURIComponent(v.node ?? "_")}`;
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Pick VMs from Navify's edge list, then fetch and add their kubeconfigs. */
export function NavifyPicker({ onAdded, onClose, onBusy }: Props) {
  const [data, setData] = useState<NavifyEdges | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [jobs, setJobs] = useState<Record<string, Job> | null>(null);
  const [tokenOpen, setTokenOpen] = useState(false);
  const [token, setToken] = useState("");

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

  async function addSelected() {
    if (!data) return;
    const picked = data.edges.filter((e) => selected.has(e.id));
    const state: Record<string, Job> = Object.fromEntries(picked.map((e) => [e.id, { state: "waiting" } as Job]));
    setJobs({ ...state });
    onBusy(true);
    const queue = [...picked];
    const worker = async () => {
      for (let edge = queue.shift(); edge; edge = queue.shift()) {
        setJobs((j) => ({ ...j, [edge!.id]: { state: "running" } }));
        try {
          const result = await api.navifyAdd(edge.id, edge.name);
          setJobs((j) => ({ ...j, [edge!.id]: { state: "done", result } }));
          onAdded();
        } catch (e) {
          setJobs((j) => ({ ...j, [edge!.id]: { state: "failed", error: message(e) } }));
        }
      }
    };
    await Promise.all(Array.from({ length: Math.min(PARALLEL, picked.length) }, worker));
    onBusy(false);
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
  if (jobs) {
    const entries = Object.entries(jobs);
    const pending = entries.filter(([, j]) => j.state === "waiting" || j.state === "running").length;
    const names = Object.fromEntries((data?.edges ?? []).map((e) => [e.id, e.name]));
    return (
      <>
        <div className={`note-box small ${pending ? "" : "ok-box"}`}>
          {pending
            ? `Getting ${pending} kubeconfig(s) from Navify. Navify builds each one on request, which can take a few minutes; keep this window open.`
            : `Done: ${entries.filter(([, j]) => j.state === "done").length} of ${entries.length} VM(s) added. They are checked every interval from now on.`}
        </div>
        <ul className="list navify-jobs">
          {entries.map(([id, j]) => (
            <li key={id} className="list-row">
              {j.state === "running" || j.state === "waiting" ? (
                <Loader2 size={18} className={j.state === "running" ? "spin faint" : "faint"} aria-hidden />
              ) : (
                <StatusIcon status={j.state === "done" ? "healthy" : "unhealthy"} size={18} />
              )}
              <div className="list-main">
                <strong>{names[id] ?? id}</strong>
                <div className="small muted">
                  {j.state === "waiting" && "Waiting…"}
                  {j.state === "running" && "Getting the kubeconfig from Navify…"}
                  {j.state === "done" && `Saved as kubeconfigs/${j.result.file}`}
                  {j.state === "failed" && <span className="text-unhealthy">{j.error}</span>}
                </div>
              </div>
              {j.state === "done" &&
                j.result.vms.map((v) => (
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
          {!pending && (
            <button
              className="btn"
              onClick={() => {
                setJobs(null);
                setSelected(new Set());
                load();
              }}
            >
              Add more
            </button>
          )}
          <button className="btn primary" onClick={onClose} disabled={pending > 0}>
            {pending ? "Adding…" : "Done"}
          </button>
        </footer>
      </>
    );
  }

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
  const selectable = shown.filter((e) => !e.added);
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
        {shown.map((e) => (
          <label key={e.id} className={`navify-row ${e.added ? "added" : ""}`} title={e.added ? "Already on the dashboard" : e.id}>
            <input type="checkbox" checked={selected.has(e.id)} disabled={e.added} onChange={() => toggle(e)} />
            <span className="navify-name">{e.name}</span>
            {e.added && <span className="chip plain">already added</span>}
          </label>
        ))}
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
        <button className="btn" onClick={onClose}>
          Cancel
        </button>
        <button className="btn primary" onClick={addSelected} disabled={selected.size === 0}>
          {selected.size > 1 ? `Add ${selected.size} VMs` : "Add VM"}
        </button>
      </footer>
    </>
  );
}
