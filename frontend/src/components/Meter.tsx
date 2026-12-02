interface Props {
  label: string;
  percent: number | null;
  detail?: string;
  warnAt?: number;
  dangerAt?: number;
}

export const meterLevel = (percent: number | null, warnAt = 75, dangerAt = 90) =>
  percent == null ? "none" : percent >= dangerAt ? "danger" : percent >= warnAt ? "warn" : "ok";

/** Usage bar: the fill carries severity (accent → warning → critical), the value text repeats it. */
export function Meter({ label, percent, detail, warnAt = 75, dangerAt = 90 }: Props) {
  const level = meterLevel(percent, warnAt, dangerAt);
  const width = percent == null ? 0 : Math.min(100, Math.max(0, percent));
  return (
    <div className="meter" title={detail}>
      <div className="meter-head">
        <span className="meter-label">{label}</span>
        <span className={`meter-value ${level === "danger" ? "meter-danger-text" : level === "warn" ? "meter-warn-text" : ""}`}>
          {percent == null ? "n/a" : `${Math.round(percent)}%`}
          {level === "danger" && <span className="sr-only"> (high)</span>}
          {level === "warn" && <span className="sr-only"> (elevated)</span>}
        </span>
      </div>
      <div
        className={`meter-track meter-${level}`}
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent ?? undefined}
      >
        <div className="meter-fill" style={{ width: `${width}%` }} />
      </div>
      {detail && <div className="meter-detail">{detail}</div>}
    </div>
  );
}

/** Compact inline bar + percentage for table cells. */
export function MiniMeter({ percent, label }: { percent: number | null; label: string }) {
  if (percent == null) return <span className="faint">—</span>;
  const level = meterLevel(percent);
  return (
    <div className={`mini-meter ${level}`} title={`${label} ${Math.round(percent)}%`}>
      <div className="bar" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <div className="fill" style={{ width: `${Math.min(100, Math.max(0, percent))}%` }} />
      </div>
      <span className={`pct ${level === "danger" ? "meter-danger-text" : level === "warn" ? "meter-warn-text" : ""}`}>
        {Math.round(percent)}%
      </span>
    </div>
  );
}
