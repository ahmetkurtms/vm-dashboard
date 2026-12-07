"""Loads config.yaml (or sensible defaults when it does not exist)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config.yaml"
DATA_DIR = REPO_ROOT / "data"
KUBECONFIG_DIR = REPO_ROOT / "kubeconfigs"  # drop kubeconfig files here (gitignored)
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"


class Settings(BaseModel):
    interval_minutes: float = Field(15, gt=0)
    history_days: float = Field(7, gt=0)
    request_timeout_seconds: float = Field(10, gt=0)
    kubeconfigs: list[str] = Field(default_factory=list)
    exclude_namespaces: list[str] = Field(default_factory=list)
    display_names: dict[str, str] = Field(default_factory=dict)
    pending_grace_minutes: float = 5
    usage_warning_percent: float = 90
    # An unhealthy service in these namespaces (the project's own) makes a VM Unhealthy; an unhealthy service anywhere
    # else only makes it Warning. Everything else that makes a VM Unhealthy (node down, too many evicted pods) does so
    # in every namespace. Empty: every namespace counts.
    critical_namespaces: list[str] = Field(default_factory=lambda: ["team-autocu"])
    # A VM with this many evicted pods or more is Unhealthy (fewer only show as an issue).
    evicted_unhealthy_count: int = Field(10, ge=1)
    # The VM page can delete pods, as OpenLens can: finished ones (evicted, succeeded or failed, per service or the
    # whole VM), one chosen pod, or every pod of a namespace (running ones too). The only change the dashboard ever makes on a cluster; turn it off for a strictly read-only dashboard.
    # (Named when only evicted pods could be deleted; the name stays so existing config.yaml files keep working.)
    allow_deleting_evicted_pods: bool = True
    # Folders added to PATH so kubeconfig exec auth plugins (kubectl + kubelogin, aws, gke-gcloud-auth-plugin...)
    # can be found when they are not already on PATH.
    extra_path: list[str] = Field(default_factory=list)
    # How long a login plugin may take (e.g. while you finish a browser login).
    auth_plugin_timeout_seconds: float = Field(120, gt=0)
    db_path: str = str(DATA_DIR / "dashboard.db")
    # Where kubeconfigs added from the UI are saved. Always scanned, even if not listed in `kubeconfigs`.
    kubeconfig_dir: str = str(KUBECONFIG_DIR)
    max_parallel_clusters: int = 8
    # Advice shown for each kind of problem. The team edits this file; changes apply without a restart.
    recommendations_file: str = str(REPO_ROOT / "recommendations.yaml")
    # Adding VMs from Navify (+ Add VM > From Navify): the API, its login, and which edges are listed.
    navify_api_url: str = "https://api.eu1-dev.anywhere.navify.com"
    navify_oidc_issuer_url: str = "https://api.eu1-dev.anywhere.navify.com/auth"
    navify_oidc_client_id: str = "edge-k8s-api"
    navify_name_filters: list[str] = Field(default_factory=lambda: ["ch-vm-", "tr-ist-"])
    # Navify builds a kubeconfig on request, which takes a while.
    navify_timeout_seconds: float = Field(600, gt=0)
    # How long a kubeconfig works when it does not say when it expires (Navify's do). The app renews every kubeconfig
    # in its kubeconfigs/ folder from Navify (by the edge id in it) when it expires: at start-up and while it runs.
    kubeconfig_lifetime_hours: float = Field(16, gt=0)
    # Start renewing this long before a kubeconfig expires (0: once it has expired).
    kubeconfig_renew_early_minutes: float = Field(0, ge=0)
    # The namespace the VM page's service list shows first (the project's). VMs without it show all namespaces.
    default_namespace: str = "team-autocu"
    # Versions shown at the top of each VM page: label -> name of the service whose version it is.
    key_versions: dict[str, str] = Field(default_factory=lambda: {
        "Software Version": "automation-system-management",
        "Language Pack Version": "static-content-server",
    })


def default_kubeconfig_sources() -> list[str]:
    """The app's own kubeconfigs/ folder, then $KUBECONFIG, then ~/.kube/config (whichever exist)."""
    candidates: list[Path] = [KUBECONFIG_DIR]
    kube_env = os.environ.get("KUBECONFIG")
    if kube_env:
        candidates.extend(Path(p) for p in kube_env.split(os.pathsep) if p)
    candidates.append(Path.home() / ".kube" / "config")
    return [str(p) for p in candidates if p.exists()]


def apply_extra_path(settings: Settings) -> None:
    """Prepend extra_path to PATH so kubeconfig exec auth plugins can be found."""
    current = os.environ.get("PATH", "").split(os.pathsep)
    wanted = [os.path.expandvars(os.path.expanduser(p)) for p in settings.extra_path]
    add = [p for p in wanted if p and p not in current]
    if add:
        os.environ["PATH"] = os.pathsep.join(add + current)


def config_file_path(path: str | os.PathLike | None = None) -> Path:
    """The config.yaml in use: --config, else $VMDASH_CONFIG, else the repo root's config.yaml."""
    return Path(path or os.environ.get("VMDASH_CONFIG") or DEFAULT_CONFIG_PATH)


def load_settings(path: str | os.PathLike | None = None) -> Settings:
    path = config_file_path(path)
    raw: dict = {}
    if path.exists():
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    # YAML turns an empty list/map written as `key:` into None.
    raw = {k: v for k, v in raw.items() if v is not None}
    settings = Settings(**raw)
    if not settings.kubeconfigs:
        settings.kubeconfigs = default_kubeconfig_sources()
    settings.kubeconfigs = [os.path.expandvars(os.path.expanduser(p)) for p in settings.kubeconfigs]
    settings.kubeconfig_dir = os.path.expandvars(os.path.expanduser(settings.kubeconfig_dir))
    rec = Path(os.path.expandvars(os.path.expanduser(settings.recommendations_file)))
    settings.recommendations_file = str(rec if rec.is_absolute() else REPO_ROOT / rec)
    apply_extra_path(settings)
    return settings


NEW_CONFIG_HEADER = "# VM Dashboard settings. Changed from the Settings page; see config.example.yaml for every option.\n"


def save_config_values(path: Path, updates: dict[str, Any]) -> None:
    """Writes the given top-level keys into config.yaml and keeps everything else, comments included.

    A key's block (its line plus the indented / list lines under it) is replaced in place; keys that
    are not in the file yet are added at the end. The file is replaced atomically.
    """
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else NEW_CONFIG_HEADER.splitlines()
    for key, value in updates.items():
        block = yaml.safe_dump({key: value}, default_flow_style=False, sort_keys=False, allow_unicode=True)
        new = block.rstrip("\n").splitlines()
        start = next((i for i, line in enumerate(lines) if re.match(rf"^{re.escape(key)}\s*:", line)), None)
        if start is None:
            if lines and lines[-1].strip():
                lines.append("")
            lines.extend(new)
            continue
        end = start + 1
        while end < len(lines) and lines[end][:1] in (" ", "\t", "-"):
            end += 1
        lines[start:end] = new
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)
