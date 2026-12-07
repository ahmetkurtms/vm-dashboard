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
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field

from .execauth import kubectl_plugin, plugin_binary

MAX_BYTES = 1024 * 1024
NAMES_FILE = ".vm-names.json"  # display names given in the UI, keyed by context name
# When each kubeconfig was fetched (pulled from Navify, uploaded or pasted) and the Navify edge it comes from,
# keyed by file name. Navify kubeconfigs only work for a while, so the app renews them (see renewal.py).
SOURCES_FILE = ".kubeconfig-sources.json"
_sources_lock = threading.Lock()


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


def content_digest(text: str) -> str:
    """A fingerprint of a kubeconfig's text (line endings and surrounding blank space aside)."""
    return hashlib.sha256(text.replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()


def same_content(a: str, b: str) -> bool:
    """True when two kubeconfigs are the same text (line endings and surrounding blank space aside)."""
    return content_digest(a) == content_digest(b)


# ---- what a Navify kubeconfig says about itself

UUID_RE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
# The comment Navify ends each kubeconfig with, e.g.
# "# Temporary access to cluster ch-vm-autocu-6932(f893a706-...). Will expire in 16.0 hours at 2026-12-02T23:26:57Z"
NAVIFY_NOTE_RE = re.compile(
    r"#\s*Temporary access to cluster\s+(?P<name>[^\s(]*)\s*\((?P<id>[A-Za-z0-9._-]{1,128})\)\.?"
    r"(?:\s*Will expire in [\d.]+ hours? at (?P<at>\S+?))?\.?\s*$", re.IGNORECASE | re.MULTILINE)


class NavifyFacts(BaseModel):
    edge_id: Optional[str] = None  # the Navify edge (VM) it gives access to
    edge_name: Optional[str] = None  # e.g. ch-vm-autocu-6932
    expires_at: Optional[str] = None  # when it stops working (ISO, UTC), as Navify wrote it


def parse_time(value: object) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def navify_facts(content: str) -> NavifyFacts:
    """The edge id, edge name and expiry of a kubeconfig built by Navify. From Navify's closing comment; else the
    edge id is the one id (UUID) in the cluster names and server addresses, e.g.
    server: https://rt-edge.eu1-dev.anywhere.navify.com/f893a706-1182-4854-97b0-78f2043052c5."""
    facts = NavifyFacts()
    note = NAVIFY_NOTE_RE.search(content or "")
    if note:
        facts.edge_id, facts.edge_name = note["id"], note["name"] or None
        expires = parse_time(note["at"]) if note["at"] else None
        facts.expires_at = expires.astimezone(timezone.utc).isoformat(timespec="seconds") if expires else None
    if not facts.edge_id:
        try:
            doc = yaml.safe_load(content or "")
        except yaml.YAMLError:
            doc = None
        ids: set[str] = set()
        for c in (doc.get("clusters") or []) if isinstance(doc, dict) else []:
            if isinstance(c, dict):
                server = (c.get("cluster") or {}).get("server") if isinstance(c.get("cluster"), dict) else None
                ids.update(i.lower() for i in UUID_RE.findall(f"{c.get('name') or ''} {server or ''}"))
        if len(ids) == 1:
            facts.edge_id = ids.pop()
    return facts


def existing_file_with_content(kube_dir: Path, content: str) -> Optional[Path]:
    if not kube_dir.is_dir():
        return None
    want = content_digest(content)
    for f in kube_dir.iterdir():
        if f.is_file() and not f.name.startswith(".") and f.stat().st_size <= MAX_BYTES:
            try:
                if content_digest(f.read_text(encoding="utf-8")) == want:
                    return f
            except (OSError, UnicodeDecodeError):
                continue
    return None


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.").lower()[:60] or "vm"


def save_kubeconfig(kube_dir: Path, content: str, check: KubeconfigCheck, display_name: Optional[str] = None,
                    edge_id: Optional[str] = None) -> Path:
    """Writes the kubeconfig as a new file (never overwrites), records when it was fetched (and from which Navify
    edge, if known) and the display name, if any."""
    kube_dir.mkdir(parents=True, exist_ok=True)
    display_name = (display_name or "").strip() or None
    base = _slug(display_name or check.contexts[0].context)
    path, n = kube_dir / f"{base}.yaml", 2
    while path.exists():
        path, n = kube_dir / f"{base}-{n}.yaml", n + 1
    # 'x' mode: fail rather than overwrite if something appears in between
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(content.replace("\r\n", "\n"))
    _owner_only(path)
    record_source(kube_dir, path.name, content, edge_id=edge_id)
    if display_name and len(check.contexts) == 1:
        names = load_names(kube_dir)
        names[check.contexts[0].context] = display_name
        (kube_dir / NAMES_FILE).write_text(json.dumps(names, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def replace_kubeconfig(kube_dir: Path, path: Path, content: str, check: KubeconfigCheck, edge_id: str) -> None:
    """Overwrites a kubeconfig with a renewed one (atomically) and records the new fetch time.
    A display name given in the UI follows the VM if the renewed file names its one context differently."""
    old_contexts: list[str] = []
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        old_contexts = [c["name"] for c in doc.get("contexts") or [] if isinstance(c, dict) and c.get("name")]
    except (OSError, yaml.YAMLError, UnicodeDecodeError, AttributeError):
        pass
    tmp = path.with_name(f".{path.name}.renew")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content.replace("\r\n", "\n"))
    _owner_only(tmp)
    os.replace(tmp, path)
    record_source(kube_dir, path.name, content, edge_id=edge_id)
    new_contexts = [c.context for c in check.contexts]
    if len(old_contexts) == 1 and len(new_contexts) == 1 and old_contexts != new_contexts:
        names = load_names(kube_dir)
        if old_contexts[0] in names and new_contexts[0] not in names:
            names[new_contexts[0]] = names.pop(old_contexts[0])
            (kube_dir / NAMES_FILE).write_text(json.dumps(names, indent=2, ensure_ascii=False), encoding="utf-8")


def _owner_only(path: Path) -> None:
    try:
        os.chmod(path, 0o600)  # credentials: owner only (no effect on Windows ACLs, harmless)
    except OSError:
        pass


# ---- when each kubeconfig was fetched, and from which Navify edge

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_sources(kube_dir: Path) -> dict[str, dict]:
    """file name -> {"fetched_at", "edge_id", "edge_name", "expires_at"} (the last three when known)."""
    try:
        data = json.loads((kube_dir / SOURCES_FILE).read_text(encoding="utf-8"))
        return {str(k): v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_sources(kube_dir: Path, sources: dict[str, dict]) -> None:
    tmp = kube_dir / f"{SOURCES_FILE}.tmp"
    tmp.write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, kube_dir / SOURCES_FILE)


def record_source(kube_dir: Path, file_name: str, content: str, edge_id: Optional[str] = None) -> None:
    """Stamps the file as fetched now, with the edge id, edge name and expiry the kubeconfig itself gives (the edge
    id passed in wins: it is the one the file was downloaded with)."""
    facts = navify_facts(content)
    entry = {"fetched_at": now_iso(), "edge_id": edge_id or facts.edge_id, "edge_name": facts.edge_name,
             "expires_at": facts.expires_at}
    with _sources_lock:
        sources = load_sources(kube_dir)
        sources[file_name] = {k: v for k, v in entry.items() if v}
        _write_sources(kube_dir, sources)


def forget_source(kube_dir: Path, file_name: str) -> None:
    with _sources_lock:
        sources = load_sources(kube_dir)
        if sources.pop(file_name, None) is not None:
            _write_sources(kube_dir, sources)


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
