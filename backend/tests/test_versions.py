from app.health import classify_pod, classify_service
from app.models import ServiceInfo
from app.versions import explicit_tag, image_digest, image_tag, majority, most_common, pod_version, workload_version

IMG = "registry.eu1-dev.example.com/dev/acu/automation-system-management:1.2.0.3675723"
DIGEST = "sha256:d490cc9e711e2cfbf2c5db7e54aaf19d6433c3e16830d1bbbe4aa8b8567d52f4"


def test_image_tag():
    assert image_tag("registry.local:5000/sim/physics:2.4.1") == "2.4.1"
    assert image_tag("registry.local:5000/sim/physics") == "latest"
    assert image_tag("nginx") == "latest"
    assert image_tag("postgres:15.6@sha256:abcdef0123456789") == "15.6"
    assert image_tag("app@sha256:abcdef0123456789ff") == "abcdef012345"
    assert image_tag(None) is None
    assert image_tag(IMG) == "1.2.0.3675723"
    assert explicit_tag("registry.local:5000/sim/physics") is None


def test_image_digest():
    assert image_digest(f"{IMG.rsplit(':', 1)[0]}@{DIGEST}") == DIGEST
    assert image_digest(f"docker-pullable://r/app@{DIGEST}") == DIGEST
    assert image_digest(DIGEST) == DIGEST
    assert image_digest("") is None and image_digest(None) is None


def test_image_tag_is_the_version_and_sidecars_are_skipped():
    pod = {
        "metadata": {"labels": {"app.kubernetes.io/version": "3.0.0"}},
        "spec": {"containers": [{"name": "istio-proxy", "image": "istio/proxyv2:1.20"},
                                {"name": "app", "image": "r/app:2.9"}]},
    }
    assert pod_version(pod) == ("2.9", ["r/app:2.9"])
    # no usable tag: the version label decides
    pod["spec"]["containers"][1]["image"] = "r/app:latest"
    assert pod_version(pod) == ("3.0.0", ["r/app:latest"])
    del pod["metadata"]["labels"]
    assert pod_version(pod) == ("latest", ["r/app:latest"])


def test_workload_version_from_template_and_cronjob():
    dep = {"metadata": {}, "spec": {"template": {"metadata": {"labels": {"version": "1.2"}},
                                                 "spec": {"containers": [{"name": "a", "image": "r/a:9"}]}}}}
    assert workload_version(dep) == ("9", ["r/a:9"])
    cron = {"metadata": {}, "spec": {"jobTemplate": {"spec": {"template": {"spec": {"containers": [{"name": "r", "image": "r/rep:4.1"}]}}}}}}
    assert workload_version(cron) == ("4.1", ["r/rep:4.1"])


def test_most_common():
    assert most_common(["2.4.1", "2.4.1", "2.3.8", None]) == "2.4.1"
    assert most_common([None]) is None
    assert most_common(["b", "a"]) == "a"  # ties are stable


def _pod(name="p", image=IMG, running_image=None, image_id=f"r@{DIGEST}", state=None):
    cs = {"name": "app", "image": running_image or image, "ready": True, "restartCount": 0,
          "state": state or {"running": {}}}
    if image_id:
        cs["imageID"] = image_id
    return {
        "metadata": {"name": name, "namespace": "ns"},
        "spec": {"containers": [{"name": "app", "image": image, "imagePullPolicy": "Always"}]},
        "status": {"phase": "Running" if not state else "Pending", "containerStatuses": [cs]},
    }


def test_pulled_image_is_recorded():
    p = classify_pod(_pod())
    assert p.status == "healthy" and p.version == "1.2.0.3675723"
    assert (p.image_status, p.image_digest) == ("pulled", DIGEST)
    c = p.containers[0]
    assert (c.image, c.running_image, c.pull_policy, c.image_digest) == (IMG, IMG, "Always", DIGEST)


def test_pull_failure():
    p = classify_pod(_pod(image_id=None, state={"waiting": {"reason": "ImagePullBackOff", "message": "manifest unknown"}}))
    assert p.status == "unhealthy" and p.reason == "ImagePullBackOff"
    assert p.image_status == "failed" and p.image_digest is None


def test_running_another_tag_than_the_spec_asks_for():
    p = classify_pod(_pod(running_image=IMG.replace("1.2.0.3675723", "1.1.9.3600000")))
    assert p.status == "warning" and p.reason == "ImageMismatch" and p.image_status == "mismatch"
    # containerd sometimes reports only the image id: that is not a mismatch
    assert classify_pod(_pod(running_image=DIGEST)).image_status == "pulled"


def test_same_version_different_builds_is_flagged():
    other = "sha256:" + "0" * 64
    pods = [classify_pod(_pod("a")), classify_pod(_pod("c")), classify_pod(_pod("b", image_id=f"r@{other}"))]
    svc = classify_service(ServiceInfo(id="ns/Deployment/x", namespace="ns", kind="Deployment", name="x",
                                       status="healthy", pods=pods))
    assert svc.mixed_builds and svc.status == "warning"
    # says which pod differs, out of how many, and the tag they share
    assert svc.reason == svc.builds_note == (
        f"1 of 3 pods runs a different image than the others, though all are tagged {pods[0].version} (b)")
    assert svc.image_digests == sorted([DIGEST, other]) and svc.pods_pulled == 3


def test_majority_needs_a_clear_leader():
    assert majority(["2.4.1", "2.4.1", "2.3.8", None]) == "2.4.1"
    assert majority(["b", "a"]) is None  # 2 VMs on 2 versions: neither is "the usual"
    assert majority(["a", "a", "b", "b", "c"]) is None
    assert majority([None]) is None
    assert majority(["a"]) == "a"


def test_different_images_with_the_same_tag_are_not_compared():
    # the control plane: three programs that share the Kubernetes version as their tag
    def cp(name, digest):
        p = _pod(name, image=f"registry.local/k8s/{name.split('-node')[0]}:v1.33.3", image_id=f"r@sha256:{digest * 64}")
        return classify_pod(p)

    pods = [cp("kube-apiserver-node", "a"), cp("kube-scheduler-node", "b"), cp("kube-controller-manager-node", "c")]
    static = classify_service(ServiceInfo(id="kube-system/StaticPod/(static pods)", namespace="kube-system",
                                          kind="StaticPod", name="(static pods)", status="healthy", pods=pods))
    assert not static.mixed_builds and static.status == "healthy" and static.image_digest is None
    assert len(static.image_digests) == 3 and not any(p.odd_build for p in static.pods)

    # a real service whose pods run two different images with the same tag: each image is compared on its own
    pods = [cp("kube-apiserver-node", "a"), cp("kube-scheduler-node", "b")]
    svc = classify_service(ServiceInfo(id="ns/Deployment/x", namespace="ns", kind="Deployment", name="x",
                                       status="healthy", pods=pods))
    assert not svc.mixed_builds and svc.status == "healthy"


def test_the_odd_pod_is_marked():
    other = "sha256:" + "0" * 64
    pods = [classify_pod(_pod("a")), classify_pod(_pod("b", image_id=f"r@{other}")), classify_pod(_pod("c"))]
    svc = classify_service(ServiceInfo(id="ns/Deployment/x", namespace="ns", kind="Deployment", name="x",
                                       status="healthy", pods=pods))
    assert [p.odd_build for p in svc.pods] == [False, True, False]
