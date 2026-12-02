interface Props {
  label: string;
  percent: number | null;
  detail?: string;
  warnAt?: number;
  dangerAt?: number;
}

/** Usage bar: the fill carries severity (accent → warning → critical); the track is a light step of the same hue. */
export function Meter({ label, percent, detail, warnAt = 75, dangerAt = 90 }: Props) {
  const level = percent == null ? "none" : percent >= dangerAt ? "danger" : percent >= warnAt ? "warn" : "ok";
  const width = percent == null ? 0 : Math.min(100, Math.max(0, percent));
  return (
    <div className="meter" title={detail}>
      <div className="meter-head">
        <span className="meter-label">{label}</span>
        <span className="meter-value">
          {percent == null ? "n/a" : `${Math.round(percent)}%`}
          {level === "danger" && <span className="meter-flag"> ✕ high</span>}
          {level === "warn" && <span className="meter-flag"> ! elevated</span>}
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
