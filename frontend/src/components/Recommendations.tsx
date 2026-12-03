import { Check, ChevronRight, CircleX, Copy, Info, Lightbulb, TriangleAlert, X, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import type { PodInfo, Recommendation, RecommendationStep, Severity } from "../types";

const SEVERITY_ICONS: Record<Severity, LucideIcon> = { critical: CircleX, warning: TriangleAlert, info: Info };
export const SEVERITY_LABEL: Record<Severity, string> = { critical: "Critical", warning: "Warning", info: "Info" };

/** Severity icon in the severity colour, labelled for screen readers (never colour alone). */
export function SeverityIcon({ severity, size = 17 }: { severity: Severity; size?: number }) {
  const Icon = SEVERITY_ICONS[severity];
  return <Icon className={`sev-icon sev-${severity}`} size={size} strokeWidth={2.25} role="img" aria-label={SEVERITY_LABEL[severity]} />;
}

/** Every recommendation, including the ones nested under a root cause. */
export function flatten(recs: Recommendation[]): Recommendation[] {
  return recs.flatMap((r) => [r, ...flatten(r.explained)]);
}

const covers = (r: Recommendation, pod: string): boolean => r.pods.includes(pod) || r.explained.some((e) => covers(e, pod));

/** A recommendation shown for a pod, and why it is shown there. */
export interface PodAdvice {
  rec: Recommendation;
  role: "root" | "pod" | "service";
}

/**
 * The advice for one pod: the root cause behind its problem first (e.g. the VM's DiskPressure), then the
 * advice about the pod itself, then advice about its service as a whole (e.g. a version that differs).
 */
export function adviceForPod(recs: Recommendation[], pod: PodInfo, serviceId?: string): PodAdvice[] {
  const id = `${pod.namespace}/${pod.name}`;
  const all = flatten(recs);
  const roots = recs.filter((r) => !r.pods.includes(id) && r.explained.some((e) => covers(e, id)));
  const own = all.filter((r) => r.pods.includes(id));
  const service = serviceId
    ? all.filter((r) => r.level === "service" && r.services.includes(serviceId) && !own.includes(r))
    : [];
  return [
    ...roots.map((rec) => ({ rec, role: "root" as const })),
    ...own.map((rec) => ({ rec, role: "pod" as const })),
    ...service.map((rec) => ({ rec, role: "service" as const })),
  ];
}

/** Advice about the VM itself (unreachable, node conditions, high usage...), which no single pod opens. */
export function vmAdvice(recs: Recommendation[]): Recommendation[] {
  return recs.filter((r) => r.level === "vm" || r.level === "node");
}

/** The pod a service's "What to do" link opens: one the advice is about, else one with a problem. */
export function podForAdvice(pods: PodInfo[], advice: Recommendation): PodInfo | undefined {
  const covered = flatten([advice]);
  return (
    pods.find((p) => covered.some((r) => r.pods.includes(`${p.namespace}/${p.name}`))) ??
    pods.find((p) => p.status !== "healthy") ??
    pods[0]
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="btn copy-btn"
      onClick={() => {
        navigator.clipboard.writeText(text).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        });
      }}
      aria-label="Copy command"
    >
      {copied ? <Check size={14} aria-hidden /> : <Copy size={14} aria-hidden />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

export function Steps({ steps }: { steps: RecommendationStep[] }) {
  if (!steps.length) return null;
  return (
    <ol className="rec-steps">
      {steps.map((s, i) => (
        <li key={i}>
          <div>
            {s.text}
            {s.destructive && (
              <span className="destructive" title="This changes the cluster. Check before you run it.">
                <TriangleAlert size={13} aria-hidden /> changes the cluster
              </span>
            )}
          </div>
          {s.command && (
            <div className="cmd">
              <code>{s.command}</code>
              <CopyButton text={s.command} />
            </div>
          )}
        </li>
      ))}
    </ol>
  );
}

const ROLE_LABEL: Record<PodAdvice["role"], string | null> = {
  root: "Root cause",
  pod: null,
  service: "Whole service",
};

/** One recommendation: its title until clicked, then why and what to do. */
export function RecItem({ rec, role = "pod" }: { rec: Recommendation; role?: PodAdvice["role"] }) {
  const tag = ROLE_LABEL[role];
  const consequences = flatten(rec.explained);
  return (
    <details className={`rec sev-${rec.severity}`}>
      <summary>
        <ChevronRight size={16} className="chev" aria-hidden />
        <SeverityIcon severity={rec.severity} />
        <span className="rec-title">{rec.title}</span>
        {tag && <span className="rec-badge">{tag}</span>}
      </summary>
      <div className="rec-body">
        {rec.why.length > 0 && (
          <div>
            <div className="rec-label">Why</div>
            <ul className="rec-why">
              {rec.why.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </div>
        )}
        {rec.steps.length > 0 && (
          <div>
            <div className="rec-label">What to do</div>
            <Steps steps={rec.steps} />
          </div>
        )}
        {consequences.length > 0 && (
          <div>
            <div className="rec-label">Also caused by this, clears up when it is fixed</div>
            <ul className="rec-why">
              {consequences.map((c) => (
                <li key={c.key}>{c.title}</li>
              ))}
            </ul>
          </div>
        )}
        {rec.docs && (
          <a className="btn link small" href={rec.docs} target="_blank" rel="noreferrer">
            Read more ↗
          </a>
        )}
      </div>
    </details>
  );
}

/** The "What to do" section of a side panel. */
export function AdviceSection({ items, error }: { items: PodAdvice[]; error?: string | null }) {
  if (!items.length && !error) return null;
  return (
    <section className="advice-section">
      <h3 className="section-title advice-title">
        <Lightbulb size={19} aria-hidden /> What to do
      </h3>
      {error && <div className="note-box small">{error}</div>}
      {items.map(({ rec, role }) => (
        <RecItem key={rec.key} rec={rec} role={role} />
      ))}
      <p className="faint small rec-foot">
        Suggestions only: the dashboard changes nothing. The advice comes from <code>recommendations.yaml</code>, which
        your team can edit.
      </p>
    </section>
  );
}

/** "What to do" link that opens a side panel with the advice. */
export function AdviceLink({ advice, onOpen }: { advice: Recommendation; onOpen: () => void }) {
  return (
    <button
      type="button"
      className="btn link small advice-link"
      onClick={(e) => {
        e.stopPropagation();
        onOpen();
      }}
      title={advice.title}
    >
      <Lightbulb size={15} aria-hidden /> What to do
    </button>
  );
}

/** Side panel with the advice about the VM itself. */
export function VMAdviceDrawer({ name, recs, error, onClose }: { name: string; recs: Recommendation[]; error: string | null; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" role="dialog" aria-label={`What to do on ${name}`} onClick={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <div>
            <div className="muted small">VM</div>
            <h2 className="drawer-title">{name}</h2>
          </div>
          <button className="btn ghost" onClick={onClose} aria-label="Close">
            <X size={18} aria-hidden />
          </button>
        </header>
        <AdviceSection items={recs.map((rec) => ({ rec, role: "pod" as const }))} error={error} />
        <p className="muted small">The advice about a single pod is in that pod's panel: click the pod on the VM page.</p>
      </aside>
    </div>
  );
}
