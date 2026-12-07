import { FileUp, ClipboardPaste } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { AddKubeconfigResult, KubeconfigCheck } from "../types";
import { StatusBadge } from "./StatusBadge";

type Mode = "file" | "paste";
const MAX_BYTES = 1024 * 1024;

interface Props {
  disabled?: boolean; // adding is not available here (demo data)
  onAdded: () => void;
}

const vmHref = (v: AddKubeconfigResult["vms"][number]) => `#/vm/${encodeURIComponent(v.cluster_id)}/${encodeURIComponent(v.node ?? "_")}`;

/** Add VMs from a kubeconfig: upload the file or paste its text. It is read and shown first; nothing runs until Add. */
export function KubeconfigAdd({ disabled = false, onAdded }: Props) {
  const [mode, setMode] = useState<Mode>("file");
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
    setFileName(file.name);
    if (file.size > MAX_BYTES) {
      setContent("");
      setError("That file is larger than 1 MB, which is not a normal kubeconfig.");
      return;
    }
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

  if (result) {
    return (
      <div className="kc-add">
        <div className="note-box ok-box small">
          Saved as <code>kubeconfigs/{result.file}</code> and checked {result.vms.length === 1 ? "1 VM" : `${result.vms.length} VMs`}. It is
          checked every interval from now on.
        </div>
        <ul className="list">
          {result.vms.map((v) => (
            <li key={v.key} className="list-row">
              <div className="list-main">
                <strong>{v.name}</strong>
                <div className="small muted">{v.error ?? v.reason}</div>
              </div>
              <StatusBadge status={v.status} size="sm" />
              <a className="btn small-btn" href={vmHref(v)}>
                Open
              </a>
            </li>
          ))}
        </ul>
        <div className="toolbar">
          <button type="button" className="btn" onClick={reset}>
            Add another
          </button>
        </div>
      </div>
    );
  }

  const n = check?.contexts.length ?? 0;
  return (
    <div className="kc-add">
      <div className="segmented" role="group" aria-label="How to give the kubeconfig">
        <button type="button" aria-pressed={mode === "file"} onClick={() => setMode("file")} disabled={disabled || saving}>
          <FileUp size={15} aria-hidden /> Upload file
        </button>
        <button type="button" aria-pressed={mode === "paste"} onClick={() => setMode("paste")} disabled={disabled || saving}>
          <ClipboardPaste size={15} aria-hidden /> Paste text
        </button>
      </div>

      {mode === "file" ? (
        <div
          className={`dropzone ${dragging ? "dragging" : ""} ${disabled ? "disabled" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            if (!disabled) setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            if (!disabled) readFile(e.dataTransfer.files[0]);
          }}
          onClick={() => !disabled && fileInput.current?.click()}
          role="button"
          tabIndex={disabled ? -1 : 0}
          aria-disabled={disabled}
          onKeyDown={(e) => !disabled && (e.key === "Enter" || e.key === " ") && fileInput.current?.click()}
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
          disabled={disabled}
          aria-label="Kubeconfig text"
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
                  <td>{c.context}</td>
                  <td className="small">{c.server ?? "–"}</td>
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

      <div className="kc-foot">
        <span className="muted small">
          Saved only on this computer, in the app's <code>kubeconfigs/</code> folder.
        </span>
        <button type="button" className="btn primary" onClick={add} disabled={disabled || !check?.ok || saving || checking}>
          {saving ? "Adding and checking…" : n > 1 ? `Add ${n} VMs` : "Add VM"}
        </button>
      </div>
    </div>
  );
}
