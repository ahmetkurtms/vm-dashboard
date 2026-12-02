import { Check, ChevronRight, CircleX, Copy, Info, Lightbulb, TriangleAlert, type LucideIcon } from "lucide-react";
import { useState } from "react";
import type { Recommendation, RecommendationStep, Severity } from "../types";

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

export function recId(key: string): string {
  return `rec-${key.replace(/[^A-Za-z0-9_-]/g, "_")}`;
}

/** Scrolls to a recommendation and opens it (and the root cause it sits under). */
export function showRecommendation(key: string) {
  const el = document.getElementById(recId(key));
  if (!el) return;
  let d: HTMLElement | null = el;
  while (d) {
    if (d instanceof HTMLDetailsElement) d.open = true;
    d = d.parentElement;
  }
  el.scrollIntoView({ behavior: "smooth", block: "start" });
  el.classList.add("flash");
  window.setTimeout(() => el.classList.remove("flash"), 1500);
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

/** Why + what to do, shared by the panel and the pod drawer. */
export function RecDetails({ rec }: { rec: Recommendation }) {
  return (
    <>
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
      {rec.docs && (
        <a className="btn link small" href={rec.docs} target="_blank" rel="noreferrer">
          Read more ↗
        </a>
      )}
    </>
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

function RecCard({ rec, nested = false }: { rec: Recommendation; nested?: boolean }) {
  const consequences = rec.explained.length;
  return (
    <details className={`rec sev-${rec.severity} ${nested ? "nested" : ""}`} id={recId(rec.key)}>
      <summary>
        <ChevronRight size={16} className="chev" aria-hidden />
        <SeverityIcon severity={rec.severity} />
        <span className="rec-title">{rec.title}</span>
        {consequences > 0 && (
          <span className="rec-badge" title="Problems on this VM that this one causes">
            root cause of {consequences} more
          </span>
        )}
      </summary>
      <div className="rec-body">
        <RecDetails rec={rec} />
        {consequences > 0 && (
          <div className="rec-explained">
            <div className="rec-label">Caused by this. They clear up when it is fixed</div>
            {rec.explained.map((e) => (
              <RecCard key={e.key} rec={e} nested />
            ))}
          </div>
        )}
      </div>
    </details>
  );
}

interface Props {
  recommendations: Recommendation[];
  error: string | null;
}

export function RecommendationsPanel({ recommendations, error }: Props) {
  if (!recommendations.length && !error) return null;
  const top = recommendations[0];
  const critical = recommendations.filter((r) => r.severity === "critical").length;
  return (
    <details className={`panel recs ${top ? `sev-${top.severity}` : ""}`}>
      <summary className="recs-summary">
        <ChevronRight size={18} className="chev" aria-hidden />
        <Lightbulb size={18} className="recs-bulb" aria-hidden />
        <span className="panel-title">Recommended actions</span>
        <span className="chip recs-count">
          {recommendations.length}
          {critical > 0 && ` · ${critical} critical`}
        </span>
        {top && <span className="recs-top ellipsis">{top.title}</span>}
        <span className="recs-open small" aria-hidden />
      </summary>
      <div className="recs-list">
        {error && <div className="note-box small">{error}</div>}
        {recommendations.map((r) => (
          <RecCard key={r.key} rec={r} />
        ))}
        <p className="faint small rec-foot">
          Suggestions only: the dashboard changes nothing. Click an item to see why and what to do. The advice comes
          from <code>recommendations.yaml</code>, which your team can edit.
        </p>
      </div>
    </details>
  );
}
