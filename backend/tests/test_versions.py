from app.versions import image_tag, majority, most_common, pod_version, workload_version


def test_image_tag():
    assert image_tag("registry.local:5000/sim/physics:2.4.1") == "2.4.1"
    assert image_tag("registry.local:5000/sim/physics") == "latest"
    assert image_tag("nginx") == "latest"
    assert image_tag("postgres:15.6@sha256:abcdef0123456789") == "15.6"
    assert image_tag("app@sha256:abcdef0123456789ff") == "abcdef012345"
    assert image_tag(None) is None


def test_version_label_wins_over_image_and_sidecars_are_skipped():
    pod = {
        "metadata": {"labels": {"app.kubernetes.io/version": "3.0.0"}},
        "spec": {"containers": [{"name": "istio-proxy", "image": "istio/proxyv2:1.20"},
                                {"name": "app", "image": "r/app:2.9"}]},
    }
    assert pod_version(pod) == ("3.0.0", ["r/app:2.9"])
    del pod["metadata"]["labels"]
    assert pod_version(pod) == ("2.9", ["r/app:2.9"])


def test_workload_version_from_template_and_cronjob():
    dep = {"metadata": {}, "spec": {"template": {"metadata": {"labels": {"version": "1.2"}},
                                                 "spec": {"containers": [{"name": "a", "image": "r/a:9"}]}}}}
    assert workload_version(dep) == ("1.2", ["r/a:9"])
    cron = {"metadata": {}, "spec": {"jobTemplate": {"spec": {"template": {"spec": {"containers": [{"name": "r", "image": "r/rep:4.1"}]}}}}}}
    assert workload_version(cron) == ("4.1", ["r/rep:4.1"])


def test_most_common():
    assert most_common(["2.4.1", "2.4.1", "2.3.8", None]) == "2.4.1"
    assert most_common([None]) is None
    assert most_common(["b", "a"]) == "a"  # ties are stable


def test_majority_needs_a_clear_leader():
    assert majority(["2.4.1", "2.4.1", "2.3.8", None]) == "2.4.1"
    assert majority(["b", "a"]) is None  # 2 VMs on 2 versions: neither is "the usual"
    assert majority(["a", "a", "b", "b", "c"]) is None
    assert majority([None]) is None
    assert majority(["a"]) == "a"
