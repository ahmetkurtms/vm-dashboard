import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { AddKubeconfigResult, KubeconfigCheck, NavifyJob } from "../types";
import { NavifyPicker } from "./NavifyPicker";
import { StatusBadge } from "./StatusBadge";

type Mode = "navify" | "file" | "paste";
const MAX_BYTES = 1024 * 1024;

interface Props {
  onClose: () => void;
  onAdded: () => void;
  navifyJobs: NavifyJob[]; // edges being added from Navify in the background
  onNavifyJobs: (jobs: NavifyJob[]) => void;
}

/** Add VMs: pick them from Navify, or give a kubeconfig (upload a file or paste its text). */
export function AddVMDialog({ onClose, onAdded, navifyJobs, onNavifyJobs }: Props) {
  const [mode, setMode] = useState<Mode>("navify");
  const [content, setContent] = useState("");
  const [fileName, setFileName] = useState<string | null>(null);
  const [displayName, setDisplayName] = useState("");
  const [check, setCheck] = useState<KubeconfigCheck | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<AddKubeconfigResult | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const busy = saving; // Navify downloads run in the background, so they never keep the dialog open

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, busy]);

  // Check the kubeconfig shortly after it changes (reads it only; nothing runs, nothing is saved).
  useEffect(() => {
    setCheck(null);
    setError(null);
    if (!content.trim()) return;
    let cancelled = false;
    const t = setTimeout(async () => {
      setChecking(true);
      try {
        const c = await api.checkKubeconfig(content);
        if (!cancelled) setCheck(c);
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      } finally {
        if (!cancelled) setChecking(false);
      }
    }, 350);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [content]);

  async function readFile(file: File | undefined) {
    if (!file) return;
    if (file.size > MAX_BYTES) {
      setFileName(file.name);
      setContent("");
      setError("That file is larger than 1 MB, which is not a normal kubeconfig.");
      return;
    }
    setFileName(file.name);
    setContent(await file.text());
  }

  async function add() {
    setSaving(true);
    setError(null);
    try {
      const r = await api.addKubeconfig(content, check?.contexts.length === 1 ? displayName.trim() : undefined);
      setResult(r);
      onAdded();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  function reset() {
    setResult(null);
    setContent("");
    setFileName(null);
    setDisplayName("");
    setCheck(null);
    setError(null);
  }

  const n = check?.contexts.length ?? 0;
  const vmHref = (v: AddKubeconfigResult["vms"][number]) =>
    `#/vm/${encodeURIComponent(v.cluster_id)}/${encodeURIComponent(v.node ?? "_")}`;

  return (
    <div className="modal-backdrop" onClick={() => !busy && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-label="Add VM" onClick={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <h2 className="modal-title">Add VM</h2>
            <div className="muted small">
              {mode === "navify"
                ? "Pick VMs from Navify; their kubeconfigs are downloaded and added for you."
                : "Give the kubeconfig you use to connect to the VM. Each context in it becomes a VM."}
            </div>
          </div>
          <button className="btn ghost" onClick={onClose} disabled={busy} aria-label="Close">
            <X size={18} aria-hidden />
          </button>
        </header>

        {result ? (
          <>
            <div className="note-box ok-box">
              ✓ Saved as <code>kubeconfigs/{result.file}</code> and checked {result.vms.length} VM(s). It is checked every
              interval from now on.
            </div>
            <ul className="list">
              {result.vms.map((v) => (
                <li key={v.key} className="list-row">
                  <div className="list-main">
                    <strong>{v.name}</strong>
                    <div className="small muted">{v.error ?? v.reason}</div>
                  </div>
                  <StatusBadge status={v.status} size="sm" />
                  <a className="btn small-btn" href={vmHref(v)} onClick={onClose}>
                    Open
                  </a>
                </li>
              ))}
            </ul>
            <footer className="modal-foot">
              <button className="btn" onClick={reset}>
                Add another
              </button>
              <button className="btn primary" onClick={onClose}>
                Done
              </button>
            </footer>
          </>
        ) : (
          <>
            <div className="tabs" role="tablist">
              <button role="tab" aria-selected={mode === "navify"} className={`tab ${mode === "navify" ? "active" : ""}`}
                      onClick={() => setMode("navify")} disabled={busy}>
                From Navify
              </button>
              <button role="tab" aria-selected={mode === "file"} disabled={busy} className={`tab ${mode === "file" ? "active" : ""}`}
                      onClick={() => setMode("file")}>
                Upload file
              </button>
              <button role="tab" aria-selected={mode === "paste"} disabled={busy} className={`tab ${mode === "paste" ? "active" : ""}`}
                      onClick={() => setMode("paste")}>
                Paste text
              </button>
            </div>

            {mode === "navify" ? (
              <NavifyPicker jobs={navifyJobs} onJobs={onNavifyJobs} onClose={onClose} />
            ) : (
              <>
              {mode === "file" ? (
                <div
                  className={`dropzone ${dragging ? "dragging" : ""}`}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragging(true);
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragging(false);
                    readFile(e.dataTransfer.files[0]);
                  }}
                  onClick={() => fileInput.current?.click()}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && fileInput.current?.click()}
                >
                  <input ref={fileInput} type="file" hidden onChange={(e) => readFile(e.target.files?.[0])} />
                  {fileName ? (
                    <>
                      <strong>{fileName}</strong>
                      <span className="muted small">Click or drop another file to replace it</span>
                    </>
                  ) : (
                    <>
                      <strong>Drop a kubeconfig file here, or click to choose one</strong>
                      <span className="muted small">e.g. config, k3s.yaml, the file you import into your Kubernetes client</span>
                    </>
                  )}
                </div>
              ) : (
                <textarea
                  className="kc-text"
                  placeholder={"apiVersion: v1\nkind: Config\nclusters:\n- name: ...\n  cluster:\n    server: https://...:6443\nusers: ...\ncontexts: ..."}
                  value={content}
                  onChange={(e) => {
                    setFileName(null);
                    setContent(e.target.value);
                  }}
                  spellCheck={false}
                  autoFocus
                />
              )}

              {checking && <div className="muted small">Checking…</div>}
              {error && <div className="error-box small">{error}</div>}
              {check && check.errors.length > 0 && (
                <div className="error-box small">
                  {check.errors.map((e) => (
                    <div key={e}>✕ {e}</div>
                  ))}
                </div>
              )}

              {check && check.contexts.length > 0 && (
                <div className="kc-preview">
                  <div className="small muted">This adds {n === 1 ? "1 VM" : `${n} VMs`}:</div>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Context</th>
                        <th>Server</th>
                        <th>Logs in with</th>
                      </tr>
                    </thead>
                    <tbody>
                      {check.contexts.map((c) => (
                        <tr key={c.context}>
                          <td className="mono">{c.context}</td>
                          <td className="mono small">{c.server ?? "–"}</td>
                          <td className="small">{c.auth}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {check && check.exec_commands.length > 0 && (
                <div className="note-box small">
                  ! To log in, this kubeconfig runs{" "}
                  {check.exec_commands.map((c) => (
                    <code key={c}>{c}</code>
                  ))}{" "}
                  on this computer at every check. Only add kubeconfigs from people you trust.
                </div>
              )}
              {check && check.warnings.length > 0 && (
                <div className="note-box small">
                  {check.warnings.map((w) => (
                    <div key={w}>! {w}</div>
                  ))}
                </div>
              )}

              {check?.ok && (
                <label className="field">
                  <span>Display name {n === 1 ? "(optional)" : ""}</span>
                  <input
                    type="text"
                    value={displayName}
                    maxLength={100}
                    disabled={n !== 1}
                    placeholder={n === 1 ? check.contexts[0].context : "Each VM is named after its context"}
                    onChange={(e) => setDisplayName(e.target.value)}
                  />
                </label>
              )}

              <footer className="modal-foot">
                <span className="muted small foot-note">
                  Saved only on this computer, in the app's <code>kubeconfigs/</code> folder.
                </span>
                <button className="btn" onClick={onClose} disabled={saving}>
                  Cancel
                </button>
                <button className="btn primary" onClick={add} disabled={!check?.ok || saving || checking}>
                  {saving ? "Adding and checking…" : n > 1 ? `Add ${n} VMs` : "Add VM"}
                </button>
              </footer>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}
