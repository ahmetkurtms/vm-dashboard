import { ArrowRight, Check, KeyRound, Loader2, LogIn, RefreshCw, RotateCcw, Search, Server, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { KubeconfigAdd } from "../components/KubeconfigAdd";
import { StatusBadge, StatusIcon } from "../components/StatusBadge";
import { clockTime, timeAgo, timeLeft } from "../format";
import { jobPending } from "../types";
import type { AddKubeconfigResult, NavifyEdge, NavifyEdges, NavifyJob, NavifyStatus } from "../types";

interface Props {
  first: boolean; // no VM on the dashboard yet: greet, rather than "add more"
  onDone?: () => void; // set on the welcome page once VMs are on the dashboard: a way to it
  jobs: NavifyJob[]; // edges being added in the background, and the ones that finished
  onJobs: (jobs: NavifyJob[]) => void; // the backend answered with the new list of jobs
  onAdded: () => void; // a kubeconfig was added: reload the overview
}

const vmHref = (v: AddKubeconfigResult["vms"][number]) => `#/vm/${encodeURIComponent(v.cluster_id)}/${encodeURIComponent(v.node ?? "_")}`;
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const refused = (e: unknown) => e instanceof ApiError && (e.status === 401 || e.status === 403);

const JOB_TEXT: Record<NavifyJob["state"], string> = {
  waiting: "Waiting…",
  downloading: "Getting the kubeconfig from Navify…",
  checking: "Saved; checking the VM…",
  done: "",
  failed: "",
};

/**
 * Where VMs are added (the Add VM button, and the first page when there are none yet):
 * 1. connect to Navify with an API token (signing in with a Navify account comes later),
 * 2. pick VMs from its list; their kubeconfigs are fetched in the background.
 * A kubeconfig at hand can be uploaded or pasted instead.
 */
export function AddPage({ first, onDone, jobs, onJobs, onAdded }: Props) {
  const [status, setStatus] = useState<NavifyStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [token, setToken] = useState("");
  const [connecting, setConnecting] = useState(false);
  const [connectError, setConnectError] = useState<string | null>(null);
  const [data, setData] = useState<NavifyEdges | null>(null);
  const [loading, setLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const pendingIds = new Set(jobs.filter(jobPending).map((j) => j.id));
  const doneIds = new Set(jobs.filter((j) => j.state === "done").map((j) => j.id)); // added since the list was loaded
  const tokenState = status?.token.state;
  const expired = !!status?.pasted_token && tokenState === "expired"; // saved, but Navify no longer takes it
  const connected = !!status?.pasted_token && !expired;
  const available = status?.available ?? false;

  /** Asks the backend again what it knows about the token (accepted? when? expired?). */
  async function refreshStatus() {
    try {
      setStatus(await api.navifyStatus());
    } catch {
      /* the page keeps what it showed */
    }
  }

  /**
   * Lists the edges with the token in use. A token just pasted that Navify refuses is dropped (likely a typo); a
   * saved one that is refused now has expired: it stays, shown as Expired with a field for a new one.
   */
  async function load(justPasted = false): Promise<boolean> {
    setLoading(true);
    setListError(null);
    try {
      const d = await api.navifyEdges();
      setData(d);
      setSelected((prev) => new Set([...prev].filter((id) => d.edges.some((e) => e.id === id && !e.added))));
      await refreshStatus(); // accepted: when it was checked
      return true;
    } catch (e) {
      if (refused(e)) {
        setData(null);
        if (justPasted) {
          await api.navifyToken(null).catch(() => undefined);
          setConnectError(`Navify did not accept the token: ${message(e)}`);
        }
        await refreshStatus();
      } else {
        setListError(message(e));
      }
      return false;
    } finally {
      setLoading(false);
    }
  }

  // a token pasted earlier (the backend keeps it in data/, also across restarts): list the VMs straight away
  useEffect(() => {
    let cancelled = false;
    api
      .navifyStatus()
      .then((s) => {
        if (cancelled) return;
        setStatus(s);
        if (s.pasted_token && s.available && s.token.state !== "expired") load();
      })
      .catch((e) => !cancelled && setStatusError(message(e)));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function connect() {
    if (!token.trim()) return;
    setConnecting(true);
    setConnectError(null);
    try {
      await api.navifyToken(token);
      setToken("");
      await refreshStatus();
      await load(true);
    } catch (e) {
      setConnectError(message(e));
    } finally {
      setConnecting(false);
    }
  }

  async function disconnect() {
    setConnectError(null);
    try {
      await api.navifyToken(null);
      await refreshStatus();
      setData(null);
      setSelected(new Set());
    } catch (e) {
      setConnectError(message(e));
    }
  }

  async function start(edges: { id: string; name: string }[]) {
    setListError(null);
    try {
      onJobs(await api.navifyStart(edges.map(({ id, name }) => ({ id, name }))));
      setSelected(new Set());
    } catch (e) {
      setListError(message(e));
    }
  }

  async function clearFinished() {
    try {
      onJobs(await api.navifyClearFinished());
    } catch {
      /* only tidying up */
    }
  }

  const q = query.trim().toLowerCase();
  const edges = data?.edges.map((e) => (doneIds.has(e.id) ? { ...e, added: true } : e)) ?? [];
  const shown = edges.filter((e) => !q || e.name.toLowerCase().includes(q));
  const selectable = shown.filter((e) => !e.added && !pendingIds.has(e.id));
  const allShownSelected = selectable.length > 0 && selectable.every((e) => selected.has(e.id));
  const toggle = (e: NavifyEdge) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(e.id)) next.delete(e.id);
      else next.add(e.id);
      return next;
    });
  const pending = pendingIds.size;
  const finished = jobs.length - pending;
  const host = status?.api_url.replace(/^https?:\/\//, "") ?? "";

  return (
    <div className="add-page">
      <section className="add-hero">
        <span className="add-hero-mark" aria-hidden>
          <Server size={26} />
        </span>
        <div>
          <h1>{first ? "Welcome to VM Dashboard" : "Add VMs"}</h1>
          <p>
            {first
              ? "Watch the health of your VMs and their Kubernetes services in one place. Start by adding the VMs to watch."
              : "Connect to Navify and pick the VMs to watch, or add a kubeconfig you already have."}
          </p>
        </div>
        {onDone && (
          <button type="button" className="btn primary add-hero-go" onClick={onDone}>
            Go to the dashboard <ArrowRight size={16} aria-hidden />
          </button>
        )}
      </section>

      {statusError && <div className="error-box">Cannot reach the dashboard backend: {statusError}</div>}
      {status && !available && (
        <div className="note-box">Adding VMs is not available here: the app shows demo data, or does not listen on 127.0.0.1 only.</div>
      )}

      {/* ---- 1. connect */}
      <section className={`panel add-step ${connected ? "done" : ""} ${expired ? "expired" : ""}`} aria-labelledby="step-connect">
        <header className="step-head">
          <span className="step-num" aria-hidden>
            {connected ? <Check size={15} strokeWidth={3} /> : expired ? <TriangleAlert size={14} strokeWidth={2.5} /> : 1}
          </span>
          <div className="step-title">
            <h2 id="step-connect">Connect to Navify</h2>
            <span className="muted small">{host || "…"}</span>
          </div>
          {connected && (
            <span className="badge badge-md s-healthy">
              <StatusIcon status="healthy" size={14} /> Connected
            </span>
          )}
          {expired && (
            <span className="badge badge-md s-unhealthy">
              <StatusIcon status="unhealthy" size={14} /> Token expired
            </span>
          )}
        </header>

        {connected ? (
          <div className="step-body connect-done">
            <span className="muted small">
              <KeyRound size={14} aria-hidden /> Using an API token, saved on this computer: it is used again after the app restarts.
            </span>
            {(status?.token.checked_at || status?.token.expires_at) && (
              <span className="muted small" title={status?.token.expires_at ? `Expires ${clockTime(status.token.expires_at)}` : undefined}>
                {status?.token.checked_at && `Checked ${timeAgo(status.token.checked_at)}`}
                {status?.token.checked_at && status?.token.expires_at && " · "}
                {status?.token.expires_at && `expires in ${timeLeft(status.token.expires_at)}`}
              </span>
            )}
            <button type="button" className="btn link small" onClick={disconnect}>
              Use another token
            </button>
          </div>
        ) : (
          <form
            className="step-body connect-form"
            onSubmit={(e) => {
              e.preventDefault();
              connect();
            }}
          >
            {expired && (
              <div className="error-box small" role="alert">
                {status?.token.message ?? "Navify no longer accepts the saved token: it has probably expired."} Paste a new token below;
                until then kubeconfigs cannot be renewed and VMs cannot be added from Navify.
              </div>
            )}
            <button type="button" className="btn signin-btn" disabled title="Signing in with your Navify account is coming. For now, use an API token.">
              <LogIn size={16} aria-hidden /> Sign in with Navify <span className="soon">Soon</span>
            </button>
            <div className="or-line">
              <span>or use an API token</span>
            </div>
            <label className="field">
              <span>{expired ? "New Navify API token" : "Navify API token"}</span>
              <input
                type="password"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="na-cpapi-…"
                autoComplete="off"
                spellCheck={false}
                disabled={!available || connecting}
              />
            </label>
            <span className="faint small">
              Create one in the Navify Control Plane Console: Tokens › Create Token. It is saved only on this computer, in the app's data/ folder, so you paste it once.
            </span>
            {connectError && <div className="error-box small">{connectError}</div>}
            <div>
              <button type="submit" className="btn primary" disabled={!available || !token.trim() || connecting}>
                {connecting ? <Loader2 size={16} className="spin" aria-hidden /> : null}
                {connecting ? "Connecting…" : "Connect"}
              </button>
            </div>
          </form>
        )}
      </section>

      {/* ---- 2. pick VMs */}
      <section className={`panel add-step ${connected ? "" : "locked"}`} aria-labelledby="step-pick" aria-disabled={!connected}>
        <header className="step-head">
          <span className="step-num" aria-hidden>
            2
          </span>
          <div className="step-title">
            <h2 id="step-pick">Pick VMs</h2>
            <span className="muted small">
              {data
                ? `${data.edges.length} VM(s) named ${data.filters.map((f) => `${f}…`).join(" or ")}`
                : status
                  ? `VMs named ${status.filters.map((f) => `${f}…`).join(" or ")}`
                  : ""}
            </span>
          </div>
          {connected && data && (
            <div className="toolbar">
              <label className="search">
                <Search size={14} aria-hidden />
                <input className="input" type="search" placeholder="Filter by name…" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Filter VMs" />
              </label>
              <button type="button" className="btn ghost" onClick={() => load()} disabled={loading} title="Load the list again" aria-label="Reload">
                <RefreshCw size={16} className={loading ? "spin" : ""} aria-hidden />
              </button>
            </div>
          )}
        </header>

        <div className="step-body">
          {!connected ? (
            <p className="muted small">{expired ? "Paste a new token first: Navify's VMs are listed here." : "Connect to Navify first: its VMs are listed here."}</p>
          ) : !data ? (
            loading ? (
              <p className="muted small">
                <Loader2 size={15} className="spin" aria-hidden /> Loading the VMs from Navify…
              </p>
            ) : (
              <button type="button" className="btn" onClick={() => load()}>
                <RefreshCw size={15} aria-hidden /> Load the VMs
              </button>
            )
          ) : (
            <>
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
                    <span>
                      Select all{q ? " shown" : ""} ({selectable.length})
                    </span>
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
              <div className="kc-foot">
                <span className="muted small">Kubeconfigs are saved only on this computer and renewed from Navify before they expire.</span>
                <button
                  type="button"
                  className="btn primary"
                  onClick={() => data && start(data.edges.filter((e) => selected.has(e.id) && !pendingIds.has(e.id)))}
                  disabled={selected.size === 0}
                >
                  {selected.size > 1 ? `Add ${selected.size} VMs` : "Add VM"}
                </button>
              </div>
            </>
          )}
          {listError && <div className="error-box small">{listError}</div>}

          {/* ---- progress: the backend keeps going if this page is left or reloaded */}
          {jobs.length > 0 && (
            <div className="add-jobs">
              <div className="add-jobs-head">
                <strong>{pending ? `Adding ${pending} VM(s)…` : `Added ${jobs.filter((j) => j.state === "done").length} of ${jobs.length}`}</strong>
                <span className="muted small">
                  {pending
                    ? "Navify builds each kubeconfig on request, which can take a few minutes. You can leave this page: each VM shows up on the dashboard once it is saved."
                    : "They are checked every interval from now on."}
                </span>
                {finished > 0 && (
                  <button type="button" className="btn link small" onClick={clearFinished}>
                    Clear finished
                  </button>
                )}
              </div>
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
                      <button type="button" className="btn small-btn" onClick={() => start([j])} title="Ask Navify for this kubeconfig again">
                        <RotateCcw size={14} aria-hidden /> Retry
                      </button>
                    )}
                    {j.state === "done" &&
                      j.result?.vms.map((v) => (
                        <span key={v.key} className="toolbar">
                          <StatusBadge status={v.status} size="sm" title={v.error ?? v.reason ?? undefined} />
                          <a className="btn small-btn" href={vmHref(v)}>
                            Open
                          </a>
                        </span>
                      ))}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </section>

      {/* ---- or: a kubeconfig at hand */}
      <section className="panel add-step" aria-labelledby="step-kc">
        <header className="step-head">
          <span className="step-num alt" aria-hidden>
            <KeyRound size={14} />
          </span>
          <div className="step-title">
            <h2 id="step-kc">Have a kubeconfig?</h2>
            <span className="muted small">Upload or paste it instead. Each context in it becomes a VM.</span>
          </div>
        </header>
        <div className="step-body">
          <KubeconfigAdd disabled={!available} onAdded={onAdded} />
        </div>
      </section>

      {first && (
        <p className="faint small add-tip">
          You can also put kubeconfig files in the app's <code>kubeconfigs/</code> folder. To look around with a simulated fleet
          first, start the app with <code>start.bat --demo</code>.
        </p>
      )}
    </div>
  );
}
