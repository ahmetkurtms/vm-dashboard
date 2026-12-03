"""Workloads that run nothing (scaled to 0) and pods whose ReplicaSet could not be read.

Background: a VM showed an "execution-engine" service that OpenLens did not show among its pods: the
Deployment still existed but was scaled to 0. It must not look like a healthy running service."""

from app.grouping import build_owner_index, group_services
from app.health import classify_node, classify_pod
from app.models import ClusterSnapshot
from app.vms import vms_of

from .factories import NOW, node, pod

NS = "sim"


def deployment(name, replicas, ready=0):
    return {"metadata": {"name": name, "namespace": NS},
            "spec": {"replicas": replicas, "template": {"spec": {"containers": [{"name": "app", "image": f"r/{name}:1.0"}]}}},
            "status": {"readyReplicas": ready}}


def replicaset(name, deploy):
    return {"metadata": {"name": name, "namespace": NS, "ownerReferences": [{"kind": "Deployment", "name": deploy, "controller": True}]}}


def snapshot(raw_pods, workloads, replicasets=(), nodes=("vm1",)):
    pairs = [(p, classify_pod(p, now=NOW)) for p in raw_pods]
    services = group_services(pairs, build_owner_index(list(replicasets), []), workloads)
    return ClusterSnapshot(id="c", name="c", context="c", checked_at=NOW.isoformat(), status="healthy", reachable=True,
                           nodes=[classify_node(node(n)) for n in nodes], services=services)


def by_name(vm):
    return {s.name: s for s in vm.services}


WEB = pod("web-1", ns=NS, owner=("ReplicaSet", "web-7d"))
WEB_RS = replicaset("web-7d", "web")


def test_scaled_to_zero_is_listed_as_not_running_and_not_counted():
    snap = snapshot([WEB], {"Deployment": [deployment("web", 1, 1), deployment("execution-engine", 0)]}, [WEB_RS])
    [vm] = vms_of(snap, detail=True)
    engine = by_name(vm)["execution-engine"]
    assert engine.not_running and engine.reason == "Scaled to 0" and engine.pods == []
    assert not by_name(vm)["web"].not_running
    assert vm.counts.services == 1  # only web runs here


def test_only_evicted_leftovers_still_count_as_not_running():
    evicted = pod("execution-engine-5c9-x", ns=NS, owner=("ReplicaSet", "execution-engine-5c9"), phase="Failed",
                  reason="Evicted", containers=[])
    snap = snapshot([evicted], {"Deployment": [deployment("execution-engine", 0)]},
                    [replicaset("execution-engine-5c9", "execution-engine")])
    [vm] = vms_of(snap, detail=True)
    engine = by_name(vm)["execution-engine"]
    assert engine.not_running and engine.evicted_count == 1


def test_daemonset_on_no_node():
    ds = {"metadata": {"name": "gpu-plugin", "namespace": NS}, "spec": {"template": {"spec": {"containers": []}}},
          "status": {"desiredNumberScheduled": 0, "numberReady": 0}}
    [vm] = vms_of(snapshot([], {"DaemonSet": [ds]}), detail=True)
    plugin = by_name(vm)["gpu-plugin"]
    assert plugin.not_running and plugin.reason == "Runs on no node"


def test_multi_node_scaled_to_zero_is_on_no_vm_but_stuck_workloads_are_on_every_vm():
    stuck = pod("queue-0", ns=NS, owner=("StatefulSet", "queue"), node=None, phase="Pending", containers=[], age_min=30)
    workloads = {
        "Deployment": [deployment("web", 1, 1), deployment("execution-engine", 0)],
        "StatefulSet": [{"metadata": {"name": "queue", "namespace": NS}, "spec": {"replicas": 1}, "status": {}}],
    }
    snap = snapshot([WEB, stuck], workloads, [WEB_RS], nodes=("vm1", "vm2"))
    vm1, vm2 = vms_of(snap, detail=True)
    assert "execution-engine" not in by_name(vm1) and "execution-engine" not in by_name(vm2)
    assert "queue" in by_name(vm1) and "queue" in by_name(vm2)  # wants a pod, could not get one: a problem


def test_unreadable_replicaset_falls_back_to_its_deployment():
    p = pod("execution-engine-5c9f7-x", ns=NS, owner=("ReplicaSet", "execution-engine-5c9f7"))
    p["metadata"]["labels"] = {"pod-template-hash": "5c9f7"}
    # no ReplicaSets listed (e.g. no permission), but the Deployment is known
    snap = snapshot([p], {"Deployment": [deployment("execution-engine", 1, 1)]}, [])
    [vm] = vms_of(snap, detail=True)
    services = by_name(vm)
    assert list(services) == ["execution-engine"]  # one service, not a Deployment plus a ReplicaSet
    assert services["execution-engine"].kind == "Deployment" and len(services["execution-engine"].pods) == 1


def test_replicaset_without_a_known_deployment_stays_a_replicaset():
    p = pod("old-5c9f7-x", ns=NS, owner=("ReplicaSet", "old-5c9f7"))
    p["metadata"]["labels"] = {"pod-template-hash": "5c9f7"}
    [vm] = vms_of(snapshot([p], {"Deployment": []}, []), detail=True)
    assert [(s.kind, s.name) for s in vm.services] == [("ReplicaSet", "old-5c9f7")]
