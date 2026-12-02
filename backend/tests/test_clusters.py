from app.clusters import discover_clusters
from app.collector import collect_cluster
from app.config import Settings

EXEC_KUBECONFIG = """
apiVersion: v1
kind: Config
clusters:
- name: c
  cluster: {server: "https://127.0.0.1:1"}
users:
- name: oidc
  user:
    exec:
      apiVersion: client.authentication.k8s.io/v1beta1
      command: vmdash-test-plugin-that-does-not-exist
      args: [oidc-login, get-token]
contexts:
- name: shared-name
  context: {cluster: c, user: oidc}
current-context: shared-name
"""


def test_missing_exec_plugin_is_reported_clearly(tmp_path):
    (tmp_path / "a.yaml").write_text(EXEC_KUBECONFIG)
    settings = Settings(kubeconfigs=[str(tmp_path)], kubeconfig_dir=str(tmp_path / "ui"))
    [ref] = discover_clusters(settings)
    assert ref.exec_command == "vmdash-test-plugin-that-does-not-exist"

    snap = collect_cluster(ref, settings)
    assert snap.status == "unreachable"
    assert snap.reason == "Auth plugin problem"
    assert "not found on PATH" in snap.error and "extra_path" in snap.error


def test_duplicate_context_names_get_unique_ids(tmp_path):
    (tmp_path / "vm1.yaml").write_text(EXEC_KUBECONFIG)
    (tmp_path / "vm2.yaml").write_text(EXEC_KUBECONFIG)
    refs = discover_clusters(Settings(kubeconfigs=[str(tmp_path)], kubeconfig_dir=str(tmp_path / "ui"), display_names={"vm2-shared-name": "VM 2"}))
    assert [r.id for r in refs] == ["vm1-shared-name", "vm2-shared-name"]
    assert [r.name for r in refs] == ["shared-name (vm1.yaml)", "VM 2"]
