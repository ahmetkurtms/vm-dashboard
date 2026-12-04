from app.health import classify_node, classify_pod, cpu_millicores, parse_quantity

from .factories import NOW, container, node, pod, ts


def classify(p, **kw):
    return classify_pod(p, now=NOW, **kw)


# ---- quantities

def test_parse_quantity():
    assert parse_quantity("1Gi") == 2**30
    assert parse_quantity("512Ki") == 512 * 1024
    assert parse_quantity("1000000") == 1e6
    assert parse_quantity("1G") == 1e9
    assert cpu_millicores("250m") == 250
    assert cpu_millicores("2") == 2000
    assert round(cpu_millicores("123456789n"), 3) == 123.457
    assert parse_quantity(None) is None and parse_quantity("abc") is None


# ---- pods

def test_running_ready_pod_is_healthy():
    p = classify(pod())
    assert p.status == "healthy" and p.reason == "Running"
    assert p.ready_containers == 1 and p.total_containers == 1


def test_evicted_pod():
    p = classify(pod(phase="Failed", reason="Evicted",
                     message="The node was low on resource: memory.", containers=[]))
    assert p.status == "evicted"
    assert p.reason == "Evicted"
    assert "low on resource" in p.message


def test_crashloop_is_unhealthy():
    c = container(ready=False, restarts=12, state={"waiting": {"reason": "CrashLoopBackOff", "message": "back-off 5m"}})
    p = classify(pod(containers=[c]))
    assert p.status == "unhealthy" and p.reason == "CrashLoopBackOff" and p.restarts == 12


def test_image_pull_backoff_in_pending_pod_is_unhealthy():
    c = container(ready=False, state={"waiting": {"reason": "ImagePullBackOff"}})
    p = classify(pod(phase="Pending", containers=[c], age_min=1))
    assert p.status == "unhealthy" and p.reason == "ImagePullBackOff"


def test_failed_pod_is_unhealthy():
    p = classify(pod(phase="Failed", reason="Error", containers=[]))
    assert p.status == "unhealthy" and p.reason == "Error"


def test_pending_within_grace_is_healthy_then_warning():
    sched = [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable", "message": "0/3 nodes available"}]
    young = classify(pod(phase="Pending", containers=[], age_min=2, conditions=sched))
    assert young.status == "healthy" and young.reason.startswith("Starting")
    old = classify(pod(phase="Pending", containers=[], age_min=10, conditions=sched))
    assert old.status == "warning" and old.reason == "Unschedulable" and "0/3" in old.message


def test_running_not_ready_is_warning():
    p = classify(pod(containers=[container(ready=True), container(name="sidecar", ready=False)]))
    assert p.status == "warning" and p.reason == "NotReady" and p.message == "1/2 containers ready"


def test_restart_since_last_check_is_warning():
    p = classify(pod(containers=[container(restarts=3)]), prev_restarts=2)
    assert p.status == "warning" and p.reason == "Restarted"
    assert classify(pod(containers=[container(restarts=3)]), prev_restarts=3).status == "healthy"


def test_oomkilled_restart_is_reported():
    p = classify(pod(containers=[container(restarts=4, last_reason="OOMKilled")]), prev_restarts=3)
    assert p.status == "warning" and p.reason == "OOMKilled"


def test_old_oomkill_without_new_restart_is_healthy():
    p = classify(pod(containers=[container(restarts=4, last_reason="OOMKilled")]), prev_restarts=4)
    assert p.status == "healthy"


def test_completed_job_pod_is_healthy():
    c = container(ready=False, state={"terminated": {"reason": "Completed", "exitCode": 0}})
    assert classify(pod(phase="Succeeded", containers=[c])).status == "healthy"


def test_unknown_phase_is_unhealthy():
    assert classify(pod(phase="Unknown")).status == "unhealthy"


def test_terminating_pod_is_warning():
    assert classify(pod(deleting=True)).reason == "Terminating"


# ---- nodes

def test_ready_node_is_healthy():
    n = classify_node(node())
    assert n.status == "healthy" and n.roles == ["control-plane"] and n.internal_ip == "10.0.0.1"
    assert n.cpu_capacity_millicores == 4000


def test_not_ready_node_is_unhealthy():
    n = classify_node(node(ready="False"))
    assert n.status == "unhealthy" and n.reason == "NotReady"
    assert classify_node(node(ready="Unknown")).status == "unhealthy"


def test_pressure_condition_is_warning():
    n = classify_node(node(pressure="DiskPressure"))
    assert n.status == "warning" and n.reason == "DiskPressure"
    assert next(c for c in n.conditions if c.type == "DiskPressure").ok is False


def test_high_usage_from_metrics_is_warning():
    usage = {"usage": {"cpu": "3800m", "memory": "4Gi"}}
    n = classify_node(node(), usage)
    assert n.cpu_percent == 95.0 and n.memory_percent == 25.0
    assert n.status == "warning" and n.reason.startswith("High CPU")


def test_cordoned_node_is_noted():
    n = classify_node(node(unschedulable=True))
    assert n.status == "healthy" and n.reason == "Cordoned"


def test_events_of_every_type_are_kept():
    from app.collector import _events
    raw = [
        {"type": "Normal", "reason": "Pulled", "message": "Container image already present",
         "firstTimestamp": ts(50), "lastTimestamp": ts(5), "count": 3,
         "involvedObject": {"kind": "Pod", "name": "web-1", "namespace": "shop"}, "metadata": {"namespace": "shop"}},
        {"type": "Warning", "reason": "BackOff", "message": "Back-off restarting failed container",
         "lastTimestamp": ts(1), "involvedObject": {"kind": "Pod", "name": "web-2", "namespace": "shop"}},
        {"type": "Warning", "reason": "Unhealthy", "message": "Readiness probe failed",
         "lastTimestamp": ts(90), "involvedObject": {"kind": "Pod", "name": "web-3", "namespace": "shop"}},
    ]
    events = _events(raw, NOW)
    # no time window: an event 90 min old is kept; newest first
    assert [(e.reason, e.type, e.critical) for e in events] == [
        ("BackOff", "Warning", True), ("Pulled", "Normal", False), ("Unhealthy", "Warning", False)]
    # node events: Kubernetes files them under "default", but a node has no namespace
    [ev] = _events([{"type": "Warning", "reason": "NodeNotReady", "lastTimestamp": ts(2),
                     "involvedObject": {"kind": "Node", "name": "vm1"}, "metadata": {"namespace": "default"}}], NOW)
    assert ev.namespace is None and ev.critical
    pulled = events[1]
    assert pulled.count == 3 and pulled.first_seen == ts(50)[:19] + "+00:00" and pulled.last_seen < NOW.isoformat()


def _restarted(last: dict, restarts=5):
    c = container(restarts=restarts)
    c["lastState"] = {"terminated": last}
    return pod(containers=[c])


def test_restart_after_a_clean_exit_is_not_a_warning():
    # thanos-sidecar style: exits with code 0 about once an hour and is started again
    clean = {"reason": "Completed", "exitCode": 0}
    assert classify(_restarted(clean), prev_restarts=4).status == "healthy"
    assert classify(_restarted(clean), prev_restarts=4, prev_container_restarts={"app": 4}).status == "healthy"
    # a crash still is
    p = classify(_restarted({"reason": "Error", "exitCode": 1}), prev_restarts=4, prev_container_restarts={"app": 4})
    assert (p.status, p.reason) == ("warning", "Restarted")
    assert classify(_restarted({"reason": "OOMKilled", "exitCode": 137}), prev_restarts=4).reason == "OOMKilled"


def test_only_the_container_that_restarted_decides():
    side = container("sidecar", restarts=7)
    side["lastState"] = {"terminated": {"reason": "Completed", "exitCode": 0}}
    app = container("app", restarts=2)
    app["lastState"] = {"terminated": {"reason": "Error", "exitCode": 1}}  # an old crash, no new restart
    p = pod(containers=[app, side])
    assert classify(p, prev_restarts=8, prev_container_restarts={"app": 2, "sidecar": 6}).status == "healthy"
    assert classify(p, prev_restarts=8, prev_container_restarts={"app": 1, "sidecar": 7}).status == "warning"
