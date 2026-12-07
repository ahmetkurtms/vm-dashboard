"""Per-VM views. A VM is a Kubernetes node.

- A cluster with one node (one VM = one cluster): the VM shows every service of the cluster.
- A cluster with several nodes: each VM shows the services that have pods on it (only those pods),
  plus services with no pod on any VM yet (e.g. stuck Pending), so problems are never hidden.
- An unreachable cluster has no known nodes: it shows as one VM card named after the cluster.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Collection, Literal, Optional

from pydantic import BaseModel, Field

from .config import Settings
from .health import classify_service, is_critical, split_by_namespace, unhealthy_parts, vm_status, worst
from .models import ClusterSnapshot, Counts, NodeInfo, ServiceInfo, Status, KubeEvent
from .recommendations import Recommendation
from .versions import majority, most_common

NO_NODE = "_"  # URL placeholder for a cluster whose nodes are unknown (unreachable / not checked yet)
DEFAULT_EVICTED_LIMIT = Settings.model_fields["evicted_unhealthy_count"].default
DEFAULT_CRITICAL: list[str] = Settings.model_fields["critical_namespaces"].default_factory()  # type: ignore[misc]


class VersionDrift(BaseModel):
    service: str  # namespace/name
    version: Optional[str]
    usual: str  # the version most VMs run
    kind: Literal["version", "build"] = "version"  # build: same version, but another image digest
    digest: Optional[str] = None
    usual_digest: Optional[str] = None


class VersionGroup(BaseModel):
    """The VMs that run one version of a service (for a build difference: one image build of the usual version)."""

    version: Optional[str]
    digest: Optional[str] = None  # set for a build difference
    vms: list[str]  # VM names, sorted


class KeyVersion(BaseModel):
    """A version shown at the top of the VM page, e.g. "Software Version" = automation-system-management's."""

    label: str
    service: str  # service name, as configured
    found: bool = False  # the service runs on this VM
    version: Optional[str] = None
    usual: Optional[str] = None  # the version most VMs run, when this VM differs


class VMSummary(BaseModel):
    key: str  # "<cluster_id>/<node or _>"
    cluster_id: str
    cluster_name: str
    node: Optional[str] = None
    name: str
    subtitle: Optional[str] = None
    status: Status
    reason: Optional[str] = None
    error: Optional[str] = None
    checked_at: Optional[str] = None
    reachable: bool = False
    latency_ms: Optional[int] = None
    server_version: Optional[str] = None
    metrics_available: bool = False
    internal_ip: Optional[str] = None
    cpu_percent: Optional[float] = None
    memory_percent: Optional[float] = None
    bad_conditions: list[str] = Field(default_factory=list)
    counts: Counts = Field(default_factory=Counts)
    main_version: Optional[str] = None
    version_drift: list[VersionDrift] = Field(default_factory=list)
    key_versions: list[KeyVersion] = Field(default_factory=list)
    advice: Optional[str] = None  # title of the most important recommendation
    advice_severity: Optional[str] = None
    advice_count: int = 0
    kubeconfig_file: Optional[str] = None  # its file in the app's kubeconfigs/ folder; set only when it can be removed
    # That file's renewal from Navify (only for files in the app's folder)
    kubeconfig_expires_at: Optional[str] = None  # when the kubeconfig stops working (it is renewed before)
    kubeconfig_renewing: bool = False
    kubeconfig_renew_error: Optional[str] = None  # the last renewal failed; it is tried again
    # the VM is unreachable, yet Navify confirmed its kubeconfig at this time (handed back the same, still valid one,
    # or a new one): the VM itself is unreachable, not the kubeconfig
    kubeconfig_confirmed_at: Optional[str] = None
    kubeconfig_renewable: bool = False  # it names its Navify edge, so it can be renewed by hand
    kubeconfig_renew_result: Optional[str] = None  # what the last renewal asked for by hand did (a failure: renew_error)
    kubeconfig_renew_result_at: Optional[str] = None


class VMDetail(VMSummary):
    node_info: Optional[NodeInfo] = None
    services: list[ServiceInfo] = Field(default_factory=list)
    events: list[KubeEvent] = Field(default_factory=list)
    namespaces: list[str] = Field(default_factory=list)  # every namespace of its cluster, for the events filter
    partial_errors: list[str] = Field(default_factory=list)
    duration_ms: Optional[int] = None
    fleet_versions: dict[str, str] = Field(default_factory=dict)  # service id -> version most VMs run
    fleet_digests: dict[str, str] = Field(default_factory=dict)  # service id -> digest most VMs on that version run
    # for each service in version_drift (by its "namespace/name"): every version in the fleet and the VMs on it,
    # most VMs first
    version_spread: dict[str, list[VersionGroup]] = Field(default_factory=dict)
    shared_cluster: bool = False  # True when other VMs are in the same cluster
    recommendations: list[Recommendation] = Field(default_factory=list)
    recommendations_error: Optional[str] = None
    can_delete_evicted: bool = False  # the VM page offers deleting its evicted pods (setting on, app on 127.0.0.1)


def _services_on(snap: ClusterSnapshot, node: str) -> list[ServiceInfo]:
    if len(snap.nodes) <= 1:
        return snap.services
    out = []
    for s in snap.services:
        scheduled = [p for p in s.pods if p.node]
        mine = [p for p in s.pods if p.node == node or p.node is None]
        if not scheduled:
            # It wants pods but none could be placed (e.g. stuck Pending): a problem of every VM of the cluster.
            # A workload that asks for no pods (scaled to 0) runs on no VM, so it is listed on none.
            if not s.not_running:
                out.append(s)
        elif any(p.node == node for p in mine):
            c = s.model_copy(deep=True)
            c.pods = mine
            c.desired = c.ready = None  # replica counts are cluster-wide, not per VM
            classify_service(c)
            c.not_running = s.not_running  # needs the cluster-wide replica count cleared above
            out.append(c)
    return out


def _events_on(snap: ClusterSnapshot, node: str, services: list[ServiceInfo]) -> list[KubeEvent]:
    if len(snap.nodes) <= 1:
        return snap.events
    pods = {(p.namespace, p.name) for s in services for p in s.pods}
    return [
        e for e in snap.events
        if (e.object_kind == "Node" and e.object_name == node)
        or (e.object_kind == "Pod" and (e.namespace, e.object_name) in pods)
    ]


def _counts(services: list[ServiceInfo], node: Optional[NodeInfo], events: list[KubeEvent],
            critical: Collection[str]) -> Counts:
    pods = [p for s in services for p in s.pods]
    return Counts(
        nodes=1 if node else 0,
        nodes_unhealthy=int(bool(node and node.status == "unhealthy")),
        nodes_warning=int(bool(node and node.status == "warning")),
        services=sum(not s.not_running for s in services),  # scaled-to-0 workloads run nothing here
        services_unhealthy=sum(s.status == "unhealthy" for s in services),
        services_warning=sum(s.status == "warning" for s in services),
        pods=len(pods),
        pods_unhealthy=sum(p.status == "unhealthy" for p in pods),
        pods_warning=sum(p.status == "warning" for p in pods),
        pods_evicted=sum(p.status == "evicted" for p in pods),
        warning_events=len(events),
        services_unhealthy_critical=sum(s.status == "unhealthy" and is_critical(s.namespace, critical) for s in services),
    )


def _reason(node: Optional[NodeInfo], c: Counts, evicted_limit: int, critical: Collection[str]) -> str:
    parts = []
    too_many_evicted = c.pods_evicted >= evicted_limit
    if too_many_evicted:  # this alone makes the VM unhealthy, so say it first
        parts.append(f"{c.pods_evicted} evicted pods ({evicted_limit} or more make a VM unhealthy)")
    if node and node.reason:  # includes notes on a healthy VM, e.g. "Cordoned"
        parts.append(node.reason)
    parts += unhealthy_parts(c, critical)
    if c.services_warning:
        parts.append(f"{c.services_warning} service(s) degraded")
    if c.pods_evicted and not too_many_evicted:
        parts.append(f"{c.pods_evicted} evicted pod(s)")
    return ", ".join(parts) or "All healthy"



def build_vm(snap: ClusterSnapshot, node: Optional[NodeInfo], detail: bool = False,
             evicted_limit: int = DEFAULT_EVICTED_LIMIT,
             critical: Collection[str] = tuple(DEFAULT_CRITICAL)) -> VMSummary | VMDetail:
    single = len(snap.nodes) <= 1
    if node is None:
        name, subtitle = snap.name, None
    elif single:
        name, subtitle = snap.name, (node.name if node.name != snap.name else None)
    else:
        name, subtitle = node.name, f"in cluster {snap.name}"

    common = dict(
        key=f"{snap.id}/{node.name if node else NO_NODE}",
        cluster_id=snap.id,
        cluster_name=snap.name,
        node=node.name if node else None,
        name=name,
        subtitle=subtitle,
        checked_at=snap.checked_at or None,
        reachable=snap.reachable,
        latency_ms=snap.latency_ms,
        server_version=snap.server_version,
        metrics_available=snap.metrics_available,
        error=snap.error,
    )
    if node is None:  # unreachable or not checked yet
        vm = dict(common, status=vm_status(snap.status), reason=snap.reason)
        return VMDetail(**vm, partial_errors=snap.partial_errors, duration_ms=snap.duration_ms) if detail else VMSummary(**vm)

    services = _services_on(snap, node.name)
    events = _events_on(snap, node.name, services)
    counts = _counts(services, node, events, critical)
    mine, other_unhealthy = split_by_namespace(services, critical)
    vm = dict(
        common,
        status=vm_status(worst([node.status] + mine), counts.pods_evicted, evicted_limit, other_unhealthy),
        reason=_reason(node, counts, evicted_limit, critical),
        internal_ip=node.internal_ip,
        cpu_percent=node.cpu_percent,
        memory_percent=node.memory_percent,
        bad_conditions=[c.type for c in node.conditions if not c.ok],
        counts=counts,
        main_version=most_common(s.version for s in services),
    )
    if not detail:
        return VMSummary(**vm)
    return VMDetail(
        **vm,
        node_info=node,
        services=services,
        events=events,
        namespaces=snap.namespaces,
        partial_errors=snap.partial_errors,
        duration_ms=snap.duration_ms,
        shared_cluster=not single,
    )


def vms_of(snap: ClusterSnapshot, detail: bool = False, evicted_limit: int = DEFAULT_EVICTED_LIMIT,
           critical: Collection[str] = tuple(DEFAULT_CRITICAL)) -> list[VMSummary | VMDetail]:
    if not snap.nodes:
        return [build_vm(snap, None, detail, evicted_limit, critical)]
    return [build_vm(snap, n, detail, evicted_limit, critical) for n in snap.nodes]


def fleet_versions(details: list[VMDetail]) -> dict[str, str]:
    """For each service (namespace/kind/name), the version most VMs run. Only for services on 2+ VMs
    where one version clearly leads; on a tie no VM is flagged, since none is the odd one out."""
    seen: dict[str, list[Optional[str]]] = defaultdict(list)
    for vm in details:
        for s in vm.services:
            seen[s.id].append(s.version)
    out = {}
    for sid, versions in seen.items():
        usual = majority(versions)
        if usual and len(versions) >= 2:
            out[sid] = usual
    return out


def fleet_digests(details: list[VMDetail], fleet: dict[str, str]) -> dict[str, str]:
    """For each service, the image digest most VMs on the usual version pulled. A VM on that version with
    another digest runs a different build under the same tag (re-pushed tag, or another registry)."""
    seen: dict[str, list[Optional[str]]] = defaultdict(list)
    for vm in details:
        for s in vm.services:
            if s.id in fleet and s.version == fleet[s.id] and s.image_digest:
                seen[s.id].append(s.image_digest)
    return {sid: d for sid, digests in seen.items() if len(digests) >= 2 and (d := majority(digests))}


def _key_service(services: list[ServiceInfo], name: str) -> Optional[ServiceInfo]:
    """The service with that name, in any namespace and of any kind; if several match, the one with the most pods."""
    matches = sorted((s for s in services if s.name == name), key=lambda s: -len(s.pods))
    return matches[0] if matches else None


def fleet_key_versions(details: list[VMDetail], wanted: dict[str, str]) -> dict[str, str]:
    """For each key-version label, the version most VMs run. Matched by name as on each VM, so a VM is still
    compared when the service changed kind between releases (e.g. a Deployment that became a StatefulSet)."""
    out = {}
    for label, name in wanted.items():
        versions = [s.version for vm in details if (s := _key_service(vm.services, name))]
        usual = majority(versions)
        if usual and len(versions) >= 2:
            out[label] = usual
    return out


def add_key_versions(vm: VMSummary, services: list[ServiceInfo], wanted: dict[str, str],
                     fleet: Optional[dict[str, str]] = None) -> None:
    """Fills vm.key_versions: for each label, the version of the service with that name on this VM, and the
    version most VMs run when it differs. fleet: label -> that version (fleet_key_versions)."""
    fleet = fleet or {}
    out = []
    for label, name in wanted.items():
        s = _key_service(services, name)
        if s is None:
            out.append(KeyVersion(label=label, service=name))
            continue
        usual = fleet.get(label)
        out.append(KeyVersion(label=label, service=name, found=True, version=s.version,
                              usual=usual if usual and usual != s.version else None))
    vm.key_versions = out


def _natural(name: str) -> list:
    """Sort key so vm-2 comes before vm-10."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def fleet_spread(details: list[VMDetail]) -> dict[str, dict[Optional[str], list[str]]]:
    """For each service id: version -> the names of the VMs that run it."""
    out: dict[str, dict[Optional[str], list[str]]] = defaultdict(lambda: defaultdict(list))
    for vm in details:
        for s in vm.services:
            out[s.id][s.version].append(vm.name)
    return out


def add_version_spread(vm: VMDetail, spread: dict[str, dict[Optional[str], list[str]]],
                       fleet: dict[str, str], details: list[VMDetail]) -> None:
    """Fills vm.version_spread for the services in vm.version_drift: which VMs run which version. For a build
    difference (same version, another image build), the VMs on the usual version grouped by image digest."""
    drifted = {d.service: d for d in vm.version_drift}
    out: dict[str, list[VersionGroup]] = {}
    for s in vm.services:
        d = drifted.get(f"{s.namespace}/{s.name}")
        if d is None or d.service in out:
            continue
        if d.kind == "build":
            by_digest: dict[Optional[str], list[str]] = defaultdict(list)
            for other in details:
                o = next((x for x in other.services if x.id == s.id and x.version == fleet.get(s.id)), None)
                if o is not None:
                    by_digest[o.image_digest].append(other.name)
            groups = [VersionGroup(version=s.version, digest=dg, vms=sorted(set(n), key=_natural))
                      for dg, n in by_digest.items()]
        else:
            groups = [VersionGroup(version=v, vms=sorted(set(n), key=_natural)) for v, n in spread.get(s.id, {}).items()]
        out[d.service] = sorted(groups, key=lambda g: (-len(g.vms), str(g.version), str(g.digest)))
    vm.version_spread = out


def add_drift(vm: VMSummary, services: list[ServiceInfo], fleet: dict[str, str],
              digests: Optional[dict[str, str]] = None) -> None:
    digests = digests or {}
    drift = []
    for s in services:
        if s.id not in fleet:
            continue
        if s.version != fleet[s.id]:
            drift.append(VersionDrift(service=f"{s.namespace}/{s.name}", version=s.version, usual=fleet[s.id]))
        elif s.id in digests and s.image_digest and s.image_digest != digests[s.id]:
            drift.append(VersionDrift(service=f"{s.namespace}/{s.name}", version=s.version, usual=fleet[s.id],
                                      kind="build", digest=s.image_digest, usual_digest=digests[s.id]))
    vm.version_drift = drift
