"""Small builders for raw Kubernetes JSON, shaped like `kubectl get -o json` output."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def ts(minutes_ago: float = 60) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


def container(name="app", ready=True, restarts=0, state=None, last_reason=None):
    cs = {"name": name, "ready": ready, "restartCount": restarts, "state": state or {"running": {"startedAt": ts()}}}
    if last_reason:
        cs["lastState"] = {"terminated": {"reason": last_reason, "exitCode": 137}}
    return cs


def pod(name="web-abc", ns="shop", phase="Running", containers=None, owner=("ReplicaSet", "web-7d9f"),
        reason=None, message=None, age_min=60, node="vm1", conditions=None, deleting=False):
    containers = containers if containers is not None else [container()]
    meta = {"name": name, "namespace": ns, "creationTimestamp": ts(age_min)}
    if owner:
        meta["ownerReferences"] = [{"kind": owner[0], "name": owner[1], "controller": True}]
    if deleting:
        meta["deletionTimestamp"] = ts(0)
    status = {"phase": phase, "containerStatuses": containers}
    if reason:
        status["reason"] = reason
    if message:
        status["message"] = message
    if conditions:
        status["conditions"] = conditions
    return {
        "metadata": meta,
        "spec": {"nodeName": node, "containers": [{"name": c["name"]} for c in containers] or [{"name": "app"}]},
        "status": status,
    }


def node(name="vm1", ready="True", pressure=None, cpu="4", memory="16Gi", unschedulable=False):
    conds = [{"type": "Ready", "status": ready, "reason": "KubeletReady" if ready == "True" else "KubeletNotReady"}]
    for t in ("MemoryPressure", "DiskPressure", "PIDPressure"):
        conds.append({"type": t, "status": "True" if pressure == t else "False"})
    return {
        "metadata": {"name": name, "labels": {"node-role.kubernetes.io/control-plane": ""}, "creationTimestamp": ts(9999)},
        "spec": {"unschedulable": unschedulable},
        "status": {
            "conditions": conds,
            "allocatable": {"cpu": cpu, "memory": memory},
            "addresses": [{"type": "InternalIP", "address": "10.0.0.1"}],
            "nodeInfo": {"kubeletVersion": "v1.30.1"},
        },
    }


def owned(kind, name, ns="shop", owner=None, **extra):
    meta = {"name": name, "namespace": ns}
    if owner:
        meta["ownerReferences"] = [{"kind": owner[0], "name": owner[1], "controller": True}]
    return {"metadata": meta, **extra}
