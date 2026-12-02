import { useState } from "react";
import type { Recommendation, RecommendationStep, Severity } from "../types";

export const SEVERITY_ICON: Record<Severity, string> = { critical: "✕", warning: "!", info: "i" };
export const SEVERITY_LABEL: Record<Severity, string> = { critical: "Critical", warning: "Warning", info: "Info" };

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
      className="btn ghost copy-btn"
      onClick={() => {
        navigator.clipboard.writeText(text).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        });
      }}
      aria-label="Copy command"
    >
      {copied ? "✓ Copied" : "Copy"}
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
                ⚠ changes the cluster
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
        <span className={`sev-icon sev-${rec.severity}`} aria-label={SEVERITY_LABEL[rec.severity]}>
          {SEVERITY_ICON[rec.severity]}
        </span>
        <span className="rec-title">{rec.title}</span>
        {consequences > 0 && (
          <span className="rec-badge" title="Problems on this VM that this one causes">
            root cause of {consequences} more
          </span>
        )}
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
        {rec.docs && (
          <a className="small" href={rec.docs} target="_blank" rel="noreferrer">
            Read more ↗
          </a>
        )}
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
        <span aria-hidden>💡</span>
        <strong>Recommended actions</strong>
        <span className="recs-count">
          {recommendations.length}
          {critical > 0 && ` · ${critical} critical`}
        </span>
        {top && <span className="recs-top">{top.title}</span>}
        <span className="recs-open muted small" aria-hidden />
      </summary>
      <div className="recs-list">
        {error && <div className="note-box small">{error}</div>}
        {recommendations.map((r) => (
          <RecCard key={r.key} rec={r} />
        ))}
        <p className="muted small rec-foot">
          Suggestions only: the dashboard changes nothing. Click an item to see why and what to do. The advice comes
          from <code>recommendations.yaml</code>, which your team can edit.
        </p>
      </div>
    </details>
  );
}
