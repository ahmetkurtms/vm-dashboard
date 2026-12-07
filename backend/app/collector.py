"""Reads one cluster's state (read-only) and turns it into a ClusterSnapshot. (Deleting evicted pods is in podactions.)

Two steps, so the demo can feed simulated raw state through exactly the same rules:
  fetch_raw()       Kubernetes API  -> RawState (raw JSON, as `kubectl get -o json` returns it)
  build_snapshot()  RawState        -> ClusterSnapshot (classified, grouped, counted)
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Collection, Optional

from kubernetes import client
from kubernetes.client.exceptions import ApiException

from .clusters import AuthPluginError, ClusterRef
from .config import Settings
from .grouping import build_owner_index, group_services
from .health import (classify_node, classify_pod, cpu_millicores, is_critical, parse_quantity, parse_time,
                     split_by_namespace, unhealthy_parts, utcnow, vm_status, worst)
from .models import ClusterSnapshot, Counts, NodeInfo, ServiceInfo, KubeEvent

log = logging.getLogger(__name__)


def _err(e: Exception) -> str:
    if isinstance(e, ApiException):
        return f"HTTP {e.status} {e.reason}".strip()
    text = str(e) or type(e).__name__
    return text if len(text) <= 300 else text[:297] + "..."


@dataclass
class RawState:
    server_version: Optional[str] = None
    latency_ms: Optional[int] = None
    nodes: list[dict] = field(default_factory=list)
    pods: list[dict] = field(default_factory=list)
    replicasets: list[dict] = field(default_factory=list)
    jobs: list[dict] = field(default_factory=list)
    workloads: dict[str, list[dict]] = field(default_factory=dict)  # Deployment/StatefulSet/DaemonSet/CronJob
    events: list[dict] = field(default_factory=list)
    namespaces: list[str] = field(default_factory=list)  # every namespace, also those with nothing in them
    node_usage: dict[str, dict] = field(default_factory=dict)  # node name -> metrics.k8s.io NodeMetrics
    pod_usage: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)  # (ns, pod) -> (mCPU, bytes)
    metrics_available: bool = False
    partial_errors: list[str] = field(default_factory=list)


class Unreachable(Exception):
    def __init__(self, reason: str, error: str):
        super().__init__(error)
        self.reason, self.error = reason, error


class _Reader:
    def __init__(self, api: client.ApiClient, timeout: float):
        self.api = api
        self.timeout = timeout
        self.core = client.CoreV1Api(api)
        self.apps = client.AppsV1Api(api)
        self.batch = client.BatchV1Api(api)
        self.custom = client.CustomObjectsApi(api)

    def raw(self, fn: Callable, *args, **kw) -> dict:
        resp = fn(*args, _preload_content=False, _request_timeout=self.timeout, **kw)
        return json.loads(resp.data)

    def items(self, fn: Callable, **kw) -> list[dict]:
        return self.raw(fn, **kw).get("items") or []


def collect_cluster(ref: ClusterRef, settings: Settings, prev: Optional[ClusterSnapshot] = None) -> ClusterSnapshot:
    started = time.monotonic()
    snap = new_snapshot(ref, utcnow())
    try:
        build_snapshot(snap, fetch_raw(ref, settings), settings, prev)
    except Unreachable as e:
        snap.reason, snap.error = e.reason, e.error
    except Exception as e:  # anything unexpected: show it, never crash the scheduler
        log.exception("collect failed for %s", ref.id)
        snap.status, snap.reason, snap.error = "unreachable", "Check failed", _err(e)
    snap.duration_ms = int((time.monotonic() - started) * 1000)
    return snap


def new_snapshot(ref: ClusterRef, at: datetime) -> ClusterSnapshot:
    return ClusterSnapshot(
        id=ref.id, name=ref.name, context=ref.context, checked_at=at.isoformat(timespec="seconds"), status="unreachable"
    )


def fetch_raw(ref: ClusterRef, settings: Settings) -> RawState:
    raw = RawState()
    try:
        api = ref.api_client()
    except Exception as e:
        raise Unreachable("Auth plugin problem" if isinstance(e, AuthPluginError) else "Cannot load kubeconfig", _err(e))

    with api:
        r = _Reader(api, settings.request_timeout_seconds)
        # 1. Reachability
        t0 = time.monotonic()
        try:
            version = r.raw(client.VersionApi(api).get_code)
        except Exception as e:
            raise Unreachable("API server unreachable", _err(e))
        raw.latency_ms = int((time.monotonic() - t0) * 1000)
        raw.server_version = version.get("gitVersion")

        # 2. Nodes and pods are required; the rest are best-effort.
        try:
            raw.nodes = r.items(r.core.list_node)
            raw.pods = r.items(r.core.list_pod_for_all_namespaces)
        except Exception as e:
            raise Unreachable("Cannot list nodes/pods", _err(e))

        def optional(label: str, fn: Callable, **kw) -> list[dict]:
            try:
                return r.items(fn, **kw)
            except Exception as e:
                raw.partial_errors.append(f"{label}: {_err(e)}")
                return []

        raw.replicasets = optional("replicasets", r.apps.list_replica_set_for_all_namespaces)
        raw.jobs = optional("jobs", r.batch.list_job_for_all_namespaces)
        raw.workloads = {
            "Deployment": optional("deployments", r.apps.list_deployment_for_all_namespaces),
            "StatefulSet": optional("statefulsets", r.apps.list_stateful_set_for_all_namespaces),
            "DaemonSet": optional("daemonsets", r.apps.list_daemon_set_for_all_namespaces),
            "CronJob": optional("cronjobs", r.batch.list_cron_job_for_all_namespaces),
        }
        raw.events = optional("events", r.core.list_event_for_all_namespaces)  # every type: Normal and Warning
        try:  # not an error when not allowed: the namespaces of the pods and events are used instead
            raw.namespaces = [(n.get("metadata") or {}).get("name", "") for n in r.items(r.core.list_namespace)]
        except Exception as e:
            log.debug("%s: cannot list namespaces: %s", ref.id, _err(e))

        # 3. Metrics (metrics-server); missing is normal on some clusters.
        try:
            for m in r.raw(r.custom.list_cluster_custom_object, "metrics.k8s.io", "v1beta1", "nodes").get("items") or []:
                raw.node_usage[m["metadata"]["name"]] = m
            for m in r.raw(r.custom.list_cluster_custom_object, "metrics.k8s.io", "v1beta1", "pods").get("items") or []:
                cpu = mem = 0.0
                for c in m.get("containers") or []:
                    cpu += cpu_millicores((c.get("usage") or {}).get("cpu")) or 0
                    mem += parse_quantity((c.get("usage") or {}).get("memory")) or 0
                raw.pod_usage[(m["metadata"].get("namespace", ""), m["metadata"]["name"])] = (cpu, mem)
            raw.metrics_available = bool(raw.node_usage)
        except Exception as e:
            if not (isinstance(e, ApiException) and e.status == 404):
                raw.partial_errors.append(f"metrics: {_err(e)}")
    return raw


def build_snapshot(snap: ClusterSnapshot, raw: RawState, settings: Settings, prev: Optional[ClusterSnapshot]) -> None:
    """Classifies raw state into `snap` (in place). `snap.checked_at` is the moment the rules are judged at."""
    excluded = set(settings.exclude_namespaces)
    critical = set(settings.critical_namespaces)  # their problems make it Unhealthy; others only Warning
    keep = lambda o: (o.get("metadata") or {}).get("namespace") not in excluded  # noqa: E731
    now = parse_time(snap.checked_at) or utcnow()

    snap.reachable = True
    snap.latency_ms, snap.server_version = raw.latency_ms, raw.server_version
    snap.metrics_available = raw.metrics_available
    snap.partial_errors = list(raw.partial_errors)

    nodes: list[NodeInfo] = [
        classify_node(n, raw.node_usage.get((n.get("metadata") or {}).get("name")), settings.usage_warning_percent)
        for n in raw.nodes
    ]
    nodes.sort(key=lambda n: n.name)

    prev_restarts: dict[tuple[str, str], int] = {}
    prev_container_restarts: dict[tuple[str, str], dict[str, int]] = {}
    if prev:
        for s in prev.services:
            for p in s.pods:
                prev_restarts[(p.namespace, p.name)] = p.restarts
                prev_container_restarts[(p.namespace, p.name)] = {c.name: c.restarts for c in p.containers if not c.init}

    classified = []
    for pod in filter(keep, raw.pods):
        meta = pod.get("metadata") or {}
        key = (meta.get("namespace", ""), meta.get("name", ""))
        info = classify_pod(pod, now, prev_restarts.get(key), settings.pending_grace_minutes,
                            prev_container_restarts.get(key))
        if key in raw.pod_usage:
            info.cpu_millicores, info.memory_bytes = raw.pod_usage[key]
        classified.append((pod, info))

    pods_per_node: dict[str, int] = {}
    for _, p in classified:
        if p.node and p.phase in ("Running", "Pending"):
            pods_per_node[p.node] = pods_per_node.get(p.node, 0) + 1
    for n in nodes:
        n.pod_count = pods_per_node.get(n.name, 0)

    workloads = {kind: list(filter(keep, items)) for kind, items in raw.workloads.items()}
    owner_index = build_owner_index(list(filter(keep, raw.replicasets)), list(filter(keep, raw.jobs)))
    # A workload with no pods at all (scaled to 0, or one that cannot create its pods) runs nothing on the VM:
    # like OpenLens' pod list, it is not shown, not counted and does not decide the VM's status.
    services: list[ServiceInfo] = [s for s in group_services(classified, owner_index, workloads) if s.pods]
    events = _events(list(filter(keep, raw.events)), now)

    snap.nodes, snap.services, snap.events = nodes, services, events
    seen = set(raw.namespaces) | {s.namespace for s in services} | {e.namespace for e in events if e.namespace}
    snap.namespaces = sorted(n for n in seen if n and n not in excluded)
    all_pods = [p for _, p in classified]
    snap.counts = Counts(
        nodes=len(nodes),
        nodes_unhealthy=sum(n.status == "unhealthy" for n in nodes),
        nodes_warning=sum(n.status == "warning" for n in nodes),
        services=sum(not s.not_running for s in services),  # scaled-to-0 workloads run nothing
        services_unhealthy=sum(s.status == "unhealthy" for s in services),
        services_warning=sum(s.status == "warning" for s in services),
        pods=len(all_pods),
        pods_unhealthy=sum(p.status == "unhealthy" for p in all_pods),
        pods_warning=sum(p.status == "warning" for p in all_pods),
        pods_evicted=sum(p.status == "evicted" for p in all_pods),
        warning_events=sum(e.type == "Warning" for e in events),
        services_unhealthy_critical=sum(s.status == "unhealthy" and is_critical(s.namespace, critical) for s in services),
    )
    # the cluster is as bad as its worst VM, so count evicted pods per VM (node)
    most_evicted = max(Counter(p.node for p in all_pods if p.status == "evicted").values(), default=0)
    mine, other_unhealthy = split_by_namespace(services, critical)
    snap.status = vm_status(worst([n.status for n in nodes] + mine), most_evicted, settings.evicted_unhealthy_count,
                            other_unhealthy)
    snap.reason = cluster_reason(snap.counts, most_evicted >= settings.evicted_unhealthy_count,
                                 settings.evicted_unhealthy_count, critical)


def cluster_reason(c: Counts, too_many_evicted: bool = False, evicted_limit: int = 0,
                   critical: Collection[str] = ()) -> str:
    parts = []
    if too_many_evicted:  # this alone makes it unhealthy, so say it first
        parts.append(f"{c.pods_evicted} evicted pods ({evicted_limit} or more on a VM make it unhealthy)")
    if c.nodes_unhealthy:
        parts.append(f"{c.nodes_unhealthy} VM(s) down")
    parts += unhealthy_parts(c, critical)
    if c.nodes_warning:
        parts.append(f"{c.nodes_warning} VM(s) with warnings")
    if c.services_warning:
        parts.append(f"{c.services_warning} service(s) degraded")
    if c.pods_evicted and not too_many_evicted:
        parts.append(f"{c.pods_evicted} evicted pod(s)")
    return ", ".join(parts) or "All healthy"

# Warning reasons that mean something broke rather than a hiccup (a single failed probe, a slow pull...).
CRITICAL_EVENT_REASONS = {
    "BackOff", "Failed", "FailedScheduling", "FailedMount", "FailedAttachVolume", "FailedCreatePodSandBox",
    "FailedCreatePodContainer", "FailedKillPod", "FailedCreate", "FailedPostStartHook", "FailedPreStopHook",
    "OOMKilling", "SystemOOM", "Evicted", "EvictionThresholdMet", "NodeNotReady", "NodeHasDiskPressure",
    "NodeHasInsufficientMemory", "NodeHasInsufficientPID", "FreeDiskSpaceFailed", "ImageGCFailed",
    "ContainerGCFailed", "BackoffLimitExceeded", "DeadlineExceeded", "ErrImageNeverPull", "InspectFailed",
    "NetworkNotReady", "Rebooted", "FailedNodeAllocatableEnforcement",
}
CLUSTER_SCOPED = {"Node", "Namespace", "PersistentVolume", "ClusterRole", "ClusterRoleBinding", "StorageClass"}
MAX_EVENTS = 500  # newest first; Kubernetes itself keeps events for about an hour


def _events(raw_events: list[dict], now: datetime) -> list[KubeEvent]:
    """Every event Kubernetes still holds (Normal and Warning), newest first."""
    out: list[tuple] = []
    for e in raw_events:
        meta = e.get("metadata") or {}
        series = e.get("series") or {}
        t = parse_time(e.get("lastTimestamp") or series.get("lastObservedTime") or e.get("eventTime")
                       or meta.get("creationTimestamp"))
        if t is None or t > now + timedelta(minutes=1):
            continue
        first = parse_time(e.get("firstTimestamp") or e.get("eventTime") or meta.get("creationTimestamp"))
        obj = e.get("involvedObject") or e.get("regarding") or {}
        kind = "Warning" if e.get("type") == "Warning" else "Normal"
        reason = e.get("reason")
        out.append(
            (
                t,
                KubeEvent(
                    type=kind,
                    critical=kind == "Warning" and reason in CRITICAL_EVENT_REASONS,
                    namespace=None if obj.get("kind") in CLUSTER_SCOPED else obj.get("namespace") or meta.get("namespace"),
                    object_kind=obj.get("kind"),
                    object_name=obj.get("name"),
                    reason=reason,
                    message=e.get("message") or e.get("note"),
                    count=int(e.get("count") or series.get("count") or 1),
                    first_seen=first.isoformat(timespec="seconds") if first and first <= t else None,
                    last_seen=t.isoformat(timespec="seconds"),
                ),
            )
        )
    out.sort(key=lambda x: x[0], reverse=True)
    return [ev for _, ev in out[:MAX_EVENTS]]
