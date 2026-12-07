// Mirrors backend/app/models.py

export type Status = "healthy" | "warning" | "unhealthy" | "evicted" | "unreachable" | "pending";
/** Did the VM pull the image the pod asks for? mismatch = it runs another tag than the spec asks for. */
export type ImageStatus = "pulled" | "failed" | "mismatch" | "pulling" | "unknown";

export interface ContainerInfo {
  name: string;
  init: boolean;
  ready: boolean;
  restarts: number;
  state: string;
  reason: string | null;
  message: string | null;
  last_termination_reason: string | null;
  image: string | null;
  running_image: string | null;
  image_digest: string | null;
  pull_policy: string | null;
  image_status: ImageStatus;
}

export interface Condition {
  type: string;
  status: string; // True | False | Unknown
  reason: string | null;
  message: string | null;
}

export interface PodInfo {
  name: string;
  namespace: string;
  node: string | null;
  phase: string | null;
  status: Status;
  status_text?: string | null; // as `kubectl get pods` shows it (CrashLoopBackOff, Init:0/1...); missing in older checks
  reason: string | null;
  message: string | null;
  restarts: number; // of its main containers, as kubectl and OpenLens count them
  qos_class?: string | null; // Guaranteed | Burstable | BestEffort
  conditions?: Condition[];
  ready_containers: number;
  total_containers: number;
  created_at: string | null;
  containers: ContainerInfo[];
  cpu_millicores: number | null;
  memory_bytes: number | null;
  version: string | null;
  images: string[];
  image_digest: string | null;
  image_status: ImageStatus;
  odd_build?: boolean; // runs another build than the service's other pods with the same image and tag
}

export interface ServiceInfo {
  id: string;
  namespace: string;
  kind: string;
  name: string;
  desired: number | null;
  ready: number | null;
  status: Status;
  reason: string | null;
  evicted_count: number;
  version: string | null;
  images: string[];
  pod_versions: string[];
  image_digest: string | null;
  image_digests: string[];
  mixed_builds: boolean;
  builds_note: string | null; // when mixed_builds: which pods run another image, in plain words
  pods_pulled: number;
  pods_pull_failed: number;
  not_running: boolean; // the workload asks for no pods (scaled to 0): nothing of it runs
  conditions?: Condition[]; // a Deployment's (Available, Progressing, ReplicaFailure)
  condition_note?: string | null; // what they say is wrong: a stuck rollout, pods that cannot be created
  schedule?: string | null; // CronJob
  suspended?: boolean;
  last_schedule?: string | null;
  active_jobs?: number;
  pods: PodInfo[];
}

export interface NodeCondition {
  type: string;
  status: string;
  reason: string | null;
  message: string | null;
  ok: boolean;
}

export interface NodeInfo {
  name: string;
  status: Status;
  reason: string | null;
  roles: string[];
  internal_ip: string | null;
  kubelet_version: string | null;
  os_image: string | null;
  created_at: string | null;
  unschedulable: boolean;
  conditions: NodeCondition[];
  cpu_capacity_millicores: number | null;
  memory_capacity_bytes: number | null;
  disk_capacity_bytes?: number | null; // ephemeral-storage capacity (the kubelet's disk); missing in older checks
  cpu_usage_millicores: number | null;
  memory_usage_bytes: number | null;
  cpu_percent: number | null;
  memory_percent: number | null;
  pod_count: number;
}

export interface KubeEvent {
  type: "Normal" | "Warning";
  critical: boolean; // a Warning whose reason means something broke
  namespace: string | null;
  object_kind: string | null;
  object_name: string | null;
  reason: string | null;
  message: string | null;
  count: number;
  first_seen: string | null;
  last_seen: string | null;
}

export interface Counts {
  nodes: number;
  nodes_unhealthy: number;
  nodes_warning: number;
  services: number;
  services_unhealthy: number;
  services_warning: number;
  pods: number;
  pods_unhealthy: number;
  pods_warning: number;
  pods_evicted: number;
  warning_events: number;
  // the unhealthy services in the critical namespaces (config: critical_namespaces): only those make a VM Unhealthy
  services_unhealthy_critical: number;
}

export interface ClusterSnapshot {
  id: string;
  name: string;
  context: string;
  checked_at: string;
  duration_ms: number | null;
  status: Status;
  reason: string | null;
  reachable: boolean;
  latency_ms: number | null;
  server_version: string | null;
  error: string | null;
  metrics_available: boolean;
  partial_errors: string[];
  counts: Counts;
  nodes: NodeInfo[];
  services: ServiceInfo[];
  events: KubeEvent[];
}

export interface KeyVersion {
  label: string;
  service: string; // service name
  found: boolean; // the service runs on this VM
  version: string | null;
  usual: string | null; // the version most VMs run, when this VM differs
}

/** The VMs that run one version of a service (for a build difference: one image build of the usual version). */
export interface VersionGroup {
  version: string | null;
  digest: string | null; // set for a build difference
  vms: string[]; // VM names
}

export interface VersionDrift {
  service: string;
  version: string | null;
  usual: string;
  kind: "version" | "build"; // build: same version as most VMs, but another image digest
  digest: string | null;
  usual_digest: string | null;
}

/** One VM (Kubernetes node). For an unreachable cluster, node is null. */
export interface VMSummary {
  key: string; // "<cluster_id>/<node or _>"
  cluster_id: string;
  cluster_name: string;
  node: string | null;
  name: string;
  subtitle: string | null;
  status: Status;
  reason: string | null;
  error: string | null;
  checked_at: string | null;
  reachable: boolean;
  latency_ms: number | null;
  server_version: string | null;
  metrics_available: boolean;
  internal_ip: string | null;
  cpu_percent: number | null;
  memory_percent: number | null;
  bad_conditions: string[];
  counts: Counts;
  main_version: string | null;
  version_drift: VersionDrift[];
  key_versions: KeyVersion[]; // e.g. Software Version, Language Pack Version (config: key_versions)
  advice: string | null; // title of the most important recommendation
  advice_severity: Severity | null;
  advice_count: number;
  kubeconfig_file: string | null; // its file in the app's kubeconfigs/ folder; null when the app cannot remove it
  kubeconfig_expires_at: string | null; // when that kubeconfig stops working; the app renews it from Navify before
  kubeconfig_renewing: boolean;
  kubeconfig_renew_error: string | null; // the last renewal failed; it is tried again
  // the VM is unreachable, yet Navify confirmed its kubeconfig at this time: the VM itself is unreachable
  kubeconfig_confirmed_at: string | null;
  kubeconfig_renewable: boolean; // it names its Navify edge, so it can be renewed by hand
  kubeconfig_renew_result: string | null; // what the last renewal asked for by hand did (a failure: kubeconfig_renew_error)
  kubeconfig_renew_result_at: string | null;
}

export type Severity = "critical" | "warning" | "info";

export interface RecommendationStep {
  text: string;
  command: string | null;
  destructive: boolean;
  /** Reserved for automation buttons (kubectl, Azure DevOps...). Not run yet. */
  action: Record<string, unknown> | null;
}

/** What to do about a problem. From recommendations.yaml, filled in for this VM. */
export interface Recommendation {
  key: string;
  rule: string;
  severity: Severity;
  level: "vm" | "node" | "service" | "pod";
  title: string;
  why: string[];
  steps: RecommendationStep[];
  services: string[]; // service ids
  pods: string[]; // namespace/name
  docs: string | null;
  explained: Recommendation[]; // consequences of this root cause
}

export interface VMDetail extends VMSummary {
  node_info: NodeInfo | null;
  services: ServiceInfo[];
  events: KubeEvent[];
  namespaces: string[]; // every namespace of its cluster, also those without events
  partial_errors: string[];
  duration_ms: number | null;
  fleet_versions: Record<string, string>; // service id -> version most VMs run
  fleet_digests: Record<string, string>; // service id -> image digest most VMs on that version run
  // for each service in version_drift (by its "namespace/name"): every version in the fleet and its VMs, most VMs first
  version_spread: Record<string, VersionGroup[]>;
  shared_cluster: boolean;
  recommendations: Recommendation[];
  recommendations_error: string | null;
  can_delete_evicted: boolean; // the page may offer deleting its evicted pods
}

export interface PodDeleteResult {
  namespace: string;
  name: string;
  outcome: "deleted" | "gone" | "skipped" | "forbidden" | "failed"; // gone: it was already deleted
  detail: string | null;
}

/** How a pod finished: the kinds of pods the VM page can delete. */
export type FinishedKind = "evicted" | "succeeded" | "failed";
export const FINISHED_KINDS: FinishedKind[] = ["evicted", "succeeded", "failed"];

export interface DeletePodsResult {
  results: PodDeleteResult[];
  deleted: number; // deleted or already gone
  demo: boolean; // nothing was really deleted: the demo only hides the pods
}

export interface Overview {
  demo: boolean;
  interval_minutes: number;
  default_namespace: string; // the VM page's service list starts on this namespace when the VM has it
  evicted_unhealthy_count: number; // a VM with this many evicted pods or more is Unhealthy
  critical_namespaces: string[]; // unhealthy services there make a VM Unhealthy; elsewhere only Warning (empty: everywhere)
  last_run_at: string | null;
  next_run_at: string | null;
  running: boolean; // a check of all VMs is running
  checking: string[]; // clusters being checked now, by any check (ids): one just added, one just renewed...
  kubeconfig_sources: string[];
  recommendations_error: string | null;
  navify_token: NavifyTokenStatus | null; // null with demo data
  vms: VMSummary[];
}

export interface Change {
  cluster_id: string;
  cluster_name?: string;
  checked_at: string;
  kind: "cluster" | "node" | "service" | "pod";
  name: string;
  old_status: string | null;
  new_status: Status;
  reason: string | null;
}

export interface HistoryPoint {
  checked_at: string;
  status: Status;
}

export interface KubeconfigContext {
  context: string;
  cluster: string | null;
  server: string | null;
  user: string | null;
  auth: string;
  namespace: string | null;
}

export interface KubeconfigCheck {
  ok: boolean;
  errors: string[];
  warnings: string[];
  contexts: KubeconfigContext[];
  exec_commands: string[];
}

export interface AddKubeconfigResult {
  file: string;
  vms: { key: string; cluster_id: string; node: string | null; name: string; status: Status; reason: string | null; error: string | null }[];
}

export interface NavifyEdge {
  id: string;
  name: string;
  added: boolean; // a VM with this name is already on the dashboard
}

export interface NavifyEdges {
  edges: NavifyEdge[]; // only the ones whose name matches the filters
  filters: string[]; // e.g. ["ch-vm-", "tr-ist-"]
  api_url: string;
  pasted_token: boolean; // signed in with a pasted token rather than kubelogin
}

/** What the backend knows about the pasted Navify token (never the token itself). */
export interface NavifyTokenStatus {
  state: "none" | "unchecked" | "ok" | "expired"; // none: no token; expired: Navify refused it, or it says it expired
  checked_at: string | null; // when Navify last answered a call made with it
  expires_at: string | null; // when it stops working, if the token says so
  message: string | null; // why it counts as expired
}

/** Whether a Navify token is in use (pasted on the Add VMs page, saved in the app's data/ folder). */
export interface NavifyStatus {
  pasted_token: boolean;
  token: NavifyTokenStatus;
  api_url: string;
  filters: string[]; // only edges whose name contains one of these are listed
  available: boolean; // false with demo data, or when the app does not listen on 127.0.0.1
}

/** An edge being added from Navify in the background (the backend keeps going when the dialog or page closes). */
export interface NavifyJob {
  id: string; // the edge id
  name: string;
  // downloading: Navify builds the kubeconfig (minutes); checking: saved and on the dashboard, its first check runs
  state: "waiting" | "downloading" | "checking" | "done" | "failed";
  error: string | null;
  result: AddKubeconfigResult | null;
}

export const jobPending = (j: NavifyJob) => j.state !== "done" && j.state !== "failed";

export interface EditableSettings {
  interval_minutes: number;
  history_days: number;
  request_timeout_seconds: number;
  auth_plugin_timeout_seconds: number;
  pending_grace_minutes: number;
  usage_warning_percent: number;
  evicted_unhealthy_count: number;
  allow_deleting_evicted_pods: boolean;
  max_parallel_clusters: number;
  exclude_namespaces: string[];
  critical_namespaces: string[];
  display_names: Record<string, string>;
}

export interface SettingsView {
  demo: boolean;
  can_save: boolean;
  config_path: string;
  values: EditableSettings;
  namespaces: string[];
  clusters: { id: string; context: string; name: string; display_name: string }[];
  read_only: { kubeconfigs: string[]; extra_path: string[]; kubeconfig_dir: string };
  saved?: boolean;
}

/** A pod's log lines, as /api/vms/.../pods/<ns>/<pod>/logs gives them: each starts with its RFC 3339 timestamp. */
export interface LogLines {
  lines: string[];
  more: boolean; // as many lines as asked for came back: older ones may exist
  truncated: boolean; // the whole log was cut (it is very big)
}
