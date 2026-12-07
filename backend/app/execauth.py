"""Runs kubeconfig `exec:` login plugins (e.g. `kubectl oidc-login get-token`) safely.

Replaces the kubernetes client's ExecProvider, which:
  - hides the plugin's error when the app runs in a console window: it sends the plugin's stderr to the
    console and then fails with "'NoneType' object has no attribute 'strip'";
  - has no timeout, so a plugin waiting for a browser login would block every check;
  - runs the plugin again for every VM, so several VMs sharing one login could open several browser logins.

This version captures stderr, never prompts in the console (stdin is closed), has a timeout, runs one
plugin at a time, and reuses a credential until it expires, so VMs that share a login share one token.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Any, Optional

from kubernetes.config import kube_config

DEFAULT_TIMEOUT = 120.0  # long enough to finish a browser login
FAILURE_RETRY_SECONDS = 30  # VMs sharing a failing plugin fail fast instead of each re-running it
NO_EXPIRY_CACHE_SECONDS = 300


class ExecPluginError(Exception):
    pass


def _get(node: Any, key: str, default=None):
    """Works for plain dicts and the kubernetes client's ConfigNode."""
    try:
        return node[key] if key in node else default
    except (TypeError, KeyError):
        return default


def _plain(value: Any) -> Any:
    value = getattr(value, "value", value)  # ConfigNode -> its value
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def kubectl_plugin(command: Optional[str], args: list) -> Optional[str]:
    """`kubectl oidc-login ...` -> "oidc-login" (the kubectl plugin it relies on), else None."""
    if not command or not args:
        return None
    name = os.path.basename(str(command)).lower()
    first = str(args[0])
    if name in ("kubectl", "kubectl.exe") and not first.startswith("-"):
        return first
    return None


def plugin_binary(plugin: str) -> str:
    """kubectl looks for `kubectl oidc-login` as an executable named kubectl-oidc_login."""
    return "kubectl-" + plugin.replace("-", "_")


def _short(text: str, limit: int = 400) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    out = " | ".join(lines[-4:])
    return out if len(out) <= limit else "…" + out[-limit:]


class SafeExecProvider:
    """Drop-in replacement for kubernetes.config.exec_provider.ExecProvider."""

    timeout: float = DEFAULT_TIMEOUT
    _lock = threading.Lock()  # held while a plugin runs: one at a time, so one browser login, not one per VM
    _cache_lock = threading.Lock()  # held only to read or write _cache
    _cache: dict[str, tuple[float, Any]] = {}  # key -> (valid until, status dict or ExecPluginError)

    def __init__(self, exec_config, cwd, cluster=None):
        self.command = _get(exec_config, "command")
        if not self.command:
            raise ExecPluginError("exec: the kubeconfig's exec entry has no command")
        self.args = [str(a) for a in (_plain(_get(exec_config, "args")) or [])]
        self.env_items = _plain(_get(exec_config, "env")) or []
        self.api_version = _get(exec_config, "apiVersion") or "client.authentication.k8s.io/v1beta1"
        self.cwd = cwd or None
        self.label = " ".join([os.path.basename(str(self.command)), *self.args[:1]])

    @classmethod
    def clear_cache(cls) -> None:
        with cls._cache_lock:
            cls._cache.clear()

    def _key(self) -> str:
        return json.dumps([self.command, self.args, self.env_items, self.api_version, self.cwd], sort_keys=True)

    def _cached(self, key: str) -> Optional[dict]:
        """The saved credential (or the saved failure, raised) while it is still valid; None when there is none."""
        with self._cache_lock:
            hit = self._cache.get(key)
        if not hit or hit[0] <= time.time():
            return None
        if isinstance(hit[1], ExecPluginError):
            raise hit[1]
        return dict(hit[1])

    def _save(self, key: str, valid_until: float, value: Any) -> None:
        with self._cache_lock:
            self._cache[key] = (valid_until, value)

    def run(self, previous_response=None) -> dict:
        key = self._key()
        # A saved credential is handed out without waiting: a login running for another kubeconfig (e.g. the Navify
        # sign-in waiting in the browser) does not hold up the VMs whose token is still valid.
        hit = self._cached(key)
        if hit is not None:
            return hit
        with self._lock:  # one plugin at a time: one browser login, not one per VM
            hit = self._cached(key)  # another thread may have logged in while this one waited
            if hit is not None:
                return hit
            try:
                status, valid_until = self._run()
            except ExecPluginError as e:
                self._save(key, time.time() + FAILURE_RETRY_SECONDS, e)
                raise
            self._save(key, valid_until, status)
            return dict(status)

    def _resolve(self, env: dict) -> str:
        cmd = str(self.command)
        if os.path.dirname(cmd) and not os.path.isabs(cmd) and self.cwd:
            cmd = os.path.join(self.cwd, cmd)
        found = shutil.which(cmd, path=env.get("PATH"))
        if not found:
            raise ExecPluginError(f"'{self.command}' was not found on PATH")
        return found

    def _run(self) -> tuple[dict, float]:
        env = os.environ.copy()
        for item in self.env_items:
            if isinstance(item, dict) and item.get("name"):
                env[str(item["name"])] = str(item.get("value", ""))
        env["KUBERNETES_EXEC_INFO"] = json.dumps(
            {"apiVersion": self.api_version, "kind": "ExecCredential", "spec": {"interactive": False}}
        )
        exe = self._resolve(env)
        try:
            proc = subprocess.run(
                [exe, *self.args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                cwd=self.cwd,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
            )
        except subprocess.TimeoutExpired:
            raise ExecPluginError(
                f"'{self.label}' did not finish within {self.timeout:.0f} s. If it opened a browser to log in, "
                "finish logging in, then press 'Check now'."
            )
        except OSError as e:
            raise ExecPluginError(f"could not start '{self.label}': {e}")

        if proc.returncode != 0:
            detail = _short(proc.stderr) or _short(proc.stdout) or "it printed no error message"
            raise ExecPluginError(f"'{self.label}' exited with code {proc.returncode}: {detail}")
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            raise ExecPluginError(f"'{self.label}' did not print an ExecCredential (got: {_short(proc.stdout, 120)!r})")
        status = (data or {}).get("status") or {}
        if not status.get("token") and not status.get("clientCertificateData"):
            raise ExecPluginError(f"'{self.label}' returned no token or client certificate")
        if status.get("clientCertificateData") and not status.get("clientKeyData"):
            raise ExecPluginError(f"'{self.label}' returned a client certificate without its key")

        valid_until = time.time() + NO_EXPIRY_CACHE_SECONDS
        expiry = status.get("expirationTimestamp")
        if expiry:
            try:
                valid_until = datetime.fromisoformat(str(expiry).replace("Z", "+00:00")).timestamp() - 30
            except ValueError:
                pass
        return status, valid_until


def install(timeout: float = DEFAULT_TIMEOUT) -> None:
    """Make the kubernetes client use SafeExecProvider for every kubeconfig it loads."""
    SafeExecProvider.timeout = timeout
    kube_config.ExecProvider = SafeExecProvider
