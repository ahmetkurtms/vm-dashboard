import { Check, Monitor, Moon, Sun } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { Theme } from "../hooks";
import type { EditableSettings, SettingsView } from "../types";

const THEMES: { value: Theme; label: string; hint: string; Icon: typeof Sun }[] = [
  { value: "light", label: "Light", hint: "Light background, dark text", Icon: Sun },
  { value: "dark", label: "Dark", hint: "Dark background, light text", Icon: Moon },
  { value: "system", label: "Follow system", hint: "Matches your Windows / OS setting", Icon: Monitor },
];

type NumberKey = Exclude<keyof EditableSettings, "exclude_namespaces" | "critical_namespaces" | "display_names" | "allow_deleting_evicted_pods">;

/** Every number setting is a choice between a few sensible values. */
const CHOICES: { key: NumberKey; label: string; hint: string; options: number[]; format: (n: number) => string }[] = [
  { key: "interval_minutes", label: "Check every", hint: "How often all VMs are checked.", options: [5, 10, 15, 30, 60], format: (n) => (n >= 60 ? `${n / 60} h` : `${n} min`) },
  { key: "history_days", label: "Keep history for", hint: "Older checks are deleted from the local database.", options: [1, 3, 7, 14, 30], format: (n) => `${n} day${n === 1 ? "" : "s"}` },
  { key: "usage_warning_percent", label: "Warn when CPU or memory is above", hint: "A VM above this usage is flagged under Needs attention.", options: [70, 75, 80, 85, 90, 95], format: (n) => `${n}%` },
  { key: "evicted_unhealthy_count", label: "Mark a VM unhealthy at", hint: "A VM with this many evicted pods or more is Unhealthy. Fewer only show as an issue.", options: [3, 5, 10, 20, 50], format: (n) => `${n} evicted pods` },
  { key: "pending_grace_minutes", label: "Flag a pending pod after", hint: "Pods that are starting get this long before they count as a problem.", options: [1, 2, 5, 10, 15], format: (n) => `${n} min` },
  { key: "request_timeout_seconds", label: "API request timeout", hint: "How long to wait for each Kubernetes API call.", options: [5, 10, 20, 30, 60], format: (n) => `${n} s` },
  { key: "auth_plugin_timeout_seconds", label: "Login plugin timeout", hint: "How long a login (e.g. kubectl oidc-login in the browser) may take.", options: [30, 60, 120, 300, 600], format: (n) => (n >= 60 ? `${n / 60} min` : `${n} s`) },
  { key: "max_parallel_clusters", label: "Clusters checked at the same time", hint: "Higher is faster with many VMs, but uses more of this computer.", options: [2, 4, 8, 16], format: (n) => String(n) },
];
const GROUPS: { title: string; keys: NumberKey[] }[] = [
  { title: "Checks", keys: ["interval_minutes", "history_days"] },
  { title: "Health rules", keys: ["usage_warning_percent", "evicted_unhealthy_count", "pending_grace_minutes"] },
  { title: "Connection", keys: ["request_timeout_seconds", "auth_plugin_timeout_seconds", "max_parallel_clusters"] },
];

function Choice({ value, options, format, onChange, label }: { value: number; options: number[]; format: (n: number) => string; onChange: (n: number) => void; label: string }) {
  // a value set by hand in config.yaml stays selectable
  const all = options.includes(value) ? options : [...options, value].sort((a, b) => a - b);
  return (
    <div className="choice" role="radiogroup" aria-label={label}>
      {all.map((n) => (
        <button key={n} type="button" role="radio" aria-checked={n === value} className={n === value ? "on" : ""} onClick={() => onChange(n)}>
          {format(n)}
        </button>
      ))}
    </div>
  );
}

const sameList = (a: string[], b: string[]) => a.length === b.length && [...a].sort().join("\n") === [...b].sort().join("\n");

interface Props {
  theme: Theme;
  setTheme: (t: Theme) => void;
  onSaved: () => void;
}

export function SettingsPage({ theme, setTheme, onSaved }: Props) {
  const [view, setView] = useState<SettingsView | null>(null);
  const [draft, setDraft] = useState<EditableSettings | null>(null);
  const [names, setNames] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  function load(v: SettingsView) {
    setView(v);
    setDraft(v.values);
    setNames(Object.fromEntries(v.clusters.map((c) => [c.id, c.display_name])));
  }

  useEffect(() => {
    api.settings().then(load, (e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  const changes = useMemo(() => {
    if (!view || !draft) return {};
    const out: Partial<EditableSettings> = {};
    for (const c of CHOICES) if (draft[c.key] !== view.values[c.key]) (out as Record<string, number>)[c.key] = draft[c.key];
    if (draft.allow_deleting_evicted_pods !== view.values.allow_deleting_evicted_pods) out.allow_deleting_evicted_pods = draft.allow_deleting_evicted_pods;
    if (!sameList(draft.exclude_namespaces, view.values.exclude_namespaces)) out.exclude_namespaces = draft.exclude_namespaces;
    if (!sameList(draft.critical_namespaces, view.values.critical_namespaces)) out.critical_namespaces = draft.critical_namespaces;
    const renamed = view.clusters.filter((c) => (names[c.id] ?? "").trim() !== c.display_name);
    if (renamed.length) out.display_names = Object.fromEntries(renamed.map((c) => [c.id, (names[c.id] ?? "").trim()]));
    return out;
  }, [view, draft, names]);
  const dirty = Object.keys(changes).length > 0;

  async function save() {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const v = await api.saveSettings(changes);
      load(v);
      setNotice(v.saved ? `Saved to ${v.config_path}. Changes are already in effect.` : "Applied until the app restarts (demo data is never saved to config.yaml).");
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  const toggleNs = (key: "exclude_namespaces" | "critical_namespaces", ns: string) =>
    draft &&
    setDraft({ ...draft, [key]: draft[key].includes(ns) ? draft[key].filter((x) => x !== ns) : [...draft[key], ns] });

  return (
    <>
      <h1 className="page-heading">Settings</h1>

      <section className="panel">
        <h2 className="panel-title">Theme</h2>
        <p className="muted settings-hint">Saved in this browser.</p>
        <div className="theme-options" role="radiogroup" aria-label="Theme">
          {THEMES.map(({ value, label, hint, Icon }) => (
            <button key={value} type="button" role="radio" aria-checked={theme === value} className={`theme-option ${theme === value ? "selected" : ""}`} onClick={() => setTheme(value)}>
              <span className={`theme-preview preview-${value}`} aria-hidden>
                <Icon size={26} />
              </span>
              <span className="theme-text">
                <strong>{label}</strong>
                <span className="muted">{hint}</span>
              </span>
              {theme === value && <Check size={20} className="theme-check" aria-hidden />}
            </button>
          ))}
        </div>
      </section>

      {error && <div className="error-box">{error}</div>}
      {!view || !draft ? (
        !error && <p className="muted">Loading settings…</p>
      ) : (
        <>
          {view.demo && (
            <div className="note-box">With demo data, changes apply until the app restarts and are not written to config.yaml.</div>
          )}

          {GROUPS.map((g) => (
            <section key={g.title} className="panel">
              <h2 className="panel-title">{g.title}</h2>
              <div className="setting-rows">
                {g.keys.map((k) => {
                  const c = CHOICES.find((x) => x.key === k)!;
                  return (
                    <div key={k} className="setting-row">
                      <div className="setting-text">
                        <strong>{c.label}</strong>
                        <span className="muted">{c.hint}</span>
                      </div>
                      <Choice label={c.label} value={draft[k]} options={c.options} format={c.format} onChange={(n) => setDraft({ ...draft, [k]: n })} />
                    </div>
                  );
                })}
              </div>
            </section>
          ))}

          <section className="panel">
            <h2 className="panel-title">Changes on the VMs</h2>
            <div className="setting-rows">
              <div className="setting-row">
                <div className="setting-text">
                  <strong>Deleting pods</strong>
                  <span className="muted">
                    The VM page can delete pods, as OpenLens can: finished ones (evicted, succeeded or failed) for one service or the whole VM, one chosen pod, or every pod of a namespace. It is the only change the dashboard makes on a cluster; turn it off to keep the dashboard read-only.
                    {view.demo && " With demo data nothing is really deleted."}
                  </span>
                </div>
                <Choice
                  label="Deleting pods"
                  value={draft.allow_deleting_evicted_pods ? 1 : 0}
                  options={[1, 0]}
                  format={(n) => (n ? "Allowed" : "Off")}
                  onChange={(n) => setDraft({ ...draft, allow_deleting_evicted_pods: n === 1 })}
                />
              </div>
            </div>
          </section>

          <section className="panel">
            <h2 className="panel-title">Namespaces that make a VM unhealthy</h2>
            <p className="muted settings-hint">
              An unhealthy service in a ticked namespace (your project's services) makes the VM Unhealthy. An unhealthy service in any other namespace
              only makes it Warning. Everything else that makes a VM Unhealthy (a node that is down, too many evicted pods) does so in every namespace.
              With none ticked, every namespace counts.
            </p>
            {view.namespaces.length ? (
              <div className="ns-grid">
                {view.namespaces.map((ns) => (
                  <label key={ns} className={`ns-option ${draft.critical_namespaces.includes(ns) ? "on" : ""}`}>
                    <input type="checkbox" checked={draft.critical_namespaces.includes(ns)} onChange={() => toggleNs("critical_namespaces", ns)} />
                    {ns}
                  </label>
                ))}
              </div>
            ) : (
              <p className="faint">No namespaces seen yet. They appear after the first successful check.</p>
            )}
          </section>

          <section className="panel">
            <h2 className="panel-title">Hidden namespaces</h2>
            <p className="muted settings-hint">Ticked namespaces are not checked at all: their services and pods disappear from every VM from the next check on.</p>
            {view.namespaces.length ? (
              <div className="ns-grid">
                {view.namespaces.map((ns) => (
                  <label key={ns} className={`ns-option ${draft.exclude_namespaces.includes(ns) ? "on" : ""}`}>
                    <input type="checkbox" checked={draft.exclude_namespaces.includes(ns)} onChange={() => toggleNs("exclude_namespaces", ns)} />
                    {ns}
                  </label>
                ))}
              </div>
            ) : (
              <p className="faint">No namespaces seen yet. They appear after the first successful check.</p>
            )}
          </section>

          {view.clusters.length > 0 && !view.demo && (
            <section className="panel">
              <h2 className="panel-title">VM names</h2>
              <p className="muted settings-hint">Leave empty to use the name from the kubeconfig.</p>
              <div className="name-rows">
                {view.clusters.map((c) => (
                  <label key={c.id} className="name-row">
                    <span className="name-context wrap">
                      {c.context}
                    </span>
                    <input
                      className="input"
                      value={names[c.id] ?? ""}
                      maxLength={100}
                      placeholder={c.context}
                      onChange={(e) => setNames({ ...names, [c.id]: e.target.value })}
                      aria-label={`Display name for ${c.context}`}
                    />
                  </label>
                ))}
              </div>
            </section>
          )}

          <section className="panel">
            <h2 className="panel-title">Where VMs come from</h2>
            <p className="muted settings-hint">
              These decide which files are read and which login programs run, so they can only be changed in{" "}
              <code>{view.config_path}</code>.
            </p>
            <dl className="facts settings-facts">
              <dt>Kubeconfigs</dt>
              <dd className="mono">{view.demo ? "demo data" : view.read_only.kubeconfigs.join(", ") || "none"}</dd>
              <dt>Added from app</dt>
              <dd className="mono">{view.read_only.kubeconfig_dir}</dd>
              <dt>Extra PATH</dt>
              <dd className="mono">{view.read_only.extra_path.join(", ") || "none"}</dd>
            </dl>
          </section>

          <div className={`save-bar ${dirty || notice ? "show" : ""}`} role="status">
            {dirty ? (
              <>
                <span>
                  <strong>{Object.keys(changes).length}</strong> unsaved change{Object.keys(changes).length > 1 ? "s" : ""}
                </span>
                <button type="button" className="btn" onClick={() => load(view)} disabled={saving}>
                  Discard
                </button>
                <button type="button" className="btn primary" onClick={save} disabled={saving}>
                  {saving ? "Saving…" : view.can_save ? "Save to config.yaml" : "Apply"}
                </button>
              </>
            ) : (
              notice && (
                <>
                  <Check size={18} className="text-healthy" aria-hidden />
                  <span>{notice}</span>
                </>
              )
            )}
          </div>
        </>
      )}
    </>
  );
}
