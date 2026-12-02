"""Finds clusters: every context in every kubeconfig file becomes one cluster."""

from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

import yaml
from kubernetes import client, config as k8s_config

from . import execauth
from .config import Settings
from .kubeconfigs import load_names

log = logging.getLogger(__name__)


class AuthPluginError(Exception):
    """The kubeconfig's exec auth plugin (e.g. `kubectl oidc-login`) is missing or failed."""


@contextmanager
def _capture_errors() -> Iterator[list[str]]:
    """The kubernetes client only *logs* exec-plugin failures (then gets a 401). Capture them for this thread."""
    messages: list[str] = []
    thread = threading.get_ident()

    class _Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.thread == thread and record.levelno >= logging.ERROR:
                messages.append(record.getMessage())

    handler = _Handler()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield messages
    finally:
        root.removeHandler(handler)


@dataclass(frozen=True)
class ClusterRef:
    id: str  # URL-safe, stable
    name: str  # display name
    kubeconfig: str
    context: str
    exec_command: Optional[str] = None  # auth plugin the context's user runs, if any
    exec_plugin: Optional[str] = None  # kubectl plugin that command needs, e.g. "oidc-login"
    server: Optional[str] = None  # API server URL, for advice when the VM is unreachable

    def api_client(self) -> client.ApiClient:
        """A fresh client per check. Exec logins go through execauth.SafeExecProvider (shared, cached)."""
        if self.exec_command and not shutil.which(self.exec_command):
            raise AuthPluginError(
                f"Auth plugin '{self.exec_command}' not found on PATH. Install it, or add its folder to "
                f"extra_path in config.yaml."
            )
        if self.exec_plugin and not shutil.which(execauth.plugin_binary(self.exec_plugin)):
            raise AuthPluginError(
                f"kubectl plugin '{self.exec_plugin}' is not installed: '{execauth.plugin_binary(self.exec_plugin)}' "
                f"was not found on PATH. {plugin_install_hint(self.exec_plugin)}"
            )
        cfg = client.Configuration()
        with _capture_errors() as errors:
            k8s_config.load_kube_config(config_file=self.kubeconfig, context=self.context, client_configuration=cfg)
        if self.exec_command and errors:
            raise AuthPluginError(f"Auth plugin '{self.exec_command}' failed: {errors[-1].strip()}")
        cfg.retries = 1  # fail fast on an unreachable VM instead of urllib3's 3 retries
        return client.ApiClient(cfg)


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-").lower() or "cluster"


SKIP_SUFFIXES = {".md", ".txt"}  # notes that live next to kubeconfigs


def _iter_files(source: str) -> list[Path]:
    p = Path(source)
    if p.is_dir():
        return sorted(
            f for f in p.iterdir()
            if f.is_file() and not f.name.startswith(".") and f.suffix.lower() not in SKIP_SUFFIXES
        )
    if p.is_file():
        return [p]
    log.warning("kubeconfig source not found: %s", source)
    return []


def plugin_install_hint(plugin: str) -> str:
    if plugin == "oidc-login":
        if sys.platform == "darwin":
            return "Install kubelogin: `brew install kubelogin`, or `kubectl krew install oidc-login`."
        exe = ".exe" if sys.platform == "win32" else ""
        return ("Install kubelogin: `kubectl krew install oidc-login`, or download it from "
                f"https://github.com/int128/kubelogin/releases and save it on PATH as kubectl-oidc_login{exe}.")
    return "Install it, or add its folder to extra_path in config.yaml."


def _exec_info(doc: dict, ctx: dict) -> tuple[Optional[str], Optional[str]]:
    """(command, kubectl plugin) that the context's user runs to log in."""
    user_name = (ctx.get("context") or {}).get("user")
    for u in doc.get("users") or []:
        if (u or {}).get("name") == user_name:
            ex = ((u.get("user") or {}).get("exec")) or {}
            cmd = ex.get("command")
            return cmd, execauth.kubectl_plugin(cmd, ex.get("args") or [])
    return None, None


def _server(doc: dict, ctx: dict) -> Optional[str]:
    cluster_name = (ctx.get("context") or {}).get("cluster")
    for c in doc.get("clusters") or []:
        if (c or {}).get("name") == cluster_name:
            return ((c.get("cluster") or {}).get("server")) or None
    return None


def discover_clusters(settings: Settings) -> list[ClusterRef]:
    execauth.install(settings.auth_plugin_timeout_seconds)
    found: list[tuple[Path, str, tuple[Optional[str], Optional[str]], Optional[str]]] = []  # (file, context, (command, plugin), server)
    seen_files: set[str] = set()
    ui_names = load_names(Path(settings.kubeconfig_dir))
    for source in [*settings.kubeconfigs, settings.kubeconfig_dir]:  # the app's own folder is always included
        if source == settings.kubeconfig_dir and not Path(source).is_dir():
            continue
        for f in _iter_files(source):
            key = os.path.normcase(str(f.resolve()))
            if key in seen_files:
                continue
            seen_files.add(key)
            try:
                doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError, UnicodeDecodeError) as e:
                log.warning("skipping %s: not a readable kubeconfig (%s)", f, e)
                continue
            if not isinstance(doc, dict) or not doc.get("contexts"):
                continue
            for ctx in doc["contexts"]:
                ctx_name = (ctx or {}).get("name")
                if ctx_name:
                    found.append((f, ctx_name, _exec_info(doc, ctx), _server(doc, ctx)))

    # Ids are the context name; if two files share a context name, add the file stem.
    ctx_counts: dict[str, int] = {}
    for _, ctx, _, _ in found:
        ctx_counts[ctx] = ctx_counts.get(ctx, 0) + 1

    refs: list[ClusterRef] = []
    used_ids: set[str] = set()
    for f, ctx, (exec_cmd, exec_plugin), server in found:
        base = _slug(ctx) if ctx_counts[ctx] == 1 else _slug(f"{f.stem[:12]}-{ctx}")
        cid, n = base, 2
        while cid in used_ids:
            cid, n = f"{base}-{n}", n + 1
        used_ids.add(cid)
        display = settings.display_names.get(cid) or settings.display_names.get(ctx) or ui_names.get(ctx)
        if not display:
            display = ctx if ctx_counts[ctx] == 1 else f"{ctx} ({f.name[:12]})"
        refs.append(ClusterRef(id=cid, name=display, kubeconfig=str(f), context=ctx,
                               exec_command=exec_cmd, exec_plugin=exec_plugin, server=server))
    return refs
