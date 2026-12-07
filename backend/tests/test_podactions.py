"""Deleting pods: finished ones only if they are still finished, or any one pod / a namespace's pods; always with
the uid as a precondition; fake in demo mode."""

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
from kubernetes.client.exceptions import ApiException

from app import podactions
from app.config import Settings
from app.demo import DISK_BEFORE, DISK_NOW, FORBIDDEN, HEALTHY, DemoFleet, demo_refs, demo_vm
from app.main import create_app

EVICTED = {"phase": "Failed", "reason": "Evicted"}


class FakeCore:
    def __init__(self, pods: dict, delete_errors: dict | None = None):
        self.pods, self.delete_errors, self.deleted = pods, delete_errors or {}, []

    def read_namespaced_pod(self, name, ns, **_):
        pod = self.pods.get((ns, name))
        if isinstance(pod, int):
            raise ApiException(status=pod)
        if pod is None:
            raise ApiException(status=404)
        return SimpleNamespace(data=json.dumps(pod).encode())

    def delete_namespaced_pod(self, *_, **__):
        raise AssertionError("pods are removed with an Eviction, as OpenLens does, not a DELETE")

    def create_namespaced_pod_eviction(self, name, ns, body, **_):
        if (ns, name) in self.delete_errors:
            raise ApiException(status=self.delete_errors[(ns, name)])
        assert (body.api_version, body.kind, body.metadata.name, body.metadata.namespace) == ("policy/v1", "Eviction", name, ns)
        self.deleted.append((ns, name, body.delete_options.preconditions.uid if body.delete_options else None))


class FakeApi:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _pod(uid, status):
    return {"metadata": {"uid": uid}, "status": status}


def test_only_still_evicted_pods_are_deleted(monkeypatch):
    core = FakeCore(
        {
            ("ns", "evicted"): _pod("u1", EVICTED),
            ("ns", "running-now"): _pod("u2", {"phase": "Running"}),
            ("ns", "no-rights"): 403,
            ("ns", "no-delete"): _pod("u4", EVICTED),
            ("ns", "replaced"): _pod("u5", EVICTED),
            ("hidden", "x"): _pod("u6", EVICTED),
        },
        delete_errors={("ns", "no-delete"): 403, ("ns", "replaced"): 409},
    )
    monkeypatch.setattr(podactions.client, "CoreV1Api", lambda api: core)
    ref = SimpleNamespace(api_client=FakeApi)
    names = ["evicted", "running-now", "gone", "no-rights", "no-delete", "replaced"]
    results = podactions.delete_evicted(ref, Settings(exclude_namespaces=["hidden"]),
                                        [("ns", n) for n in names] + [("hidden", "x")])
    assert [(r.name, r.outcome) for r in results] == [
        ("evicted", "deleted"), ("running-now", "skipped"), ("gone", "gone"), ("no-rights", "forbidden"),
        ("no-delete", "forbidden"), ("replaced", "skipped"), ("x", "skipped"),
    ]
    assert core.deleted == [("ns", "evicted", "u1")]  # with the uid, so a newer pod of that name is safe


def test_any_pod_is_deleted_when_no_kinds_are_given(monkeypatch):
    core = FakeCore(
        {
            ("ns", "running"): _pod("u1", {"phase": "Running"}),
            ("ns", "evicted"): _pod("u2", EVICTED),
            ("ns", "guarded"): _pod("u3", {"phase": "Running"}),
            ("hidden", "x"): _pod("u4", {"phase": "Running"}),
        },
        delete_errors={("ns", "guarded"): 429},
    )
    monkeypatch.setattr(podactions.client, "CoreV1Api", lambda api: core)
    ref = SimpleNamespace(api_client=FakeApi)
    results = podactions.delete_pods(ref, Settings(exclude_namespaces=["hidden"]),
                                     [("ns", "running"), ("ns", "evicted"), ("ns", "guarded"), ("hidden", "x")], None)
    assert [(r.name, r.outcome) for r in results] == [
        ("running", "deleted"), ("evicted", "deleted"), ("guarded", "failed"), ("x", "skipped"),
    ]
    assert "disruption budget" in results[2].detail  # a PodDisruptionBudget refused the running pod
    assert core.deleted == [("ns", "running", "u1"), ("ns", "evicted", "u2")]


def _demo(tmp_path):
    settings = Settings(kubeconfigs=[], db_path=str(tmp_path / "d.db"), kubeconfig_dir=str(tmp_path / "kc"),
                        interval_minutes=60)
    api = TestClient(create_app(settings, start_scheduler=False, demo=True))
    api.post("/api/refresh")  # as the app does when it starts: the seeded history ends an interval ago
    return api


def _url(name):
    vm = demo_vm(name)
    return f"/api/vms/{vm.id}/{vm.node}"


def _evicted(vm):
    return [p["name"] for s in vm["services"] for p in s["pods"] if p["status"] == "evicted"]


def test_demo_deletes_per_service_and_whole_vm(tmp_path):
    with _demo(tmp_path) as api:
        url = _url(DISK_BEFORE)  # its disk was full earlier: 104 evicted pods were left behind
        vm = api.get(url).json()
        assert vm["can_delete_evicted"] and len(_evicted(vm)) == 104 and vm["status"] == "unhealthy"
        assert api.post(f"{url}/delete-evicted", json={"service": "navify-anywhere-openebs/Deployment/nope"}).status_code == 404
        r = api.post(f"{url}/delete-evicted",
                     json={"service": "navify-anywhere-openebs/Deployment/openebs-localpv-provisioner"}).json()
        assert r["deleted"] == 14 and r["demo"] and {x["outcome"] for x in r["results"]} == {"deleted"}
        vm = api.get(url).json()
        assert len(_evicted(vm)) == vm["counts"]["pods_evicted"] == 90

        # the whole VM: every service's evicted pods
        before = _evicted(vm)
        r = api.post(f"{url}/delete-evicted", json={}).json()
        assert sorted(x["name"] for x in r["results"]) == sorted(before) and r["deleted"] == 90
        vm = api.get(url).json()
        assert _evicted(vm) == [] and vm["status"] == "healthy" and "evicted" not in vm["reason"]
        assert api.post(f"{url}/delete-evicted", json={}).json() == {"results": [], "deleted": 0, "demo": True}
        # other VMs are untouched
        assert len(_evicted(api.get(_url(DISK_NOW)).json())) > 80


def test_demo_unreachable_vm_and_setting_off(tmp_path):
    with _demo(tmp_path) as api:
        assert api.get(f"/api/vms/{demo_vm(FORBIDDEN).id}/_").json()["can_delete_evicted"] is False  # unreachable
        assert api.put("/api/settings", json={"allow_deleting_evicted_pods": False}).status_code == 200
        url = _url(DISK_BEFORE)
        assert api.get(url).json()["can_delete_evicted"] is False
        r = api.post(f"{url}/delete-evicted", json={})
        assert r.status_code == 403
        assert len(_evicted(api.get(url).json())) == 104


def test_demo_fleet_skips_pods_that_are_not_evicted(tmp_path):
    fleet = DemoFleet()
    ref = next(r for r in demo_refs() if r.name == HEALTHY)
    raw = fleet._raw(ref.id, fleet.t0)
    running = raw.pods[0]["metadata"]
    [r] = fleet.delete_evicted(ref, Settings(), [(running["namespace"], running["name"])])
    assert (r.outcome, r.detail) == ("skipped", "it is no longer finished")
    assert len(fleet._raw(ref.id, fleet.t0).pods) == len(raw.pods)


def _pods(vm, ns=None):
    return [(p["namespace"], p["name"]) for s in vm["services"] for p in s["pods"] if ns is None or p["namespace"] == ns]


def test_demo_deletes_one_running_pod(tmp_path):
    with _demo(tmp_path) as api:
        url = _url(HEALTHY)
        vm = api.get(url).json()
        ns, name = next((p["namespace"], p["name"]) for s in vm["services"] for p in s["pods"] if p["phase"] == "Running")
        assert api.post(f"{url}/delete-namespace-pods", json={"namespace": ns, "pod": "nope"}).status_code == 404
        r = api.post(f"{url}/delete-namespace-pods", json={"namespace": ns, "pod": name}).json()
        assert r["deleted"] == 1 and r["demo"] and [(x["name"], x["outcome"]) for x in r["results"]] == [(name, "deleted")]
        left = _pods(api.get(url).json())
        assert (ns, name) not in left and len(left) == len(_pods(vm)) - 1


def test_demo_deletes_every_pod_of_a_namespace(tmp_path):
    with _demo(tmp_path) as api:
        url = _url(HEALTHY)
        vm = api.get(url).json()
        counts: dict[str, int] = {}
        for ns, _ in _pods(vm):
            counts[ns] = counts.get(ns, 0) + 1
        ns = max(counts, key=counts.get)  # the namespace with the most pods
        other = [p for p in _pods(vm) if p[0] != ns]
        assert other  # pods of other namespaces, which must stay
        r = api.post(f"{url}/delete-namespace-pods", json={"namespace": ns}).json()
        assert sorted((x["namespace"], x["name"]) for x in r["results"]) == sorted(_pods(vm, ns))
        assert r["deleted"] == counts[ns]
        after = api.get(url).json()
        assert _pods(after, ns) == [] and sorted(_pods(after)) == sorted(other)
        # an empty namespace has nothing left to delete; other VMs are untouched
        assert api.post(f"{url}/delete-namespace-pods", json={"namespace": ns}).json() == {"results": [], "deleted": 0, "demo": True}
        assert _pods(api.get(_url(DISK_NOW)).json())


def test_demo_namespace_pods_need_the_setting(tmp_path):
    with _demo(tmp_path) as api:
        url = _url(HEALTHY)
        ns, name = _pods(api.get(url).json())[0]
        assert api.put("/api/settings", json={"allow_deleting_evicted_pods": False}).status_code == 200
        assert api.post(f"{url}/delete-namespace-pods", json={"namespace": ns}).status_code == 403
        assert api.post(f"{url}/delete-namespace-pods", json={"namespace": ns, "pod": name}).status_code == 403
        assert (ns, name) in _pods(api.get(url).json())
