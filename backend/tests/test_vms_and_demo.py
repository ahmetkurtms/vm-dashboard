from fastapi.testclient import TestClient

from app.config import Settings
from app.demo import DemoFleet
from app.grouping import group_services
from app.health import classify_node, classify_pod
from app.main import create_app
from app.models import ClusterSnapshot
from app.vms import add_drift, fleet_digests, fleet_versions, vms_of

from .factories import NOW, node, pod

SETTINGS = Settings(kubeconfigs=[])


def _demo_vms():
    fleet = DemoFleet(NOW)
    out = {}
    for ref in fleet.refs():
        [vm] = vms_of(fleet.collect(ref, SETTINGS, None, at=NOW), detail=True)
        out[vm.name] = vm
    fleet_map = fleet_versions(list(out.values()))
    digests = fleet_digests(list(out.values()), fleet_map)
    for vm in out.values():
        add_drift(vm, vm.services, fleet_map, digests)
    return out


def test_demo_fleet_scenarios():
    vms = _demo_vms()
    assert len(vms) == 10
    assert vms["sim-vm-01"].status == "healthy" and vms["sim-vm-01"].counts.services == 20
    assert vms["sim-vm-03"].counts.pods_evicted == 3 and "MemoryPressure" in vms["sim-vm-03"].bad_conditions
    assert vms["sim-vm-06"].status == "unreachable" and vms["sim-vm-06"].services == []
    assert vms["sim-vm-10"].reason.startswith("Cordoned")
    engine = next(s for s in vms["sim-vm-10"].services if s.name == "execution-engine")
    assert engine.not_running and engine.reason == "Scaled to 0" and engine.status == "healthy"
    assert vms["sim-vm-10"].counts.services == vms["sim-vm-01"].counts.services  # not counted as a service
    # a VM is only ever healthy, unhealthy or unreachable: warnings (vm-03's MemoryPressure) show as issues
    assert {vm.status for vm in vms.values()} <= {"healthy", "unhealthy", "unreachable"}
    assert vms["sim-vm-03"].counts.nodes_warning == 1 and vms["sim-vm-03"].status in ("healthy", "unhealthy")

    physics = next(s for s in vms["sim-vm-04"].services if s.name == "physics-engine")
    assert physics.status == "unhealthy" and physics.version == "2.5.0-rc1"
    assert physics.pod_versions == ["2.4.1", "2.5.0-rc1"]

    # drift: vm-04 runs a different physics-engine, vm-07 an older project everywhere
    assert [(d.service, d.version, d.usual) for d in vms["sim-vm-04"].version_drift] == [
        ("team-autocu/physics-engine", "2.5.0-rc1", "2.4.1")]
    assert vms["sim-vm-07"].main_version == "2.3.8" and len(vms["sim-vm-07"].version_drift) == 15
    assert vms["sim-vm-01"].version_drift == []

    # images: vm-02 pulled another build of terrain-service under the same tag; vm-08 cannot pull
    [d] = vms["sim-vm-02"].version_drift
    assert (d.service, d.kind, d.version) == ("team-autocu/terrain-service", "build", "2.4.1")
    assert d.digest and d.usual_digest and d.digest != d.usual_digest
    comms = next(s for s in vms["sim-vm-08"].services if s.name == "comms-gateway")
    assert comms.pods_pull_failed == 1 and comms.pods_pulled >= 1
    assert all(s.pods_pull_failed == 0 for s in vms["sim-vm-01"].services)


def test_multi_node_cluster_splits_into_vms():
    raw = [
        pod("web-a", owner=("ReplicaSet", "web-1"), node="vm1"),
        pod("web-b", owner=("ReplicaSet", "web-1"), node="vm2", phase="Failed", reason="Evicted", containers=[]),
        pod("db-0", owner=("StatefulSet", "db"), node="vm2"),
        pod("stuck", owner=("StatefulSet", "queue"), node=None, phase="Pending", containers=[], age_min=30),
    ]
    pairs = [(p, classify_pod(p, now=NOW)) for p in raw]
    snap = ClusterSnapshot(
        id="c", name="Cluster", context="c", checked_at=NOW.isoformat(), status="healthy", reachable=True,
        nodes=[classify_node(node("vm1")), classify_node(node("vm2"))],
        services=group_services(pairs, {}, {}),
    )
    vm1, vm2 = vms_of(snap, detail=True)
    assert (vm1.name, vm1.subtitle, vm1.key) == ("vm1", "in cluster Cluster", "c/vm1")
    names = lambda vm: {s.name: [p.name for p in s.pods] for s in vm.services}  # noqa: E731
    assert names(vm1) == {"web-1": ["web-a"], "queue": ["stuck"]}
    assert names(vm2) == {"web-1": ["web-b"], "db": ["db-0"], "queue": ["stuck"]}
    assert vm2.counts.pods_evicted == 1 and vm1.counts.pods_evicted == 0


def test_demo_api(tmp_path):
    settings = Settings(kubeconfigs=[], db_path=str(tmp_path / "x.db"))
    with TestClient(create_app(settings, start_scheduler=False, demo=True)) as api:
        ov = api.get("/api/overview").json()
        assert ov["demo"] is True and len(ov["vms"]) == 10
        assert "services" not in ov["vms"][0]
        vm = api.get("/api/vms/sim-vm-04/sim-vm-04").json()
        assert vm["fleet_versions"]["team-autocu/Deployment/physics-engine"] == "2.4.1"
        assert len(api.get("/api/clusters/sim-vm-03/history").json()) >= 95  # 24 h of 15-min checks
        assert any(c["new_status"] == "evicted" for c in api.get("/api/clusters/sim-vm-03/changes").json())
        assert api.post("/api/refresh").json() == {"checked": 10}


def test_key_versions(tmp_path):
    settings = Settings(kubeconfigs=[], db_path=str(tmp_path / "x.db"))
    with TestClient(create_app(settings, start_scheduler=False, demo=True)) as api:
        kv = {k["label"]: k for k in api.get("/api/vms/sim-vm-03/sim-vm-03").json()["key_versions"]}
        assert list(kv) == ["Software Version", "Language Pack Version"]
        assert (kv["Software Version"]["service"], kv["Software Version"]["version"]) == (
            "automation-system-management", "1.2.0.3675723")
        assert kv["Language Pack Version"]["version"] == "3.8.0.1204" and kv["Language Pack Version"]["usual"] is None
        # sim-vm-07 is on the previous release: flagged against what most VMs run
        old = {k["label"]: k for k in api.get("/api/vms/sim-vm-07/sim-vm-07").json()["key_versions"]}
        assert (old["Software Version"]["version"], old["Software Version"]["usual"]) == ("1.1.9.3600112", "1.2.0.3675723")
        # an unreachable VM still lists the labels, without versions
        down = api.get("/api/vms/sim-vm-06/_").json()["key_versions"]
        assert [k["found"] for k in down] == [False, False]
        # the overview carries them too
        assert all(len(v["key_versions"]) == 2 for v in api.get("/api/overview").json()["vms"])


def _vm_with_evicted(n: int, limit: int = 10):
    raw = [pod("web-a", owner=("ReplicaSet", "web-1"), node="vm1")] + [
        pod(f"web-ev{i}", owner=("ReplicaSet", "web-1"), node="vm1", phase="Failed", reason="Evicted", containers=[])
        for i in range(n)
    ]
    snap = ClusterSnapshot(
        id="c", name="vm1", context="c", checked_at=NOW.isoformat(), status="healthy", reachable=True,
        nodes=[classify_node(node("vm1"))], services=group_services([(p, classify_pod(p, now=NOW)) for p in raw], {}, {}),
    )
    [vm] = vms_of(snap, evicted_limit=limit)
    return vm


def test_ten_evicted_pods_make_a_vm_unhealthy():
    assert _vm_with_evicted(9).status == "healthy"  # still only an issue
    vm = _vm_with_evicted(10)
    assert vm.status == "unhealthy" and vm.reason.startswith("10 evicted pods (10 or more make a VM unhealthy)")
    assert _vm_with_evicted(3, limit=3).status == "unhealthy"  # the limit is a setting


def test_demo_events_have_every_type():
    vms = _demo_vms()
    assert vms["sim-vm-05"].counts.pods_evicted == 12 and vms["sim-vm-05"].status == "unhealthy"
    events = [e for vm in vms.values() for e in vm.events]
    assert {e.type for e in events} == {"Normal", "Warning"}
    assert any(e.critical for e in events) and not any(e.critical and e.type == "Normal" for e in events)
    assert all(e.last_seen for e in events)
    # every namespace is listed for the events filter, also those with no workloads or events
    vm01 = vms["sim-vm-01"]
    assert {"team-autocu", "kube-system", "default", "kube-node-lease"} <= set(vm01.namespaces)
    assert "default" not in {e.namespace for e in vm01.events}
    for vm in vms.values():  # newest first
        seen = [e.last_seen for e in vm.events]
        assert seen == sorted(seen, reverse=True)
