from datetime import timedelta

from fastapi.testclient import TestClient

from app.config import Settings
from app.demo import (DISK_BEFORE, DISK_NOW, FORBIDDEN, HEALTHY, IDP_CRASH, MAINTENANCE, NO_CPU, PLATFORM_ONLY, PREVIOUS,
                      REINSTALL, REPUSHED, ROLLOUT, DemoFleet, demo_vm)
from app.grouping import group_services
from app.health import classify_node, classify_pod
from app.main import create_app
from app.models import ClusterSnapshot
from app.vms import add_drift, fleet_digests, fleet_versions, vms_of

from .factories import NOW, node, pod

SETTINGS = Settings(kubeconfigs=[])


def _demo_vms(at=NOW):
    fleet = DemoFleet(NOW)
    out = {}
    for ref in fleet.refs():
        [vm] = vms_of(fleet.collect(ref, SETTINGS, None, at=at), detail=True)
        out[vm.name] = vm
    fleet_map = fleet_versions(list(out.values()))
    digests = fleet_digests(list(out.values()), fleet_map)
    for vm in out.values():
        add_drift(vm, vm.services, fleet_map, digests)
    return out


def _svc(vm, name):
    return next(s for s in vm.services if s.name == name)


def _url(name):
    vm = demo_vm(name)
    return f"/api/vms/{vm.id}/{vm.node}"


def test_demo_fleet_looks_like_the_real_one():
    vms = _demo_vms()
    assert len(vms) == 12
    ok = vms[HEALTHY]
    assert ok.status == "healthy" and 90 <= ok.counts.services <= 110 and ok.counts.pods > 100
    assert ok.subtitle == demo_vm(HEALTHY).node  # the VM is named after its cluster; its node is shown below
    assert (ok.server_version, ok.node_info.os_image, ok.node_info.roles) == ("v1.33.3", "Talos (v1.10.7)", ["control-plane"])
    assert round(ok.node_info.cpu_capacity_millicores) == 7950 and 20 < ok.memory_percent < 80
    assert {"team-autocu", "flux-system", "navify-anywhere-monitoring", "team-edgeplatformcore-iam-system"} <= {
        s.namespace for s in ok.services}
    # what every VM has and is no problem: execution-engine scaled to 0 (no pods, so not listed), the control
    # plane's static pods (one image each, some restarts at boot), leftover Completed pods
    assert "execution-engine" not in {s.name for s in ok.services}
    static = next(s for s in ok.services if s.kind == "StaticPod")
    assert static.status == "healthy" and len(static.pods) == 3 and not static.mixed_builds
    assert sum(p.restarts for p in static.pods) > 0
    operator = _svc(vms[NO_CPU], "navify-anywhere-operator")
    assert len(operator.pods) == 209 and operator.status == "healthy" and vms[NO_CPU].counts.pods > 400
    assert {p.status_text for p in operator.pods} == {"Running", "Completed"}
    # a VM is only ever healthy, unhealthy or unreachable (warnings show as issues), or warning when its only
    # unhealthy services are outside team-autocu
    assert {vm.status for vm in vms.values()} <= {"healthy", "warning", "unhealthy", "unreachable"}
    assert [n for n, vm in vms.items() if vm.status == "healthy"] == [
        HEALTHY, REPUSHED, PREVIOUS, MAINTENANCE, PLATFORM_ONLY]


def test_demo_fleet_scenarios():
    vms = _demo_vms()
    # disk full now: ~100 evicted pods, most rejected as they arrived; the replacements wait
    now = vms[DISK_NOW]
    assert now.bad_conditions == ["DiskPressure"] and now.status == "unhealthy" and now.counts.pods_evicted == 101
    assert "node.kubernetes.io/disk-pressure:NoSchedule" in now.node_info.taints
    rejected = [p for s in now.services for p in s.pods if p.message and p.message.startswith("Pod was rejected")]
    assert len(rejected) == 95
    waiting = sorted(s.name for s in now.services for p in s.pods if p.reason == "Unschedulable")
    assert waiting == ["autocu-pgsql-db", "cloud-connectivity-connector", "idp-kc-pgsql", "navify-anywhere-operator",
                       "openebs-localpv-provisioner", "px01-rabbitmq"]
    # disk was full earlier: the evicted pods stay behind and make the VM unhealthy on their own
    before = vms[DISK_BEFORE]
    assert before.bad_conditions == [] and before.counts.pods_evicted == 104 and before.status == "unhealthy"
    assert before.counts.services_unhealthy == 0

    idp = _svc(vms[IDP_CRASH], "iam-idp")
    assert idp.status == "unhealthy" and idp.pods[0].status_text == "CrashLoopBackOff" and idp.pods[0].restarts > 100

    texts = {s.name: sorted(p.status_text for p in s.pods) for s in vms[REINSTALL].services if s.status != "healthy"}
    assert texts == {"automation-system-management": ["CrashLoopBackOff", "NotReady", "Running"],
                     "backend-for-frontend": ["CreateContainerConfigError"], "configuration-management": ["NotReady"],
                     "lifecycle-management": ["NotReady"]}

    sim = _svc(vms[ROLLOUT], "simulator")
    assert sim.status == "unhealthy" and sim.pods_pull_failed == 1 and sim.pods_pulled == 1
    assert sim.condition_note.startswith("Rollout stuck (ProgressDeadlineExceeded)")
    assert "test-nginx" not in {s.name for s in vms[ROLLOUT].services}  # cannot create its pod: no pods, not listed

    [rhapsody] = _svc(vms[NO_CPU], "rhapsody").pods
    assert rhapsody.reason == "Unschedulable" and "1 Insufficient cpu" in rhapsody.message
    assert _svc(vms[NO_CPU], "regenerate-management-token").status == "unhealthy"

    assert vms[MAINTENANCE].reason.startswith("Cordoned")
    # regenerate-management-token is suspended and has no pods left: not listed
    assert "regenerate-management-token" not in {s.name for s in vms[MAINTENANCE].services}
    archiver = _svc(vms[MAINTENANCE], "observability-archiver")
    assert len(archiver.pods) == 3 and archiver.last_schedule

    lab = vms[PLATFORM_ONLY]
    assert lab.counts.services < 60 and "team-autocu" not in {s.namespace for s in lab.services}
    assert lab.node_info.memory_capacity_bytes > 40 * 2**30
    down = vms[FORBIDDEN]
    assert (down.status, down.error, down.services) == ("unreachable", "HTTP 403 Forbidden", [])

    # versions: the previous release, a re-pushed tag, a new image that does not exist
    assert vms[HEALTHY].version_drift == [] and vms[HEALTHY].main_version == "1.2.0.3675723"
    assert {(d.service, d.version) for d in vms[PREVIOUS].version_drift} == {
        ("team-autocu/backend-for-frontend", "1.1.0.3460085"), ("team-autocu/configuration-management", "1.1.0.3460085"),
        ("team-autocu/management-ui", "1.1.0.3460085"),
        ("team-autocu/static-content-server", "1.1.0.3460110")}
    [d] = vms[REPUSHED].version_drift
    assert (d.service, d.kind, d.version) == ("team-autocu/management-ui", "build", "1.2.0.3675723")
    assert d.digest and d.usual_digest and d.digest != d.usual_digest
    assert [(d.service, d.version, d.usual) for d in vms[ROLLOUT].version_drift] == [
        ("team-autocu-tool/simulator", "1.2.0.3675723", "1.2.0.3638174")]
    assert all(s.pods_pull_failed == 0 for s in vms[HEALTHY].services)


def test_demo_restarts_between_checks():
    """With the previous check known: the hourly thanos-sidecar restart is clean (no warning), an OOMKill is not."""
    fleet = DemoFleet(NOW)
    refs = {r.name: r for r in fleet.refs()}

    def pods(name, service, at):  # the pod 15 min before `at`, and at `at` (checked knowing the first)
        prev = fleet.collect(refs[name], SETTINGS, None, at=at - timedelta(minutes=15))
        [vm] = vms_of(fleet.collect(refs[name], SETTINGS, prev, at=at), detail=True)
        [before] = _svc(vms_of(prev, detail=True)[0], service).pods
        [now] = _svc(vm, service).pods
        return before, now

    five_past = NOW.replace(minute=5, second=0, microsecond=0) - timedelta(hours=1)
    before, now = pods(HEALTHY, "prometheus-kube-prometheus-stack-prometheus", five_past)
    assert now.restarts == before.restarts + 1 and now.status == "healthy"
    assert {c.name: c.last_termination_reason for c in now.containers}["thanos-sidecar"] == "Completed"

    before, now = pods(ROLLOUT, "ultracu-prometheus-server", NOW)  # OOMKilled 10 min before the app started
    assert now.restarts == before.restarts + 1 and (now.status, now.reason) == ("warning", "OOMKilled")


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
        assert ov["demo"] is True and len(ov["vms"]) == 12
        assert "services" not in ov["vms"][0]
        vm = api.get(_url(ROLLOUT)).json()
        assert vm["fleet_versions"]["team-autocu-tool/Deployment/simulator"] == "1.2.0.3638174"
        disk = demo_vm(DISK_BEFORE).id
        assert len(api.get(f"/api/clusters/{disk}/history").json()) >= 95  # 24 h of 15-min checks
        assert any(c["new_status"] == "evicted" for c in api.get(f"/api/clusters/{disk}/changes").json())
        assert api.post("/api/refresh").json() == {"checked": 12}
        # older checks are stored without their services; the newest is whole
        assert len(api.get(_url(HEALTHY)).json()["services"]) > 90


def test_key_versions(tmp_path):
    settings = Settings(kubeconfigs=[], db_path=str(tmp_path / "x.db"), interval_minutes=60)
    with TestClient(create_app(settings, start_scheduler=False, demo=True)) as api:
        api.post("/api/refresh")  # as the app does when it starts: the seeded history ends an interval ago
        kv = {k["label"]: k for k in api.get(_url(HEALTHY)).json()["key_versions"]}
        assert list(kv) == ["Software Version", "Language Pack Version"]
        assert (kv["Software Version"]["service"], kv["Software Version"]["version"]) == (
            "automation-system-management", "1.2.0.3675723")
        assert kv["Language Pack Version"]["version"] == "1.2.0.3675895" and kv["Language Pack Version"]["usual"] is None
        # the previous release: flagged against what most VMs run, also where the service changed kind
        # (its automation-system-management is a Deployment; on the other VMs a StatefulSet)
        old = {k["label"]: k for k in api.get(_url(PREVIOUS)).json()["key_versions"]}
        assert (old["Language Pack Version"]["version"], old["Language Pack Version"]["usual"]) == (
            "1.1.0.3460110", "1.2.0.3675895")
        assert (old["Software Version"]["version"], old["Software Version"]["usual"]) == ("1.1.0.3460085", "1.2.0.3675723")
        # without the team's application, or unreachable: the labels without versions
        assert [k["found"] for k in api.get(_url(PLATFORM_ONLY)).json()["key_versions"]] == [False, False]
        down = api.get(f"/api/vms/{demo_vm(FORBIDDEN).id}/_").json()["key_versions"]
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
    events = [e for vm in vms.values() for e in vm.events]
    assert {e.type for e in events} == {"Normal", "Warning"}
    assert any(e.critical for e in events) and not any(e.critical and e.type == "Normal" for e in events)
    assert all(e.last_seen for e in events)
    # a healthy VM still has warnings, as the real ones do, but none that mean something broke
    ok = vms[HEALTHY]
    assert {e.reason for e in ok.events if e.type == "Warning"} == {"FailedToRetrieveImagePullSecret"}
    assert not any(e.critical for e in ok.events)
    assert {"EvictionThresholdMet", "FreeDiskSpaceFailed", "FailedScheduling"} <= {
        e.reason for e in vms[DISK_NOW].events if e.critical}
    # every namespace is listed for the events filter, also those with no workloads or events
    assert {"team-autocu", "kube-system", "default", "kube-node-lease"} <= set(ok.namespaces)
    assert "default" not in {e.namespace for e in ok.events}
    for vm in vms.values():  # newest first
        seen = [e.last_seen for e in vm.events]
        assert seen == sorted(seen, reverse=True)
