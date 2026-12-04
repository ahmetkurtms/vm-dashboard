"""Groups pods into 'services': the top-level workload that owns them."""

from __future__ import annotations

from typing import Optional

from .health import classify_service
from .models import Condition, PodInfo, ServiceInfo
from .versions import most_common, workload_version


def _controller(meta: dict) -> Optional[dict]:
    refs = meta.get("ownerReferences") or []
    return next((r for r in refs if r.get("controller")), refs[0] if refs else None)


def build_owner_index(replicasets: list[dict], jobs: list[dict]) -> dict[tuple[str, str, str], tuple[str, str]]:
    """(namespace, kind, name) of a ReplicaSet/Job -> (kind, name) of its own owner."""
    index: dict[tuple[str, str, str], tuple[str, str]] = {}
    for kind, items in (("ReplicaSet", replicasets), ("Job", jobs)):
        for obj in items:
            meta = obj.get("metadata") or {}
            owner = _controller(meta)
            if owner:
                index[(meta.get("namespace", ""), kind, meta.get("name", ""))] = (owner.get("kind", "?"), owner.get("name", "?"))
    return index


def resolve_owner(pod: dict, owner_index: dict[tuple[str, str, str], tuple[str, str]]) -> tuple[str, str]:
    """Top-level (kind, name) that owns this pod, following ReplicaSet->Deployment and Job->CronJob."""
    meta = pod.get("metadata") or {}
    ns = meta.get("namespace", "")
    owner = _controller(meta)
    if not owner:
        return ("Pod", "(standalone pods)")
    kind, name = owner.get("kind", "?"), owner.get("name", "?")
    if kind == "Node":  # static / mirror pods, e.g. kube-apiserver
        return ("StaticPod", "(static pods)")
    for _ in range(3):  # walk up a few levels at most
        parent = owner_index.get((ns, kind, name))
        if not parent:
            break
        kind, name = parent
    return (kind, name)


def _deployment_of_replicaset(pod: dict, rs_name: str, ns: str, deployments: set[tuple[str, str]]) -> Optional[tuple[str, str]]:
    """When the ReplicaSet itself could not be read (e.g. no permission to list them), find its Deployment
    from the name Kubernetes gives it, "<deployment>-<pod-template-hash>", so the pods are not shown as a
    second, separate service. Only used when that Deployment really exists."""
    h = ((pod.get("metadata") or {}).get("labels") or {}).get("pod-template-hash")
    if h and rs_name.endswith(f"-{h}") and (ns, rs_name[: -len(h) - 1]) in deployments:
        return ("Deployment", rs_name[: -len(h) - 1])
    return None


def _replicas(kind: str, obj: dict) -> tuple[Optional[int], Optional[int]]:
    spec, st = obj.get("spec") or {}, obj.get("status") or {}
    if kind in ("Deployment", "StatefulSet", "ReplicaSet"):
        desired = spec.get("replicas")
        return (1 if desired is None else int(desired)), int(st.get("readyReplicas") or 0)
    if kind == "DaemonSet":
        return int(st.get("desiredNumberScheduled") or 0), int(st.get("numberReady") or 0)
    return None, None


def group_services(
    pods: list[tuple[dict, PodInfo]],
    owner_index: dict[tuple[str, str, str], tuple[str, str]],
    workloads: dict[str, list[dict]],
) -> list[ServiceInfo]:
    """
    pods: (raw pod JSON, classified PodInfo) pairs.
    workloads: kind -> raw objects (Deployment, StatefulSet, DaemonSet, CronJob): their replica counts, version
               and conditions. Workloads with zero pods are returned too; the collector leaves them out.
    """
    services: dict[str, ServiceInfo] = {}

    def get(ns: str, kind: str, name: str) -> ServiceInfo:
        sid = f"{ns}/{kind}/{name}"
        if sid not in services:
            services[sid] = ServiceInfo(id=sid, namespace=ns, kind=kind, name=name, status="healthy")
        return services[sid]

    for kind, items in workloads.items():
        for obj in items:
            meta = obj.get("metadata") or {}
            svc = get(meta.get("namespace", ""), kind, meta.get("name", "?"))
            svc.desired, svc.ready = _replicas(kind, obj)
            svc.version, svc.images = workload_version(obj)
            spec, st = obj.get("spec") or {}, obj.get("status") or {}
            if kind == "Deployment":
                svc.conditions = [Condition(type=c.get("type") or "?", status=c.get("status") or "?",
                                            reason=c.get("reason"), message=c.get("message"))
                                  for c in st.get("conditions") or []]
            elif kind == "CronJob":
                svc.schedule = spec.get("schedule")
                svc.suspended = bool(spec.get("suspend"))
                svc.last_schedule = st.get("lastScheduleTime")
                svc.active_jobs = len(st.get("active") or [])

    deployments = {((o.get("metadata") or {}).get("namespace", ""), (o.get("metadata") or {}).get("name"))
                   for o in workloads.get("Deployment", [])}
    for raw, info in pods:
        kind, name = resolve_owner(raw, owner_index)
        if kind == "ReplicaSet":
            kind, name = _deployment_of_replicaset(raw, name, info.namespace, deployments) or (kind, name)
        get(info.namespace, kind, name).pods.append(info)

    for svc in services.values():
        svc.pods.sort(key=lambda p: (p.status == "evicted", p.name))
        active = [p for p in svc.pods if p.status != "evicted"]
        svc.pod_versions = sorted({p.version for p in active if p.version})
        if svc.version is None:  # no workload object (standalone / static pods): use the pods' version
            svc.version = most_common(p.version for p in active) or most_common(p.version for p in svc.pods)
            svc.images = sorted({i for p in svc.pods for i in p.images})
        classify_service(svc)

    return sorted(services.values(), key=lambda s: (s.namespace, s.name, s.kind))
