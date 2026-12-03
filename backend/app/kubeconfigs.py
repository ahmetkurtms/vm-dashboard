"""Adding kubeconfigs from the UI: inspect (never executes anything), then save into the app's folder.

Kubeconfigs hold credentials, and an `exec:` entry runs a program to log in. So inspection only reads
the YAML; the program runs later, at the first check, exactly as it would from kubectl.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field

from .execauth import kubectl_plugin, plugin_binary

MAX_BYTES = 1024 * 1024
NAMES_FILE = ".vm-names.json"  # display names given in the UI, keyed by context name


class ContextInfo(BaseModel):
    context: str
    cluster: Optional[str] = None
    server: Optional[str] = None
    user: Optional[str] = None
    auth: str = "none"  # what the user entry logs in with (never the secret itself)
    namespace: Optional[str] = None


class KubeconfigCheck(BaseModel):
    ok: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    contexts: list[ContextInfo] = Field(default_factory=list)
    exec_commands: list[str] = Field(default_factory=list)


def _auth_kind(user: dict) -> tuple[str, Optional[str]]:
    """Describes how a kubeconfig user logs in, and the program it runs (if any). Never returns secrets."""
    if not isinstance(user, dict):
        return "none", None
    if user.get("exec"):
        ex = user["exec"] or {}
        cmd = ex.get("command") or "?"
        args = [str(a) for a in (ex.get("args") or []) if not str(a).startswith("-")][:2]
        return f"runs: {' '.join([cmd, *args])}", cmd
    if user.get("auth-provider"):
        return f"auth-provider: {(user['auth-provider'] or {}).get('name', '?')}", None
    if user.get("token") or user.get("tokenFile"):
        return "token", None
    if user.get("client-certificate-data") or user.get("client-certificate"):
        return "client certificate", None
    if user.get("username"):
        return "username/password", None
    return "none", None


def _by_name(items) -> dict[str, dict]:
    out = {}
    for item in items or []:
        if isinstance(item, dict) and item.get("name"):
            out[item["name"]] = item
    return out


def inspect_kubeconfig(content: str, known_contexts: set[str] | None = None, kube_dir: Path | None = None) -> KubeconfigCheck:
    check = KubeconfigCheck(ok=False)
    if not content or not content.strip():
        check.errors.append("The kubeconfig is empty.")
        return check
    if len(content.encode("utf-8")) > MAX_BYTES:
        check.errors.append("The kubeconfig is larger than 1 MB, which is not a normal kubeconfig.")
        return check
    try:
        doc = yaml.safe_load(content)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        check.errors.append(f"This is not valid YAML{where}. Check that the whole file was copied.")
        return check
    if not isinstance(doc, dict):
        check.errors.append("This does not look like a kubeconfig (expected 'clusters', 'users' and 'contexts').")
        return check
    if doc.get("kind") not in (None, "Config"):
        check.errors.append(f"This is a Kubernetes '{doc.get('kind')}', not a kubeconfig (kind: Config).")
        return check

    clusters, users = _by_name(doc.get("clusters")), _by_name(doc.get("users"))
    contexts = [c for c in doc.get("contexts") or [] if isinstance(c, dict)]
    if not contexts:
        check.errors.append("The kubeconfig has no contexts, so there is nothing to connect to.")
        return check

    plugins: list[str] = []
    for ctx in contexts:
        name = ctx.get("name")
        body = ctx.get("context") or {}
        if not name:
            check.errors.append("A context has no name.")
            continue
        cluster_name, user_name = body.get("cluster"), body.get("user")
        cluster = (clusters.get(cluster_name) or {}).get("cluster") or {}
        user = (users.get(user_name) or {}).get("user") or {}
        if cluster_name not in clusters:
            check.errors.append(f"Context '{name}' points to cluster '{cluster_name}', which is not in the file.")
        elif not cluster.get("server"):
            check.errors.append(f"Cluster '{cluster_name}' has no server address.")
        if user_name and user_name not in users:
            check.errors.append(f"Context '{name}' points to user '{user_name}', which is not in the file.")
        auth, cmd = _auth_kind(user)
        plugin = kubectl_plugin(cmd, ((user.get('exec') or {}).get('args') or [])) if cmd else None
        if plugin and plugin not in plugins:
            plugins.append(plugin)
        if cmd and cmd not in check.exec_commands:
            check.exec_commands.append(cmd)
        if cluster.get("insecure-skip-tls-verify"):
            check.warnings.append(f"Cluster '{cluster_name}' skips TLS certificate checks (insecure-skip-tls-verify).")
        if known_contexts and name in known_contexts:
            check.warnings.append(f"A VM with context '{name}' is already on the dashboard; this adds a second one.")
        check.contexts.append(ContextInfo(
            context=name, cluster=cluster_name, server=cluster.get("server"), user=user_name, auth=auth,
            namespace=body.get("namespace"),
        ))

    for plugin in plugins:
        if shutil.which("kubectl") and not shutil.which(plugin_binary(plugin)):
            check.warnings.append(
                f"It logs in with the kubectl plugin '{plugin}', which is not installed on this computer "
                f"('{plugin_binary(plugin)}' not found on PATH). The VM will show 'Auth plugin problem' until it is."
            )
    for cmd in check.exec_commands:
        if not shutil.which(cmd):
            check.warnings.append(
                f"It logs in by running '{cmd}', which is not installed on this computer (or not on PATH). "
                "The VM will show 'Auth plugin problem' until it is."
            )

    if kube_dir is not None:
        existing = existing_file_with_content(kube_dir, content)
        if existing:
            check.errors.append(f"This kubeconfig is already added (kubeconfigs/{existing.name}).")

    check.ok = not check.errors
    return check


def _digest(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()


def existing_file_with_content(kube_dir: Path, content: str) -> Optional[Path]:
    if not kube_dir.is_dir():
        return None
    want = _digest(content)
    for f in kube_dir.iterdir():
        if f.is_file() and not f.name.startswith(".") and f.stat().st_size <= MAX_BYTES:
            try:
                if _digest(f.read_text(encoding="utf-8")) == want:
                    return f
            except (OSError, UnicodeDecodeError):
                continue
    return None


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.").lower()[:60] or "vm"


def save_kubeconfig(kube_dir: Path, content: str, check: KubeconfigCheck, display_name: Optional[str] = None) -> Path:
    """Writes the kubeconfig as a new file (never overwrites) and records the display name, if any."""
    kube_dir.mkdir(parents=True, exist_ok=True)
    display_name = (display_name or "").strip() or None
    base = _slug(display_name or check.contexts[0].context)
    path, n = kube_dir / f"{base}.yaml", 2
    while path.exists():
        path, n = kube_dir / f"{base}-{n}.yaml", n + 1
    # 'x' mode: fail rather than overwrite if something appears in between
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(content.replace("\r\n", "\n"))
    try:
        os.chmod(path, 0o600)  # credentials: owner only (no effect on Windows ACLs, harmless)
    except OSError:
        pass
    if display_name and len(check.contexts) == 1:
        names = load_names(kube_dir)
        names[check.contexts[0].context] = display_name
        (kube_dir / NAMES_FILE).write_text(json.dumps(names, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def forget_names(kube_dir: Path, contexts: set[str]) -> None:
    """Drops the display names given in the UI to these contexts."""
    names = load_names(kube_dir)
    kept = {k: v for k, v in names.items() if k not in contexts}
    if kept != names:
        (kube_dir / NAMES_FILE).write_text(json.dumps(kept, indent=2, ensure_ascii=False), encoding="utf-8")


def load_names(kube_dir: Path) -> dict[str, str]:
    try:
        data = json.loads((kube_dir / NAMES_FILE).read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
