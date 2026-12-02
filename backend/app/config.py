"""Loads config.yaml (or sensible defaults when it does not exist)."""

from __future__ import annotations

import os
from pathlib import Path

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


def load_settings(path: str | os.PathLike | None = None) -> Settings:
    path = Path(path or os.environ.get("VMDASH_CONFIG") or DEFAULT_CONFIG_PATH)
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
