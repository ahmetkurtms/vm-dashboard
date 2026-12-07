"""Adding VMs from Navify, against a small fake Navify API on localhost (no real API, no sign-in)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.navify import NavifyError, edges_from, kubeconfig_from, name_matches

from .test_kubeconfigs import TOKEN_KC

EDGES = [
    {"id": "11111111-aaaa-4bbb-8ccc-000000000001", "name": "ch-vm-01", "status": "online"},
    {"id": "11111111-aaaa-4bbb-8ccc-000000000002", "name": "tr-ist-lab-02"},
    {"id": "11111111-aaaa-4bbb-8ccc-000000000003", "name": "us-other-03"},  # filtered out
    {"id": "../../etc", "name": "ch-vm-evil"},  # not an id: never used in a URL
    {"name": "ch-vm-no-id"},
]
KC_ID = {e["id"]: TOKEN_KC.replace("lab-vm-01", f"ctx-{e['name']}") for e in EDGES if "id" in e}


class FakeNavify(BaseHTTPRequestHandler):
    seen: list = []  # (path, query, Authorization header)
    json_wrapped = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlparse(self.path)
        FakeNavify.seen.append((url.path, parse_qs(url.query), self.headers.get("Authorization")))
        if self.headers.get("Authorization") != "Bearer good-token":
            return self._send(401, "unauthorized")
        if url.path == "/edges":
            return self._send(200, json.dumps(EDGES), "application/json")
        parts = url.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "edges" and parts[2] == "kubeconfig" and parts[1] in KC_ID:
            kc = KC_ID[parts[1]]
            if FakeNavify.json_wrapped:
                return self._send(200, json.dumps({"kubeconfig": kc}), "application/json")
            return self._send(200, kc, "application/yaml")
        self._send(404, "not found")

    def _send(self, code, body, ctype="text/plain"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def navify_url(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")  # never send the test's requests to a proxy
    FakeNavify.seen = []
    FakeNavify.json_wrapped = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeNavify)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def _app(tmp_path, url, **kw):
    settings = Settings(kubeconfigs=[], db_path=str(tmp_path / "t.db"), kubeconfig_dir=str(tmp_path / "kc"),
                        request_timeout_seconds=2, navify_api_url=url)
    return TestClient(create_app(settings, start_scheduler=False, **kw))


def test_parsing_helpers():
    assert name_matches("CH-VM-01", ["ch-vm-"]) and name_matches("x-tr-ist-y", ["ch-vm-", "tr-ist-"])
    assert not name_matches("us-vm-01", ["ch-vm-", "tr-ist-"])
    assert edges_from([{"id": 1}, "x"]) == [{"id": 1}]
    assert edges_from({"items": [{"id": 2}]}) == [{"id": 2}]
    with pytest.raises(NavifyError):
        edges_from({"unexpected": True})
    assert kubeconfig_from(TOKEN_KC) == TOKEN_KC
    assert kubeconfig_from(json.dumps({"kubeconfig": TOKEN_KC})) == TOKEN_KC
    assert kubeconfig_from(json.dumps(TOKEN_KC)) == TOKEN_KC
    assert "lab-vm-01" in kubeconfig_from(json.dumps({"apiVersion": "v1", "kind": "Config", "contexts": [{"name": "lab-vm-01"}]}))
    with pytest.raises(NavifyError):
        kubeconfig_from(json.dumps({"message": "building"}))


def test_list_and_add_edges(tmp_path, navify_url):
    with _app(tmp_path, navify_url) as api:
        api.post("/api/navify/token", json={"token": "Bearer good-token"})
        r = api.post("/api/navify/edges", json={})
        assert r.status_code == 200, r.text
        body = r.json()
        assert [(e["name"], e["added"]) for e in body["edges"]] == [("ch-vm-01", False), ("tr-ist-lab-02", False)]
        assert body["pasted_token"] is True and "good-token" not in r.text  # the token never comes back
        assert FakeNavify.seen[-1] == ("/edges", {}, "Bearer good-token")

        first = body["edges"][0]
        r = api.post("/api/navify/add", json={"id": first["id"], "name": first["name"]})
        assert r.status_code == 200, r.text
        assert r.json()["file"] == "ch-vm-01.yaml" and [v["name"] for v in r.json()["vms"]] == ["ch-vm-01"]
        path, query, _ = FakeNavify.seen[-1]
        assert path == f"/edges/{first['id']}/kubeconfig" and query == {"m2m": ["false"], "wait": ["true"]}
        assert (tmp_path / "kc" / "ch-vm-01.yaml").read_text() == KC_ID[first["id"]]

        # JSON-wrapped answers work too; the list now marks the added VM
        FakeNavify.json_wrapped = True
        second = body["edges"][1]
        assert api.post("/api/navify/add", json={"id": second["id"], "name": second["name"]}).status_code == 200
        assert [e["added"] for e in api.post("/api/navify/edges", json={}).json()["edges"]] == [True, True]

        # the same kubeconfig twice is refused, as with any kubeconfig
        again = api.post("/api/navify/add", json={"id": second["id"], "name": second["name"]})
        assert again.status_code == 400 and "already added" in again.json()["detail"]


def test_signs_in_with_kubelogin_by_default(tmp_path, navify_url, monkeypatch):
    """Without a pasted token, the token comes from `kubectl oidc-login get-token` with Navify's issuer and client."""
    from app.execauth import SafeExecProvider

    runs = []

    def fake_run(self):  # stands in for running kubelogin, which would open the browser
        runs.append([self.command, *self.args])
        return {"token": "good-token"}, 4102444800.0

    monkeypatch.setattr(SafeExecProvider, "_run", fake_run)
    SafeExecProvider.clear_cache()
    try:
        with _app(tmp_path, navify_url) as api:
            assert api.post("/api/navify/edges", json={}).status_code == 200
            assert api.post("/api/navify/edges", json={}).status_code == 200
        assert runs == [["kubectl", "oidc-login", "get-token",
                         "--oidc-issuer-url=https://api.eu1-dev.anywhere.navify.com/auth",
                         "--oidc-client-id=edge-k8s-api"]]  # once: the token is reused until it expires
    finally:
        SafeExecProvider.clear_cache()


def test_errors(tmp_path, navify_url):
    with _app(tmp_path, navify_url) as api:
        api.post("/api/navify/token", json={"token": "expired"})
        r = api.post("/api/navify/edges", json={})
        assert r.status_code == 401 and "pasted token" in r.json()["detail"]
        api.post("/api/navify/token", json={"token": "good-token"})
        bad_id = api.post("/api/navify/add", json={"id": "../../etc", "name": "x"})
        assert bad_id.status_code == 400
        unknown = api.post("/api/navify/add", json={"id": "nope", "name": "x"})
        assert unknown.status_code == 404
        assert not (tmp_path / "kc").exists()
    with _app(tmp_path, "http://127.0.0.1:1") as api:  # nothing listens there
        api.post("/api/navify/token", json={"token": "good-token"})
        r = api.post("/api/navify/edges", json={})
        assert r.status_code == 502 and "Could not reach Navify" in r.json()["detail"]


def test_navify_status(tmp_path, navify_url):
    """The Add VMs page asks whether a token is in use: yes or no, never the token, and nothing reaches Navify."""
    with _app(tmp_path, navify_url) as api:
        before = api.get("/api/navify/status").json()
        assert before["pasted_token"] is False and before["available"] is True and before["api_url"] == navify_url
        api.post("/api/navify/token", json={"token": "Bearer good-token"})
        after = api.get("/api/navify/status")
        assert after.json()["pasted_token"] is True and "good-token" not in after.text
        api.post("/api/navify/token", json={"token": None})
        assert api.get("/api/navify/status").json()["pasted_token"] is False
    with _app(tmp_path, navify_url, demo=True) as api:
        assert api.get("/api/navify/status").json()["available"] is False
    assert FakeNavify.seen == []


def test_navify_is_guarded(tmp_path, navify_url):
    with _app(tmp_path, navify_url) as api:
        evil = api.post("/api/navify/edges", json={}, headers={"Origin": "https://evil.example"})
        assert evil.status_code == 403
    with _app(tmp_path, navify_url, demo=True) as api:
        assert api.post("/api/navify/edges", json={}).status_code == 409
    assert FakeNavify.seen == []  # nothing reached Navify
