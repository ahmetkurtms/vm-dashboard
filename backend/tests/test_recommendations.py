"""Recommendations: the shipped rule file, root causes, templating and the editable catalog."""

import os
import time

import pytest
from fastapi.testclient import TestClient

from app.config import REPO_ROOT, Settings
from app.demo import DISK_NOW, FORBIDDEN, HEALTHY, PREVIOUS, ROLLOUT, demo_vm
from app.grouping import group_services
from app.health import classify_node, classify_pod
from app.main import create_app
from app.models import KubeEvent
from app.recommendations import Catalog, VMContext, count_all, load_rules, recommend

from .factories import NOW, node, pod

RULES = load_rules((REPO_ROOT / "recommendations.yaml").read_text(encoding="utf-8"))
KC = r"C:\Users\me\vm-dashboard\kubeconfigs\talos.yaml"

# The exact eviction message from a real Talos VM.
EVICTION = ("The node was low on resource: ephemeral-storage. Threshold quantity: 10269544036, available: 7285712Ki. "
            "Container grafana was using 384Ki, request is 0, has larger consumption of ephemeral-storage. ")
TAINTED = ("0/1 nodes are available: 1 node(s) had untolerated taint {node.kubernetes.io/disk-pressure: }. "
           "preemption: 0/1 nodes are available: 1 Preemption is not helpful for scheduling.")


def vm_context(raw_pods, raw_node, events=(), **kw) -> VMContext:
    pods = [(p, classify_pod(p, now=NOW)) for p in raw_pods]
    services = group_services(pods, {}, {})
    n = classify_node(raw_node)
    return VMContext(name="talos-vm", status="unhealthy", context="me@talos", kubeconfig=KC,
                     server="https://100.123.237.187:6443", node=n, services=services, events=list(events), **kw)


def talos_node():
    n = node("talos-lns-0mk", pressure="DiskPressure")
    n["status"]["nodeInfo"]["osImage"] = "Talos (v1.10.4)"
    n["status"]["addresses"][0]["address"] = "100.123.237.187"
    n["status"]["capacity"] = {"ephemeral-storage": "100Gi"}
    n["spec"]["taints"] = [{"key": "node.kubernetes.io/disk-pressure", "effect": "NoSchedule"}]
    return n


def disk_pressure_case():
    unschedulable = [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable", "message": TAINTED}]
    return vm_context(
        [
            pod("grafana-df958bfc8-znkcp", ns="team-autocu", phase="Failed", reason="Evicted", message=EVICTION,
                owner=None, containers=[], node="talos-lns-0mk"),
            pod("valkey-74ff4f9bc9-njj6c", ns="team-autocu", phase="Pending", containers=[], owner=None,
                conditions=unschedulable, age_min=30, node=None),
            pod("tempo-0", ns="team-autocu", phase="Pending", containers=[], owner=None,
                conditions=unschedulable, age_min=2, node=None),  # still in its grace period
        ],
        talos_node(),
    )


def test_shipped_rule_file_loads():
    assert len(RULES) > 20
    assert {r.id for r in RULES} >= {"node-disk-pressure", "pod-evicted-disk", "pod-crashloop", "vm-unreachable"}


def test_disk_pressure_is_one_root_cause_with_its_consequences():
    recs = recommend(disk_pressure_case(), RULES)
    root = recs[0]
    assert root.rule == "node-disk-pressure" and root.severity == "critical"
    assert root.title == "talos-lns-0mk is low on disk (DiskPressure)"
    assert {e.rule for e in root.explained} == {"pod-evicted-disk", "pod-unschedulable-disk"}
    assert not any(r.rule.startswith("pod-") for r in recs)  # nothing left over as a separate problem
    unsched = next(e for e in root.explained if e.rule == "pod-unschedulable-disk")
    assert len(unsched.pods) == 2  # including the one still in its grace period

    why = " ".join(root.why)
    assert "below 9.6 GiB" in why and "Only 6.9 GiB was free" in why and "at least 2.6 GiB" in why
    assert "100.0 GiB" in why and "grafana" in why

    cmds = [s.command for s in root.steps if s.command]
    assert cmds[0] == "talosctl -n 100.123.237.187 usage /var --depth 2 --humanize"  # Talos detected
    delete = next(s for s in root.steps if s.command and "delete pods" in s.command)
    assert delete.destructive
    assert delete.command == (f'kubectl --kubeconfig "{KC}" --context "me@talos" delete pods -A '
                              "--field-selector=status.phase=Failed,spec.nodeName=talos-lns-0mk")
    # reserved for future automation buttons: passed through with the names filled in, never run
    assert delete.action == {"id": "delete-failed-pods", "runner": "kubectl", "params": {"node": "talos-lns-0mk"}}
    assert root.docs and count_all(recs) == 3


def test_other_os_gets_the_default_command():
    ctx = disk_pressure_case()
    ctx.node.os_image = "Ubuntu 22.04.4 LTS"
    root = recommend(ctx, RULES)[0]
    assert root.steps[0].command.startswith("ssh <user>@100.123.237.187")


def test_image_pull_advice_uses_the_registry_answer_from_events():
    waiting = {"waiting": {"reason": "ImagePullBackOff", "message": 'Back-off pulling image "r/x:9"'}}
    p = pod("x-1", ns="ns", phase="Pending", owner=None, containers=[{"name": "app", "ready": False, "restartCount": 0, "state": waiting}])
    p["spec"]["containers"][0]["image"] = "r/x:9"
    ev = KubeEvent(namespace="ns", object_kind="Pod", object_name="x-1", reason="Failed",
                      message='Failed to pull image "r/x:9": 401 Unauthorized')
    ctx = vm_context([p], node("vm1"), events=[ev])
    [rec] = recommend(ctx, RULES)
    assert rec.rule == "pod-image-unauthorized" and "401 Unauthorized" in rec.why[0]
    assert "-n ns get pod x-1 -o jsonpath=\"{.spec.imagePullSecrets}\"" in rec.steps[0].command  # jsonpath braces kept


def test_unreachable_vm():
    ctx = VMContext(name="vm9", status="unreachable", reachable=False, context="c", kubeconfig=KC,
                    server="https://10.1.2.3:6443", error="Connection to 10.1.2.3 timed out")
    [rec] = recommend(ctx, RULES)
    assert rec.rule == "vm-unreachable" and rec.steps[0].command == "Test-NetConnection 10.1.2.3 -Port 6443"


RULE_FILE = """
rules:
  - id: special
    level: pod
    match: {reason: ^CrashLoopBackOff$, namespace: ^payments$}
    title: "Payments {pod} down: call the payments team"
    why: ["{unknown_var} this line is dropped", "restarts {restarts}"]
    steps:
      - text: "only for deployments"
        when: {kind: ^Deployment$}
      - text: "{x.__class__} is not evaluated"
  - id: generic
    level: pod
    match: {reason: CrashLoopBackOff}
    title: "{service} crashes"
"""


def crashing(ns):
    st = {"waiting": {"reason": "CrashLoopBackOff"}}
    return pod("api-1", ns=ns, containers=[{"name": "app", "ready": False, "restartCount": 4, "state": st}], owner=None)


def test_custom_rules_first_match_wins_and_templates_are_safe():
    rules = load_rules(RULE_FILE)
    [rec] = recommend(vm_context([crashing("payments")], node("vm1")), rules)
    assert rec.rule == "special" and rec.title == "Payments api-1 down: call the payments team"
    assert rec.why == ["restarts 4"]
    assert [s.text for s in rec.steps] == ["{x.__class__} is not evaluated"]  # a Pod, not a Deployment
    [rec] = recommend(vm_context([crashing("shop")], node("vm1")), rules)
    assert rec.rule == "generic"


@pytest.mark.parametrize("bad, error", [
    ("rules: [{id: a, level: pod, title: t, colour: red}]", "colour"),
    ("rules: [{id: a, level: pods, title: t}]", "level"),
    ("rules: [{id: a, level: pod, title: t, match: {reason: '('}}]", "not a valid pattern"),
    ("rules: [{id: a, level: pod, title: t}, {id: a, level: pod, title: u}]", "duplicate"),
    ("rules: [", "not valid YAML"),
])
def test_rule_file_errors_are_explained(bad, error):
    with pytest.raises(ValueError, match=error):
        load_rules(bad)


def test_catalog_reloads_and_keeps_last_good_rules(tmp_path):
    f = tmp_path / "recommendations.yaml"
    f.write_text(RULE_FILE)
    cat = Catalog(f)
    rules, err = cat.get()
    assert len(rules) == 2 and err is None
    f.write_text("rules: [")
    os.utime(f, (time.time() + 5, time.time() + 5))
    rules, err = cat.get()
    assert len(rules) == 2 and "last good version" in err
    f.write_text("rules: []")
    os.utime(f, (time.time() + 10, time.time() + 10))
    assert cat.get() == ([], None)


def test_demo_api_has_recommendations(tmp_path):
    app = create_app(Settings(kubeconfigs=[], db_path=str(tmp_path / "d.db"), kubeconfig_dir=str(tmp_path / "kc"),
                              interval_minutes=60), start_scheduler=False, demo=True)
    c = TestClient(app)
    c.post("/api/refresh")  # as the app does when it starts: the seeded history ends an interval ago
    ov = c.get("/api/overview").json()
    assert ov["recommendations_error"] is None
    by = {v["name"]: v for v in ov["vms"]}
    disk = demo_vm(DISK_NOW)
    assert "recommendations" not in by[DISK_NOW]  # details only on the VM page
    assert by[DISK_NOW]["advice"] == f"{disk.node} is low on disk (DiskPressure)"
    assert by[HEALTHY]["advice"] is None and by[HEALTHY]["advice_count"] == 0
    assert by[PREVIOUS]["advice"] == "4 service(s) on a different version than most VMs"
    assert by[FORBIDDEN]["advice"] == f"{FORBIDDEN} rejects the login"

    root = c.get(f"/api/vms/{disk.id}/{disk.node}").json()["recommendations"][0]
    assert root["rule"] == "node-disk-pressure"
    assert {"pod-evicted-disk", "pod-unschedulable-disk"} <= {r["rule"] for r in root["explained"]}
    vm = demo_vm(ROLLOUT)
    assert c.get(f"/api/vms/{vm.id}/{vm.node}").json()["recommendations"][0]["rule"] == "pod-image-not-found"
