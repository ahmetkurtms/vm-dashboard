"""What OpenLens / kubectl show for pods and workloads: status words, restarts, Deployment conditions,
CronJob schedule and suspend, pod QoS and conditions."""

from app.grouping import group_services
from app.health import classify_pod, status_text

from .factories import NOW, container, owned, pod, ts


def text(p):
    return classify_pod(p, now=NOW).status_text


def waiting(reason):
    return {"waiting": {"reason": reason}}


def test_status_words_are_kubectls():
    assert text(pod()) == "Running"
    assert text(pod(containers=[container(ready=False, state=waiting("CrashLoopBackOff"))])) == "CrashLoopBackOff"
    assert text(pod(phase="Pending", containers=[container(ready=False, state=waiting("ImagePullBackOff"))])) == "ImagePullBackOff"
    assert text(pod(phase="Pending", containers=[container(ready=False, state=waiting("ContainerCreating"))])) == "ContainerCreating"
    assert text(pod(phase="Pending", containers=[])) == "Pending"
    assert text(pod(phase="Succeeded", containers=[container(ready=False, state={"terminated": {"reason": "Completed", "exitCode": 0}})])) == "Completed"
    assert text(pod(phase="Failed", containers=[container(ready=False, state={"terminated": {"reason": "Error", "exitCode": 1}})])) == "Error"
    assert text(pod(phase="Failed", containers=[container(ready=False, state={"terminated": {"exitCode": 3}})])) == "ExitCode:3"
    assert text(pod(phase="Running", containers=[container(ready=False, state={"terminated": {"signal": 9, "exitCode": 137}})])) == "Signal:9"
    assert text(pod(deleting=True)) == "Terminating"
    assert text(pod(phase="Unknown", containers=[])) == "Unknown"


def test_evicted_is_always_evicted_and_not_ready_is_not_running():
    # kubectl may show a leftover container reason for an evicted pod; OpenLens (and we) say Evicted
    gone = pod(phase="Failed", reason="Evicted", containers=[container(ready=False, state={"terminated": {"reason": "ContainerStatusUnknown", "exitCode": 137}})])
    assert text(gone) == "Evicted"
    # a running pod that is not ready is never shown as a (green) "Running"
    p = classify_pod(pod(containers=[container(ready=False)]), now=NOW)
    assert (p.status, p.status_text) == ("warning", "NotReady")


def test_init_containers():
    p = pod(phase="Pending", containers=[container(ready=False, state=waiting("PodInitializing"))])
    p["spec"]["initContainers"] = [{"name": "migrate"}, {"name": "warm"}]
    p["status"]["initContainerStatuses"] = [
        {"name": "migrate", "ready": True, "restartCount": 0, "state": {"terminated": {"exitCode": 0, "reason": "Completed"}}},
        {"name": "warm", "ready": False, "restartCount": 0, "state": {"running": {}}},
    ]
    assert status_text(p) == "Init:1/2"
    p["status"]["initContainerStatuses"][1]["state"] = waiting("CrashLoopBackOff")
    assert status_text(p) == "Init:CrashLoopBackOff"
    p["status"]["initContainerStatuses"][1]["state"] = {"terminated": {"exitCode": 1, "reason": "Error"}}
    assert status_text(p) == "Init:Error"
    # a sidecar (an init container that keeps running) does not hold the pod in Init
    p = pod()
    p["spec"]["initContainers"] = [{"name": "proxy", "restartPolicy": "Always"}]
    p["status"]["initContainerStatuses"] = [{"name": "proxy", "ready": True, "restartCount": 0, "started": True, "state": {"running": {}}}]
    assert status_text(p) == "Running"


def test_completed_sidecar_with_a_running_container():
    p = pod(containers=[container("app"), container("job", ready=False, state={"terminated": {"reason": "Completed", "exitCode": 0}})],
            conditions=[{"type": "Ready", "status": "True"}])
    assert status_text(p) == "Running"


def test_restarts_count_main_containers_only():
    p = pod(containers=[container(restarts=2)])
    p["status"]["initContainerStatuses"] = [{"name": "init", "restartCount": 5, "state": {"terminated": {"exitCode": 0}}}]
    info = classify_pod(p, now=NOW)
    assert info.restarts == 2
    assert [c.restarts for c in info.containers if c.init] == [5]  # still shown per container


def test_qos_and_conditions():
    p = pod(conditions=[{"type": "Ready", "status": "True"}, {"type": "PodScheduled", "status": "True"}])
    p["status"]["qosClass"] = "Burstable"
    info = classify_pod(p, now=NOW)
    assert info.qos_class == "Burstable"
    assert [(c.type, c.status) for c in info.conditions] == [("Ready", "True"), ("PodScheduled", "True")]


def _deployment(conditions, ready=2):
    return owned("Deployment", "web", spec={"replicas": 2}, status={"readyReplicas": ready, "conditions": conditions})


def _services(workloads, pods=()):
    return {s.name: s for s in group_services([(p, classify_pod(p, now=NOW)) for p in pods], {}, workloads)}


def test_stuck_rollout_and_replica_failure_are_flagged():
    ok = [{"type": "Available", "status": "True"}, {"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable"}]
    pods = [pod("web-1", owner=("Deployment", "web")), pod("web-2", owner=("Deployment", "web"))]
    svc = _services({"Deployment": [_deployment(ok)]}, pods)["web"]
    assert svc.status == "healthy" and svc.condition_note is None and [c.type for c in svc.conditions] == ["Available", "Progressing"]

    stuck = [{"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded",
              "message": 'ReplicaSet "web-2" has timed out progressing.'}]
    svc = _services({"Deployment": [_deployment(stuck)]}, pods)["web"]
    assert svc.status == "warning"
    assert svc.reason == svc.condition_note == 'Rollout stuck (ProgressDeadlineExceeded): ReplicaSet "web-2" has timed out progressing.'

    quota = [{"type": "ReplicaFailure", "status": "True", "reason": "FailedCreate", "message": "exceeded quota"}]
    svc = _services({"Deployment": [_deployment(quota, ready=0)]})["web"]
    assert svc.status == "unhealthy" and svc.condition_note == "Cannot create pods (FailedCreate): exceeded quota"


def test_cronjob_schedule_suspend_and_last_run():
    cron = owned("CronJob", "report", spec={"schedule": "5 * * * *", "suspend": True,
                                            "jobTemplate": {"spec": {"template": {"spec": {"containers": []}}}}},
                 status={"lastScheduleTime": ts(30), "active": [{"name": "report-1"}]})
    svc = _services({"CronJob": [cron]})["report"]
    assert (svc.schedule, svc.suspended, svc.last_schedule, svc.active_jobs) == ("5 * * * *", True, ts(30), 1)
