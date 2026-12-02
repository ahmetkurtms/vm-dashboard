from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.kubeconfigs import inspect_kubeconfig
from app.main import create_app

TOKEN_KC = """apiVersion: v1
kind: Config
clusters:
- name: lab
  cluster: {server: "https://127.0.0.1:1", insecure-skip-tls-verify: true}
users:
- name: me
  user: {token: s3cret-token}
contexts:
- name: lab-vm-01
  context: {cluster: lab, user: me}
current-context: lab-vm-01
"""

EXEC_KC = TOKEN_KC.replace("user: {token: s3cret-token}",
                           "user: {exec: {apiVersion: client.authentication.k8s.io/v1beta1, "
                           "command: vmdash-no-such-plugin, args: [oidc-login, get-token, --oidc-client-secret=x]}}")


def test_inspect_valid_token_kubeconfig():
    c = inspect_kubeconfig(TOKEN_KC)
    assert c.ok and c.errors == []
    [ctx] = c.contexts
    assert (ctx.context, ctx.server, ctx.user, ctx.auth) == ("lab-vm-01", "https://127.0.0.1:1", "me", "token")
    assert "s3cret" not in c.model_dump_json()  # never echoes secrets
    assert any("insecure-skip-tls-verify" in w for w in c.warnings)


def test_inspect_exec_plugin_is_described_not_run():
    c = inspect_kubeconfig(EXEC_KC)
    assert c.ok and c.exec_commands == ["vmdash-no-such-plugin"]
    assert c.contexts[0].auth == "runs: vmdash-no-such-plugin oidc-login get-token"
    assert "--oidc-client-secret" not in c.model_dump_json()
    assert any("not installed" in w for w in c.warnings)


def test_inspect_rejects_bad_input():
    assert "empty" in inspect_kubeconfig("  ").errors[0]
    assert "not valid YAML" in inspect_kubeconfig("clusters: [unclosed").errors[0]
    assert "does not look like" in inspect_kubeconfig("just text").errors[0]
    assert "Deployment" in inspect_kubeconfig("kind: Deployment\nmetadata: {name: x}").errors[0]
    assert "no contexts" in inspect_kubeconfig("kind: Config\nclusters: []").errors[0]
    broken = TOKEN_KC.replace("cluster: lab, user: me", "cluster: nope, user: me")
    assert "cluster 'nope'" in inspect_kubeconfig(broken).errors[0]


def _app(tmp_path, **kw):
    settings = Settings(kubeconfigs=[], db_path=str(tmp_path / "t.db"), kubeconfig_dir=str(tmp_path / "kc"),
                        request_timeout_seconds=2)
    return TestClient(create_app(settings, start_scheduler=False, **kw))


def test_add_kubeconfig_end_to_end(tmp_path):
    with _app(tmp_path) as api:
        assert api.get("/api/overview").json()["vms"] == []

        check = api.post("/api/kubeconfigs/check", json={"content": TOKEN_KC}).json()
        assert check["ok"] and check["contexts"][0]["context"] == "lab-vm-01"
        assert not (tmp_path / "kc").exists()  # checking saves nothing

        r = api.post("/api/kubeconfigs", json={"content": TOKEN_KC, "display_name": "Lab VM 1"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["file"] == "lab-vm-1.yaml"
        assert [(v["name"], v["status"]) for v in body["vms"]] == [("Lab VM 1", "unreachable")]
        assert (tmp_path / "kc" / "lab-vm-1.yaml").read_text() == TOKEN_KC

        ov = api.get("/api/overview").json()
        assert [v["name"] for v in ov["vms"]] == ["Lab VM 1"]

        dup = api.post("/api/kubeconfigs", json={"content": TOKEN_KC})
        assert dup.status_code == 400 and "already added" in dup.json()["detail"]
        assert api.post("/api/kubeconfigs", json={"content": "nope"}).status_code == 400


def test_add_kubeconfig_is_guarded(tmp_path):
    with _app(tmp_path) as api:
        evil = api.post("/api/kubeconfigs", json={"content": TOKEN_KC}, headers={"Origin": "https://evil.example"})
        assert evil.status_code == 403
        rebind = api.post("/api/kubeconfigs", json={"content": TOKEN_KC}, headers={"Host": "evil.example:8000"})
        assert rebind.status_code == 403
        no_type = api.post("/api/kubeconfigs", content=b'{"content": "x"}', headers={"Content-Type": ""})
        assert no_type.status_code in (415, 422)
        assert not (tmp_path / "kc").exists()
    with _app(tmp_path, local_only=False) as api:
        assert api.post("/api/kubeconfigs", json={"content": TOKEN_KC}).status_code == 403
    with _app(tmp_path, demo=True) as api:
        assert api.post("/api/kubeconfigs/check", json={"content": TOKEN_KC}).status_code == 409
