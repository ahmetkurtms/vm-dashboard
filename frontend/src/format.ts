import type { ContainerInfo, FinishedKind, ImageStatus, PodInfo, ServiceInfo, Status, VersionDrift } from "./types";

export const STATUS_LABEL: Record<Status, string> = {
  healthy: "Healthy",
  warning: "Warning",
  unhealthy: "Unhealthy",
  evicted: "Evicted",
  unreachable: "Unreachable",
  pending: "Not checked yet",
};

export const SEVERITY: Record<Status, number> = {
  pending: 0,
  healthy: 0,
  evicted: 1,
  warning: 1,
  unhealthy: 2,
  unreachable: 3,
};

export const isProblem = (s: Status) => SEVERITY[s] > 0;

/** evicted | succeeded | failed for a pod that has stopped for good (as the backend decides); null while it runs. */
export function finishedKind(p: PodInfo): FinishedKind | null {
  if (p.status === "evicted") return "evicted";
  if (p.phase === "Failed") return "failed";
  if (p.phase === "Succeeded") return "succeeded";
  return null;
}

export function timeAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "never";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "–";
  const s = Math.round((now - t) / 1000);
  if (s < 0) return timeUntil(iso, now);
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h} h ago`;
  return `${Math.round(h / 24)} days ago`;
}

export function timeUntil(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "–";
  const s = Math.max(0, Math.round((Date.parse(iso) - now) / 1000));
  const m = Math.floor(s / 60);
  return m > 0 ? `${m}m ${String(s % 60).padStart(2, "0")}s` : `${s}s`;
}

/**
 * How old something was at `at` (the VM's last check), e.g. "6d 4h" or "1h 23m". Measured at the check, not
 * against the clock, so it changes only when the VM is checked again.
 */
export function age(iso: string | null | undefined, at?: string | null): string {
  if (!iso) return "–";
  const ref = at ? Date.parse(at) : Date.now();
  const m = Math.max(0, Math.floor((ref - Date.parse(iso)) / 60_000));
  // two units rather than a rounded "6d" / "1h"
  const two = (a: number, au: string, b: number, bu: string) => (b ? `${a}${au} ${b}${bu}` : `${a}${au}`);
  if (m < 1) return "<1m";
  if (m < 60) return `${m}m`;
  if (m < 1440) return two(Math.floor(m / 60), "h", m % 60, "m");
  return two(Math.floor(m / 1440), "d", Math.floor((m % 1440) / 60), "h");
}

export function clockTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = new Date(iso);
  const sameDay = d.toDateString() === new Date().toDateString();
  return d.toLocaleString(undefined, sameDay ? { hour: "2-digit", minute: "2-digit" } : {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

export function bytes(n: number | null | undefined): string {
  if (n == null) return "–";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n < 10 && i > 0 ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}

export function cores(milli: number | null | undefined): string {
  if (milli == null) return "–";
  return milli < 1000 ? `${Math.round(milli)}m` : `${(milli / 1000).toFixed(milli < 10000 ? 1 : 0)} cores`;
}

/** "2.4.1" -> "v2.4.1"; leaves "v1.8.1", "latest", digests alone. */
export function ver(v: string | null | undefined): string {
  if (!v) return "–";
  return /^\d/.test(v) ? `v${v}` : v;
}

/** sha256:d490cc9e711e2cfb... -> sha256:d490cc9e711e (the full digest goes in a tooltip). */
export function shortDigest(d: string | null | undefined): string {
  if (!d) return "–";
  return d.startsWith("sha256:") ? d.slice(0, 19) : d.slice(0, 12);
}

/** Tooltip for a service whose pods run different images: each image digest and the pods running it. */
export function buildsByPod(s: { pods: { name: string; image_digest: string | null; status: string }[] }): string {
  const by = new Map<string, string[]>();
  for (const p of s.pods) if (p.image_digest && p.status !== "evicted") by.set(p.image_digest, [...(by.get(p.image_digest) ?? []), p.name]);
  return [...by].map(([d, pods]) => `${shortDigest(d)}: ${pods.join(", ")}`).join("\n");
}

export const IMAGE_LABEL: Record<ImageStatus, string> = {
  pulled: "Pulled",
  failed: "Pull failed",
  mismatch: "Runs another tag",
  pulling: "Pulling / starting",
  unknown: "Not started",
};

export const IMAGE_TONE: Record<ImageStatus, Status> = {
  pulled: "healthy",
  failed: "unhealthy",
  mismatch: "warning",
  pulling: "pending",
  unknown: "pending",
};

export function driftText(d: VersionDrift): string {
  return d.kind === "build"
    ? `${d.service}: same version ${ver(d.version)}, different image build ${shortDigest(d.digest)} (most VMs: ${shortDigest(d.usual_digest)})`
    : `${d.service}: ${ver(d.version)} (most VMs: ${ver(d.usual)})`;
}

/** Natural sort so sim-vm-2 comes before sim-vm-10. */
export const byName = (a: { name: string }, b: { name: string }) =>
  a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" });

/** The most frequent non-empty value; ties go to the alphabetically first. */
export function mostCommon(values: (string | null | undefined)[]): string | null {
  const counts = new Map<string, number>();
  for (const v of values) if (v) counts.set(v, (counts.get(v) ?? 0) + 1);
  let best: string | null = null;
  for (const [v, n] of counts) {
    const bn = best ? counts.get(best)! : 0;
    if (n > bn || (n === bn && best !== null && v < best)) best = v;
  }
  return best;
}

/* ---------------------------------------------------------------- pod / container status, as OpenLens shows it */

// Container "waiting" / "terminated" reasons that mean it is broken, not just starting (same as the backend rules).
const BAD_CONTAINER_REASONS = new Set([
  "CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "InvalidImageName", "CreateContainerConfigError",
  "CreateContainerError", "RunContainerError", "ErrImageNeverPull", "OOMKilled", "Error", "ContainerCannotRun",
  "DeadlineExceeded",
]);

/** Groups of pod states, for services' status, the pod strip and its filter. A pod itself shows the word
 *  kubectl shows (podText). OpenLens shows the pod's phase instead (so a crashing pod reads "Running" there).
 *  "Unavailable" is for services only: down, though none of its pods fails. */
export type StatusWord = "Running" | "Not ready" | "Pending" | "Failed" | "Unavailable" | "Evicted" | "Completed";
export const WORD_TONE: Record<StatusWord, Status> = {
  Running: "healthy",
  Completed: "healthy", // a finished CronJob / Job run
  "Not ready": "warning", // running, but its readiness check does not pass (yet)
  Pending: "warning", // not started yet, or shutting down
  Failed: "unhealthy",
  Unavailable: "unhealthy", // a service with fewer ready pods than it needs, none of them failing
  Evicted: "evicted",
};

/** Running: up and ready (restarts are their own column). Not ready: running but not ready.
 *  Pending: not started yet or terminating. Failed: crashing, image cannot be pulled, exited with an error. */
export function podWord(p: PodInfo): StatusWord {
  if (p.status === "evicted") return "Evicted";
  if (p.status === "unhealthy") return "Failed";
  if (p.phase === "Succeeded") return "Completed";
  if (p.phase === "Running" && p.reason !== "Terminating") {
    const ready = p.total_containers > 0 && p.ready_containers >= p.total_containers;
    return ready ? "Running" : "Not ready";
  }
  return "Pending";
}

/** A pod's status as `kubectl get pods` shows it: Running, CrashLoopBackOff, ImagePullBackOff, Init:0/1,
 *  ContainerCreating, NotReady, Completed, Terminating, Evicted... (older checks: the group word). */
export const podText = (p: PodInfo): string => p.status_text || podWord(p);

/** Its colour, which always fits the word: Running / Completed green, Evicted violet, a broken pod red,
 *  anything on its way (starting, not ready, terminating) amber. A "Running" pod is never red or amber. */
export function podTone(p: PodInfo): Status {
  const text = podText(p);
  if (p.status === "evicted" || text === "Evicted") return "evicted";
  if (text === "Running" || text === "Completed") return "healthy";
  return p.status === "unhealthy" ? "unhealthy" : "warning";
}

/** A service is Failed when a pod of it fails, Unavailable when it is down without a failing pod (its pods are
 *  not ready, or cannot be created), Not ready when a running pod is not ready,
 *  Pending when a pod has not started yet (or fewer replicas are ready than wanted), else Running. A CronJob / Job is judged by its newest run. */
export function serviceWord(s: ServiceInfo): StatusWord {
  const active = s.pods.filter((p) => p.status !== "evicted");
  if (s.kind === "CronJob" || s.kind === "Job") {
    const newest = newestPod(active);
    return newest ? podWord(newest) : "Pending"; // no run yet
  }
  const words = active.map(podWord);
  if (s.status === "unhealthy") return words.includes("Failed") ? "Failed" : "Unavailable";
  if (!active.length) return s.pods.length ? "Evicted" : "Pending";
  if (words.includes("Failed")) return "Failed";
  if (words.includes("Not ready")) return "Not ready";
  if (words.includes("Pending") || (s.desired != null && s.ready != null && s.ready < s.desired)) return "Pending";
  return "Running";
}

export function newestPod(pods: PodInfo[]): PodInfo | undefined {
  return pods.reduce<PodInfo | undefined>((a, b) => (!a || (b.created_at ?? "") > (a.created_at ?? "") ? b : a), undefined);
}

/** Colour of one container square: running and ready, not ready yet, waiting, broken, or finished. */
export type ContainerTone = "running" | "notready" | "waiting" | "failed" | "done";
export function containerTone(c: ContainerInfo): ContainerTone {
  if (c.reason && BAD_CONTAINER_REASONS.has(c.reason) && c.state !== "running") return "failed";
  if (c.state === "running") return c.ready ? "running" : "notready";
  if (c.state === "terminated") return "done";
  return "waiting";
}
