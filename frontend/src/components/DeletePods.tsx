import { Trash2 } from "lucide-react";
import { finishedKind } from "../format";
import { FINISHED_KINDS, type FinishedKind, type PodInfo } from "../types";

const KIND_HINT: Record<FinishedKind, string> = {
  evicted: "Pods the node evicted (e.g. when its disk filled up). Their controller already started replacements.",
  succeeded: "Pods that ran to the end (e.g. a Job's or CronJob's). Shown as Completed.",
  failed: "Pods that ended with an error and will not run again.",
};

/** How many of these pods finished each way. */
export function countFinished(pods: PodInfo[]): Record<FinishedKind, number> {
  const out: Record<FinishedKind, number> = { evicted: 0, succeeded: 0, failed: 0 };
  for (const p of pods) {
    const k = finishedKind(p);
    if (k) out[k] += 1;
  }
  return out;
}

/** "3 evicted and 2 succeeded pods" */
export function finishedText(counts: Record<FinishedKind, number>, kinds: FinishedKind[]): string {
  const parts = FINISHED_KINDS.filter((k) => kinds.includes(k) && counts[k] > 0).map((k) => `${counts[k]} ${k}`);
  const total = kinds.reduce((t, k) => t + counts[k], 0);
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : (parts[0] ?? "0");
  return `${list} pod${total === 1 ? "" : "s"}`;
}

/** The kinds saved in the browser, without anything an older or newer version may have stored. */
export function validKinds(stored: unknown): FinishedKind[] {
  return Array.isArray(stored) ? FINISHED_KINDS.filter((k) => stored.includes(k)) : FINISHED_KINDS;
}

interface Props {
  pods: PodInfo[]; // the pods it applies to: the VM's, or one service's
  kinds: FinishedKind[]; // the kinds ticked (shared by the VM and every service on the page)
  onKinds: (kinds: FinishedKind[]) => void;
  onDelete: () => void;
  busy: boolean; // this delete is running
  disabled: boolean; // a delete is running (this one or another)
  scope: string; // "on this VM", "of <service>"
}

/** A checkbox per kind of finished pod (evicted, succeeded, failed) with how many there are, and one Delete button. */
export function DeletePods({ pods, kinds, onKinds, onDelete, busy, disabled, scope }: Props) {
  const counts = countFinished(pods);
  const n = kinds.reduce((t, k) => t + counts[k], 0);
  const toggle = (k: FinishedKind, on: boolean) => onKinds(FINISHED_KINDS.filter((x) => (x === k ? on : kinds.includes(x))));
  return (
    <span className="delete-pods" onClick={(e) => e.stopPropagation()}>
      {FINISHED_KINDS.map((k) => (
        <label key={k} className={`toggle ${counts[k] ? "" : "faint"}`} title={KIND_HINT[k]}>
          <input type="checkbox" checked={kinds.includes(k)} disabled={disabled} onChange={(e) => toggle(k, e.target.checked)} />
          {k[0].toUpperCase() + k.slice(1)} ({counts[k]})
        </label>
      ))}
      <button
        type="button"
        className="btn small-btn danger"
        onClick={onDelete}
        disabled={disabled || n === 0}
        title={n ? `Delete ${finishedText(counts, kinds)} ${scope}. Running pods are not touched.` : "Tick a kind of pod to delete"}
      >
        <Trash2 size={15} aria-hidden /> {busy ? "Deleting…" : `Delete ${n} pod${n === 1 ? "" : "s"}`}
      </button>
    </span>
  );
}
