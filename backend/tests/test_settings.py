"""Settings page: config.yaml is updated in place (comments kept) and changes apply without a restart."""

import yaml
from fastapi.testclient import TestClient

from app.config import Settings, load_settings, save_config_values
from app.main import create_app

from .test_api import KUBECONFIG

EXAMPLE = """# How often the health check runs.
interval_minutes: 15

# Namespaces to hide completely.
exclude_namespaces: []
  # - kube-system

# Optional friendlier names.
display_names: {}
"""


def test_save_config_values_keeps_comments(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(EXAMPLE, encoding="utf-8")
    save_config_values(cfg, {"interval_minutes": 5, "exclude_namespaces": ["kube-system", "monitoring"],
                             "history_days": 3})
    text = cfg.read_text(encoding="utf-8")
    assert "# How often the health check runs." in text
    assert "# Optional friendlier names." in text
    assert "  # - kube-system" not in text  # the old block under the key is replaced
    data = yaml.safe_load(text)
    assert data == {"interval_minutes": 5, "exclude_namespaces": ["kube-system", "monitoring"],
                    "display_names": {}, "history_days": 3}


def test_save_config_values_creates_the_file(tmp_path):
    cfg = tmp_path / "new" / "config.yaml"
    save_config_values(cfg, {"usage_warning_percent": 85})
    assert load_settings(cfg).usage_warning_percent == 85


def test_settings_api_applies_and_saves(tmp_path):
    kc = tmp_path / "kubeconfigs"
    kc.mkdir()
    (kc / "a.yaml").write_text(KUBECONFIG)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(EXAMPLE, encoding="utf-8")
    settings = Settings(kubeconfigs=[str(kc)], db_path=str(tmp_path / "t.db"), kubeconfig_dir=str(tmp_path / "ui"),
                        display_names={"dead-vm": "Old name"})
    with TestClient(create_app(settings, start_scheduler=False, config_path=str(cfg))) as api:
        view = api.get("/api/settings").json()
        assert view["values"]["interval_minutes"] == 15 and view["can_save"] is True
        assert {c["id"]: c["display_name"] for c in view["clusters"]} == {"dead-vm": "Old name", "dead-vm-2": ""}

        res = api.put("/api/settings", json={
            "interval_minutes": 5,
            "exclude_namespaces": [" kube-system ", "kube-system"],
            "display_names": {"dead-vm": "", "dead-vm-2": "Second VM"},
        })
        assert res.status_code == 200 and res.json()["saved"] is True
        assert api.get("/api/overview").json()["interval_minutes"] == 5
        names = {v["key"]: v["name"] for v in api.get("/api/overview").json()["vms"]}
        assert names == {"dead-vm/_": "dead-vm", "dead-vm-2/_": "Second VM"}

        saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
        assert saved["interval_minutes"] == 5
        assert saved["exclude_namespaces"] == ["kube-system"]
        assert saved["display_names"] == {"dead-vm-2": "Second VM"}

        # out of range, unknown field, unknown VM, not JSON
        assert api.put("/api/settings", json={"interval_minutes": 0}).status_code == 422
        assert api.put("/api/settings", json={"kubeconfigs": ["C:/x"]}).status_code == 422
        assert api.put("/api/settings", json={"display_names": {"nope": "x"}}).status_code == 400
        assert api.put("/api/settings", content="interval_minutes=1",
                       headers={"content-type": "application/x-www-form-urlencoded"}).status_code in (415, 422)


def test_demo_settings_apply_but_are_not_saved(tmp_path):
    cfg = tmp_path / "config.yaml"
    settings = Settings(kubeconfigs=[], db_path=str(tmp_path / "x.db"))
    with TestClient(create_app(settings, start_scheduler=False, demo=True, config_path=str(cfg))) as api:
        assert api.get("/api/settings").json()["can_save"] is False
        res = api.put("/api/settings", json={"usage_warning_percent": 80})
        assert res.status_code == 200 and res.json()["saved"] is False
        assert res.json()["values"]["usage_warning_percent"] == 80
    assert not cfg.exists()
