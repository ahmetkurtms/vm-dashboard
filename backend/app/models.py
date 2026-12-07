"""Shapes of a cluster snapshot. Stored as JSON in SQLite and returned by the API."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

# One status vocabulary for everything, so the UI can colour it the same way.
#   healthy | warning | unhealthy | evicted (pods only) | unreachable (clusters only) | pending (not checked yet)
Status = Literal["healthy", "warning", "unhealthy", "evicted", "unreachable", "pending"]
# Did the VM pull the image the pod asks for? mismatch = it runs another tag than the spec asks for.
ImageStatus = Literal["pulled", "failed", "mismatch", "pulling", "unknown"]


class ContainerInfo(BaseModel):
    name: str
    init: bool = False
    ready: bool = False
    restarts: int = 0
    state: str = "unknown"  # running | waiting | terminated | unknown
    reason: Optional[str] = None
    message: Optional[str] = None
    last_termination_reason: Optional[str] = None
    last_exit_code: Optional[int] = None  # of its previous run: 0 = it ended cleanly
    image: Optional[str] = None  # what the pod spec asks for
    running_image: Optional[str] = None  # what the VM reports it runs
    image_digest: Optional[str] = None  # sha256 of the image the VM pulled
    pull_policy: Optional[str] = None
    image_status: ImageStatus = "unknown"
    memory_request: Optional[str] = None  # as written in the pod spec, e.g. 512Mi
    memory_limit: Optional[str] = None
    ephemeral_storage_limit: Optional[str] = None


class Condition(BaseModel):
    """A pod's or workload's condition, as Kubernetes reports it (e.g. Ready, Progressing)."""

    type: str
    status: str  # True | False | Unknown
    reason: Optional[str] = None
    message: Optional[str] = None


class PodInfo(BaseModel):
    name: str
    namespace: str
    node: Optional[str] = None
    phase: Optional[str] = None
    status: Status
    # The status as `kubectl get pods` shows it: Running, CrashLoopBackOff, ImagePullBackOff, Init:0/1,
    # Completed, Terminating... ("NotReady" for a running pod that is not ready, so the word fits its colour)
    status_text: Optional[str] = None
    reason: Optional[str] = None
    message: Optional[str] = None
    restarts: int = 0  # of its main containers, as kubectl and OpenLens count them
    qos_class: Optional[str] = None  # Guaranteed | Burstable | BestEffort
    conditions: list[Condition] = Field(default_factory=list)
    ready_containers: int = 0
    total_containers: int = 0
    created_at: Optional[str] = None
    containers: list[ContainerInfo] = Field(default_factory=list)
    cpu_millicores: Optional[float] = None
    memory_bytes: Optional[float] = None
    version: Optional[str] = None
    images: list[str] = Field(default_factory=list)
    image_digest: Optional[str] = None  # digest of the main container's image
    image_status: ImageStatus = "unknown"  # worst over the main containers
    # Runs a different build than the other pods of its service with the same image and tag (a re-pushed tag)
    odd_build: bool = False


class ServiceInfo(BaseModel):
    id: str  # namespace/Kind/name
    namespace: str
    kind: str
    name: str
    desired: Optional[int] = None
    ready: Optional[int] = None
    status: Status
    reason: Optional[str] = None
    evicted_count: int = 0
    version: Optional[str] = None  # version label, else main image tag
    images: list[str] = Field(default_factory=list)
    pod_versions: list[str] = Field(default_factory=list)  # distinct versions of its non-evicted pods
    image_digest: Optional[str] = None  # digest most of its pods run
    image_digests: list[str] = Field(default_factory=list)  # distinct digests of its non-evicted pods
    mixed_builds: bool = False  # pods on the same version run different digests (tag re-pushed?)
    builds_note: Optional[str] = None  # when mixed_builds: which pods differ, in plain words
    pods_pulled: int = 0
    pods_pull_failed: int = 0
    # The workload exists but asks for no pods (scaled to 0, or a DaemonSet that fits no node):
    # nothing of it runs, so it is not counted as a service of the VM and is not listed. (One with no pods at all
    # is dropped when the snapshot is built; this marks one that only has evicted pods left.)
    not_running: bool = False
    # A Deployment's conditions (Available, Progressing, ReplicaFailure), and what is wrong with them:
    # a rollout stuck past its deadline (ProgressDeadlineExceeded) or pods that cannot be created (ReplicaFailure).
    conditions: list[Condition] = Field(default_factory=list)
    condition_note: Optional[str] = None
    # CronJobs: when it runs, whether it is suspended, its last run and how many jobs run now
    schedule: Optional[str] = None
    suspended: bool = False
    last_schedule: Optional[str] = None
    active_jobs: int = 0
    pods: list[PodInfo] = Field(default_factory=list)


class NodeCondition(BaseModel):
    type: str
    status: str
    reason: Optional[str] = None
    message: Optional[str] = None
    ok: bool


class NodeInfo(BaseModel):
    name: str
    status: Status
    reason: Optional[str] = None
    roles: list[str] = Field(default_factory=list)
    internal_ip: Optional[str] = None
    kubelet_version: Optional[str] = None
    os_image: Optional[str] = None
    created_at: Optional[str] = None
    unschedulable: bool = False
    taints: list[str] = Field(default_factory=list)  # key:Effect
    disk_capacity_bytes: Optional[float] = None  # ephemeral-storage capacity (the kubelet's disk)
    conditions: list[NodeCondition] = Field(default_factory=list)
    cpu_capacity_millicores: Optional[float] = None
    memory_capacity_bytes: Optional[float] = None
    cpu_usage_millicores: Optional[float] = None
    memory_usage_bytes: Optional[float] = None
    cpu_percent: Optional[float] = None
    memory_percent: Optional[float] = None
    pod_count: int = 0


class KubeEvent(BaseModel):
    type: Literal["Normal", "Warning"] = "Warning"  # older stored checks only kept warnings
    critical: bool = False  # a Warning whose reason means something broke (see collector.CRITICAL_EVENT_REASONS)
    namespace: Optional[str] = None
    object_kind: Optional[str] = None
    object_name: Optional[str] = None
    reason: Optional[str] = None
    message: Optional[str] = None
    count: int = 1
    first_seen: Optional[str] = None
    last_seen: Optional[str] = None


class Counts(BaseModel):
    nodes: int = 0
    nodes_unhealthy: int = 0
    nodes_warning: int = 0
    services: int = 0
    services_unhealthy: int = 0
    services_warning: int = 0
    pods: int = 0
    pods_unhealthy: int = 0
    pods_warning: int = 0
    pods_evicted: int = 0
    warning_events: int = 0
    # the unhealthy services in the critical namespaces (settings: critical_namespaces): only those make a VM Unhealthy
    services_unhealthy_critical: int = 0


class ClusterSnapshot(BaseModel):
    id: str
    name: str
    context: str
    checked_at: str
    duration_ms: Optional[int] = None
    status: Status
    reason: Optional[str] = None
    reachable: bool = False
    latency_ms: Optional[int] = None
    server_version: Optional[str] = None
    error: Optional[str] = None
    metrics_available: bool = False
    partial_errors: list[str] = Field(default_factory=list)
    counts: Counts = Field(default_factory=Counts)
    nodes: list[NodeInfo] = Field(default_factory=list)
    services: list[ServiceInfo] = Field(default_factory=list)
    events: list[KubeEvent] = Field(default_factory=list)
    namespaces: list[str] = Field(default_factory=list)  # every namespace of the cluster (minus excluded ones)


class Change(BaseModel):
    cluster_id: str
    checked_at: str
    kind: str  # cluster | node | service | pod
    name: str
    old_status: Optional[str] = None
    new_status: str
    reason: Optional[str] = None
