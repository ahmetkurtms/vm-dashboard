from app.grouping import build_owner_index, group_services, resolve_owner
from app.health import classify_pod
from app.models import ClusterSnapshot, NodeInfo
from app.store import Store, diff_snapshots

from .factories import NOW, container, owned, pod


def _index():
    rs = [owned("ReplicaSet", "web-7d9f", owner=("Deployment", "web"))]
    jobs = [owned("Job", "backup-2900", owner=("CronJob", "backup"))]
    return build_owner_index(rs, jobs)


def test_owner_chain():
    idx = _index()
    assert resolve_owner(pod(owner=("ReplicaSet", "web-7d9f")), idx) == ("Deployment", "web")
    assert resolve_owner(pod(owner=("Job", "backup-2900")), idx) == ("CronJob", "backup")
    assert resolve_owner(pod(owner=("StatefulSet", "db")), idx) == ("StatefulSet", "db")
    assert resolve_owner(pod(owner=None), idx) == ("Pod", "(standalone pods)")
    assert resolve_owner(pod(owner=("Node", "vm1")), idx) == ("StaticPod", "(static pods)")
    # ReplicaSet with no Deployment above it stays a ReplicaSet
    assert resolve_owner(pod(owner=("ReplicaSet", "orphan-rs")), idx) == ("ReplicaSet", "orphan-rs")


def _group(raw_pods, workloads):
    pairs = [(p, classify_pod(p, now=NOW)) for p in raw_pods]
    return {s.name: s for s in group_services(pairs, _index(), workloads)}


def test_services_group_pods_and_ignore_evicted_for_status():
    deploy = owned("Deployment", "web", spec={"replicas": 2}, status={"readyReplicas": 2})
    pods = [
        pod("web-1"), pod("web-2"),
        pod("web-old", phase="Failed", reason="Evicted", message="low on memory", containers=[]),
    ]
    svc = _group(pods, {"Deployment": [deploy]})["web"]
    assert svc.kind == "Deployment" and len(svc.pods) == 3
    assert svc.status == "healthy" and svc.evicted_count == 1
    assert svc.pods[-1].status == "evicted"  # evicted pods sorted last


def test_service_degraded_and_down():
    crash = container(ready=False, state={"waiting": {"reason": "CrashLoopBackOff"}})
    deploy = owned("Deployment", "web", spec={"replicas": 3}, status={"readyReplicas": 2})
    svc = _group([pod("web-1"), pod("web-2"), pod("web-3", containers=[crash])], {"Deployment": [deploy]})["web"]
    assert svc.status == "unhealthy"  # a crashing pod outranks "degraded"
    assert svc.reason.startswith("2/3 ready")

    deploy0 = owned("Deployment", "web", spec={"replicas": 2}, status={})
    svc0 = _group([], {"Deployment": [deploy0]})["web"]
    assert svc0.status == "unhealthy" and svc0.reason == "0/2 ready" and svc0.pods == []


def test_scaled_to_zero_is_healthy():
    svc = _group([], {"Deployment": [owned("Deployment", "web", spec={"replicas": 0}, status={})]})["web"]
    assert svc.status == "healthy" and svc.reason == "Scaled to 0"


def test_cronjob_judged_by_newest_pod():
    failed_old = pod("backup-1", phase="Failed", reason="Error", containers=[], owner=("Job", "backup-2900"), age_min=120)
    ok_new = pod("backup-2", phase="Succeeded", containers=[], owner=("Job", "backup-2900"), age_min=5)
    svc = _group([failed_old, ok_new], {"CronJob": [owned("CronJob", "backup")]})["backup"]
    assert svc.status == "healthy" and len(svc.pods) == 2


def _snap(status="healthy", node_status="healthy", pods=None, reachable=True):
    pairs = [(p, classify_pod(p, now=NOW)) for p in (pods or [pod("web-1")])]
    services = group_services(pairs, _index(), {})
    return ClusterSnapshot(
        id="c1", name="Cluster 1", context="ctx", checked_at=NOW.isoformat(), status=status, reachable=reachable,
        nodes=[NodeInfo(name="vm1", status=node_status)], services=services,
    )


def test_diff_first_snapshot_only_records_cluster():
    changes = diff_snapshots(None, _snap(pods=[pod("x", phase="Failed", reason="Evicted", containers=[])]))
    assert [c.kind for c in changes] == ["cluster"]


def test_diff_records_eviction_and_node_down():
    before = _snap(pods=[pod("web-1")])
    after = _snap(status="unhealthy", node_status="unhealthy",
                  pods=[pod("web-1", phase="Failed", reason="Evicted", message="low on memory", containers=[])])
    changes = {(c.kind, c.name): c for c in diff_snapshots(before, after)}
    assert changes[("pod", "shop/web-1")].new_status == "evicted"
    assert changes[("pod", "shop/web-1")].reason == "low on memory"
    assert changes[("node", "vm1")].old_status == "healthy"
    assert changes[("cluster", "Cluster 1")].new_status == "unhealthy"


def test_diff_unreachable_only_records_cluster():
    changes = diff_snapshots(_snap(), _snap(status="unreachable", reachable=False, pods=[]))
    assert [(c.kind, c.new_status) for c in changes] == [("cluster", "unreachable")]


def test_store_roundtrip_and_changes():
    store = Store(":memory:")
    store.save(_snap())
    later = _snap(status="unreachable", reachable=False, pods=[])
    later.checked_at = "2026-12-02T12:15:00+00:00"
    store.save(later)
    assert store.latest("c1").status == "unreachable"
    assert [c.new_status for c in store.changes("c1")] == ["unreachable", "healthy"]
    store.purge(7)
    assert store.latest("c1") is not None  # latest is always kept
