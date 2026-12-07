import { useState } from "react";
import type { Status } from "../types";
import { StatusIcon } from "./StatusBadge";

export interface Slice {
  key: string;
  label: string;
  value: number;
  status: Status; // colour + icon
}

interface Props {
  slices: Slice[];
  centerLabel: string; // e.g. "VMs"
  unit: [string, string]; // singular, plural (screen readers)
  selected?: string | null;
  onSelect?: (key: string | null) => void;
  size?: number;
  hideZero?: string[]; // legend rows to omit while their value is 0
  big?: boolean; // larger centre figure and legend
  row?: boolean; // legend as a row of tiles instead of a column (saves height)
  bare?: boolean; // only a small ring: no centre figure, no legend (the caller shows the numbers)
}

const R = 46;
const STROKE = 13;
const C = 2 * Math.PI * R;
const GAP = 2; // px of surface between slices

/**
 * Status donut. Hover a slice (or a legend row) to see its number in the centre; click either to toggle it as a
 * filter. The legend beside it has icon, label, count and share for every status.
 */
export function Donut({ slices, centerLabel, unit, selected = null, onSelect, size = 132, hideZero = [], big = false, row = false, bare = false }: Props) {
  const [hot, setHot] = useState<string | null>(null); // the slice under the mouse
  const stroke = bare ? 22 : STROKE; // a thicker ring stays readable when small
  const total = slices.reduce((n, s) => n + s.value, 0);
  const visible = slices.filter((s) => s.value > 0);
  const focus = slices.find((s) => s.key === (hot ?? selected) && s.value > 0); // shown in the centre

  let offset = 0;
  const arcs = visible.map((s) => {
    const full = (s.value / total) * C;
    const len = visible.length > 1 ? Math.max(full - GAP, 0.5) : full;
    const arc = { ...s, len, offset };
    offset += full;
    return arc;
  });

  const pct = (v: number) => (total ? Math.round((v / total) * 100) : 0);
  const toggle = (key: string) => onSelect?.(selected === key ? null : key);

  const ring = (
    <div className={`donut ${big ? "big" : ""}`} style={{ width: size, height: size }}>
        <svg
          viewBox="0 0 120 120"
          width={size}
          height={size}
          role="img"
          aria-label={`${centerLabel} by status: ${slices.map((s) => `${s.value} ${s.label}`).join(", ")}`}
        >
          <g transform="rotate(-90 60 60)">
            {total === 0 && <circle className="donut-track" cx={60} cy={60} r={R} strokeWidth={stroke} />}
            {arcs.map((a) => (
              <circle
                key={a.key}
                className={`donut-seg s-${a.status} ${onSelect ? "clickable" : ""} ${selected && selected !== a.key && hot !== a.key ? "dim" : ""}`}
                cx={60}
                cy={60}
                r={R}
                strokeWidth={hot === a.key ? stroke + 4 : stroke}
                strokeDasharray={`${a.len} ${C - a.len}`}
                strokeDashoffset={-a.offset}
                onMouseEnter={() => setHot(a.key)}
                onMouseLeave={() => setHot(null)}
                onClick={onSelect ? () => toggle(a.key) : undefined}
              >
                <title>{`${a.label}: ${a.value} (${pct(a.value)}%)`}</title>
              </circle>
            ))}
          </g>
        </svg>
        {!bare && (
          <div className="donut-center" aria-hidden>
            <div className="donut-value">{focus ? focus.value : total}</div>
            <div className={`donut-label ${focus ? "focus" : ""}`}>{focus ? focus.label.toLowerCase() : centerLabel}</div>
          </div>
        )}
    </div>
  );
  if (bare) return ring;

  return (
    <div className="chart-card">
      {ring}
      <ul className={`legend ${big ? "big" : ""} ${row ? "row" : ""}`}>
        {slices
          .filter((s) => s.value > 0 || !hideZero.includes(s.key))
          .map((s) => (
            <li key={s.key}>
              <button
                type="button"
                className={`${s.value === 0 ? "zero" : ""} ${hot === s.key ? "hot" : ""}`}
                aria-pressed={onSelect ? selected === s.key : undefined}
                disabled={!onSelect || (s.value === 0 && selected !== s.key)}
                onMouseEnter={() => s.value && setHot(s.key)}
                onMouseLeave={() => setHot(null)}
                onClick={() => toggle(s.key)}
                title={onSelect ? (selected === s.key ? "Show all" : `Show only ${s.label.toLowerCase()}`) : undefined}
              >
                <StatusIcon status={s.status} size={big ? 20 : 17} />
                <span className="legend-label">{s.label}</span>
                <span className="legend-value">{s.value}</span>
                <span className="legend-pct">{s.value ? `${pct(s.value)}%` : ""}</span>
                <span className="sr-only">{s.value === 1 ? unit[0] : unit[1]}</span>
              </button>
            </li>
          ))}
      </ul>
    </div>
  );
}
