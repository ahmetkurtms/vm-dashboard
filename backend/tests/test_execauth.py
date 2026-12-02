"""Exec login plugins (kubectl oidc-login etc.), using a small Python script as a fake plugin."""

import os
import sys
import textwrap

import pytest

from app import execauth
from app.clusters import AuthPluginError, discover_clusters
from app.config import Settings
from app.kubeconfigs import inspect_kubeconfig

FAKE_PLUGIN = textwrap.dedent('''
    import json, os, pathlib, sys, time
    mode, counter = sys.argv[1], pathlib.Path(sys.argv[2])
    counter.write_text(str(int(counter.read_text()) + 1) if counter.exists() else "1")
    assert json.loads(os.environ["KUBERNETES_EXEC_INFO"])["spec"]["interactive"] is False
    if mode == "fail":
        print('error: unknown command "oidc-login" for "kubectl"', file=sys.stderr)
        sys.exit(1)
    if mode == "slow":
        time.sleep(15)
    if mode == "garbage":
        print("hello")
        sys.exit(0)
    print(json.dumps({"apiVersion": "client.authentication.k8s.io/v1beta1", "kind": "ExecCredential",
                      "status": {"token": "tok-123", "expirationTimestamp": "2099-01-01T00:00:00Z"}}))
''')


def kubeconfig(command: str, args: list[str], contexts=("vm-a",)) -> str:
    ctx = "\n".join(f"- name: {c}\n  context: {{cluster: c, user: u}}" for c in contexts)
    arg_list = ", ".join(f'"{a}"' for a in args)
    return (
        "apiVersion: v1\nkind: Config\n"
        'clusters:\n- name: c\n  cluster: {server: "https://127.0.0.1:1"}\n'
        f'users:\n- name: u\n  user:\n    exec:\n      apiVersion: client.authentication.k8s.io/v1beta1\n'
        f'      command: "{command}"\n      args: [{arg_list}]\n'
        f"contexts:\n{ctx}\n"
    ).replace("\\", "/")


@pytest.fixture(autouse=True)
def fresh_cache():
    execauth.install()
    execauth.SafeExecProvider.clear_cache()
    yield
    execauth.SafeExecProvider.timeout = execauth.DEFAULT_TIMEOUT


def refs_for(tmp_path, mode, contexts=("vm-a",)):
    script = tmp_path / "plugin.py"
    script.write_text(FAKE_PLUGIN)
    kc = tmp_path / "kc"
    kc.mkdir(exist_ok=True)
    counter = tmp_path / "runs.txt"
    (kc / "config.yaml").write_text(kubeconfig(sys.executable, [str(script), mode, str(counter)], contexts))
    return discover_clusters(Settings(kubeconfigs=[str(kc)], kubeconfig_dir=str(tmp_path / "ui"))), counter


def test_token_from_plugin_is_used_and_shared_between_vms(tmp_path):
    refs, counter = refs_for(tmp_path, "ok", contexts=("vm-a", "vm-b", "vm-c"))
    for ref in refs:
        with ref.api_client() as api:
            assert api.configuration.api_key["BearerToken"] == "Bearer tok-123"
    assert counter.read_text() == "1"  # one plugin run (one login) for three VMs


def test_plugin_error_is_shown_even_when_running_in_a_console(tmp_path, monkeypatch):
    class Console:  # what sys.stdout looks like when started from start.bat
        def isatty(self):
            return True

        def write(self, *_):
            pass

        def flush(self):
            pass

    monkeypatch.setattr(sys, "stdout", Console())
    [ref], _ = refs_for(tmp_path, "fail")
    with pytest.raises(AuthPluginError) as e:
        ref.api_client()
    msg = str(e.value)
    assert 'unknown command "oidc-login" for "kubectl"' in msg and "exited with code 1" in msg
    assert "NoneType" not in msg


def test_failure_is_remembered_briefly(tmp_path):
    refs, counter = refs_for(tmp_path, "fail", contexts=("vm-a", "vm-b"))
    for ref in refs:
        with pytest.raises(AuthPluginError):
            ref.api_client()
    assert counter.read_text() == "1"


def test_plugin_timeout(tmp_path):
    [ref], _ = refs_for(tmp_path, "slow")
    execauth.SafeExecProvider.timeout = 1  # after discovery, which installs the configured timeout
    with pytest.raises(AuthPluginError, match="did not finish within 1 s"):
        ref.api_client()


def test_plugin_garbage_output(tmp_path):
    [ref], _ = refs_for(tmp_path, "garbage")
    with pytest.raises(AuthPluginError, match="did not print an ExecCredential"):
        ref.api_client()


def test_missing_kubectl_plugin_is_named(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "kubectl.cmd").write_text("@echo off\r\nexit /b 1\r\n")
    fake = bin_dir / "kubectl"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))

    kc = tmp_path / "kc"
    kc.mkdir()
    content = kubeconfig("kubectl", ["oidc-login", "get-token", "--oidc-issuer-url=https://sso"])
    (kc / "config.yaml").write_text(content)
    [ref] = discover_clusters(Settings(kubeconfigs=[str(kc)], kubeconfig_dir=str(tmp_path / "ui")))
    assert (ref.exec_command, ref.exec_plugin) == ("kubectl", "oidc-login")
    with pytest.raises(AuthPluginError) as e:
        ref.api_client()
    assert "kubectl-oidc_login" in str(e.value) and "kubelogin" in str(e.value)

    # the Add VM preview warns about it too, before anything is saved
    check = inspect_kubeconfig(content)
    assert any("kubectl plugin 'oidc-login'" in w for w in check.warnings)


def test_kubectl_plugin_detection():
    assert execauth.kubectl_plugin("kubectl", ["oidc-login", "get-token"]) == "oidc-login"
    assert execauth.kubectl_plugin("C:/tools/kubectl.exe", ["oidc-login"]) == "oidc-login"
    assert execauth.kubectl_plugin("kubectl", ["--help"]) is None
    assert execauth.kubectl_plugin("kubelogin", ["get-token"]) is None
    assert execauth.plugin_binary("oidc-login") == "kubectl-oidc_login"
    assert os.path.basename(sys.executable)  # sanity: the fake plugin runs with this Python
