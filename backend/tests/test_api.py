"""API end-to-end against a kubeconfig whose server does not exist: the cluster must show as unreachable."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

KUBECONFIG = """
apiVersion: v1
kind: Config
clusters:
- name: dead
  cluster: {server: "https://127.0.0.1:1", insecure-skip-tls-verify: true}
users:
- name: u
  user: {token: fake}
contexts:
- name: dead-vm
  context: {cluster: dead, user: u}
- name: dead-vm-2
  context: {cluster: dead, user: u}
current-context: dead-vm
"""


def test_overview_refresh_and_unreachable(tmp_path):
    kc = tmp_path / "kubeconfigs"
    kc.mkdir()
    (kc / "a.yaml").write_text(KUBECONFIG)
    (kc / "notes.txt").write_text("not a kubeconfig")
    settings = Settings(kubeconfigs=[str(kc)], db_path=str(tmp_path / "t.db"), kubeconfig_dir=str(tmp_path / "ui"),
                        request_timeout_seconds=2, display_names={"dead-vm-2": "Second VM"})
    with TestClient(create_app(settings, start_scheduler=False)) as api:
        ov = api.get("/api/overview").json()
        assert [v["key"] for v in ov["vms"]] == ["dead-vm/_", "dead-vm-2/_"]
        assert ov["vms"][1]["name"] == "Second VM"
        assert all(v["status"] == "pending" for v in ov["vms"])

        assert api.post("/api/refresh").json() == {"checked": 2}

        detail = api.get("/api/clusters/dead-vm").json()
        assert detail["status"] == "unreachable" and detail["reachable"] is False
        assert detail["reason"] == "API server unreachable" and detail["error"]
        vm = api.get("/api/vms/dead-vm/_").json()
        assert vm["status"] == "unreachable" and vm["services"] == [] and vm["error"]
        assert api.get("/api/vms/dead-vm/nope").status_code == 404

        changes = api.get("/api/clusters/dead-vm/changes").json()
        assert changes[0]["new_status"] == "unreachable"
        assert len(api.get("/api/changes").json()) == 2
        assert len(api.get("/api/clusters/dead-vm/history").json()) == 1
        assert api.get("/api/clusters/nope").status_code == 404
        assert api.post("/api/refresh?cluster=dead-vm").json() == {"checked": 1}
