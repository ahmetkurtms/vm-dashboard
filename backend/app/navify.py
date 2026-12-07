"""Adding VMs from Navify: list the edge clusters, then download the kubeconfig of the ones picked.

    GET {navify_api_url}/edges                                     -> JSON array of edges ({id, name, ...})
    GET {navify_api_url}/edges/{id}/kubeconfig?m2m=false&wait=true -> the kubeconfig (slow: Navify builds it)

Signing in: the API wants a Bearer token from Navify's login (Keycloak). The app gets one the same way the
VMs' kubeconfigs do, by running `kubectl oidc-login get-token` with Navify's issuer and client id. The first
time, kubelogin opens the browser to log in; after that it reuses its cached login, also the one the VMs
use. A Control Plane API token can be pasted on the Add VMs page instead. It is kept on this computer
(data/navify-token, next to the history database; git ignores data/), so it is not asked for again after a
restart, and it is never sent anywhere but the Navify API nor shown back. "Use another token" removes the file.

Whether the token still works: every call to Navify with it says so (accepted, or refused with 401/403, as an
expired or revoked token is), and while the app runs it is tried every TOKEN_CHECK_SECONDS. A token that names
its expiry (a JWT's `exp`) counts as expired from then on without asking. token_status() tells the UI, which
shows "token expired" on every page.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import queue
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Optional

import yaml
from pydantic import BaseModel

from .config import Settings
from .execauth import ExecPluginError, SafeExecProvider

log = logging.getLogger(__name__)

ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")  # edge ids are UUIDs; anything else never reaches the URL
LIST_TIMEOUT = 60.0
KUBECONFIG_FIELDS = ("kubeconfig", "kubeConfig", "content", "config", "data", "yaml")


class NavifyError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


class Edge(BaseModel):
    id: str
    name: str
    added: bool = False  # a VM with this name is already on the dashboard


def name_matches(name: str, filters: list[str]) -> bool:
    """True when the name contains one of the filters (case-insensitive), e.g. "ch-vm-" or "tr-ist-"."""
    low = name.lower()
    return any(f.lower() in low for f in filters if f)


def edges_from(payload: Any) -> list[dict]:
    """The list of edges: the response itself, or the list inside a wrapper object such as {"items": [...]}."""
    if isinstance(payload, list):
        return [e for e in payload if isinstance(e, dict)]
    if isinstance(payload, dict):
        for key in ("items", "content", "data", "edges", "results"):
            if isinstance(payload.get(key), list):
                return [e for e in payload[key] if isinstance(e, dict)]
    raise NavifyError("Navify's /edges answer is not a list of edges.")


def kubeconfig_from(body: str) -> str:
    """The kubeconfig in a /kubeconfig answer: the YAML itself, or JSON that holds it (as text or as an object)."""
    text = body.strip()
    if not text:
        raise NavifyError("Navify returned an empty kubeconfig.")
    try:
        data = json.loads(text)
    except ValueError:
        return body  # plain YAML
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        if "clusters" in data or "contexts" in data:  # the kubeconfig itself, written as JSON
            return yaml.safe_dump(data, sort_keys=False)
        for key in KUBECONFIG_FIELDS:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value
            if isinstance(value, dict) and ("clusters" in value or "contexts" in value):
                return yaml.safe_dump(value, sort_keys=False)
    raise NavifyError("Navify's answer does not contain a kubeconfig (expected YAML, or JSON with a 'kubeconfig' field).")


TOKEN_FILE_NAME = "navify-token"
TOKEN_CHECK_SECONDS = 15 * 60  # how often a pasted token is tried while the app runs
TOKEN_CHECK_TIMEOUT = 30.0
TokenState = Literal["none", "unchecked", "ok", "expired"]


class TokenStatus(BaseModel):
    """What is known about the pasted token. Never the token itself."""

    state: TokenState  # none: no token pasted; unchecked: not tried yet; ok: Navify accepted it; expired: refused
    checked_at: Optional[str] = None  # when Navify last answered a call made with it
    expires_at: Optional[str] = None  # when it stops working, if the token says so (a JWT's exp)
    message: Optional[str] = None  # why it counts as expired


def token_expiry(token: str) -> Optional[datetime]:
    """When the token stops working, if it says so: the `exp` claim of a JWT. Other tokens (Navify's Control
    Plane API tokens may be opaque) give None: their end shows only when Navify refuses them."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        exp = payload.get("exp") if isinstance(payload, dict) else None
        if isinstance(exp, (int, float)) and not isinstance(exp, bool):
            return datetime.fromtimestamp(exp, timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def token_file(settings: Settings) -> Optional[Path]:
    """Where a pasted token is kept between runs: next to the history database (data/, which git ignores).
    None when the database is in memory: nothing is written then."""
    if not settings.db_path or settings.db_path == ":memory:":
        return None
    return Path(settings.db_path).parent / TOKEN_FILE_NAME


class Navify:
    """Talks to the Navify API with the signed-in user's token.

    remember: keep a pasted token in token_file() so it survives a restart (off for demo data)."""

    def __init__(self, settings: Settings, remember: bool = True):
        self.settings = settings
        self._lock = threading.Lock()
        self._file = token_file(settings) if remember else None
        self._pasted: Optional[str] = self._read_saved()
        # what the last call with the pasted token showed: (state, when, why)
        self._verdict: tuple[TokenState, Optional[str], Optional[str]] = ("unchecked", None, None)
        self._stop = threading.Event()

    # ---- sign-in

    @property
    def using_pasted_token(self) -> bool:
        return self._pasted is not None

    def set_token(self, token: Optional[str]) -> None:
        """A pasted token, used instead of the kubelogin sign-in. None goes back to signing in."""
        token = (token or "").strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        with self._lock:
            self._pasted = token or None
            self._verdict = ("unchecked", None, None)
            self._save(self._pasted)

    # ---- is the token still good?

    def token_status(self) -> TokenStatus:
        with self._lock:
            token, (state, checked, why) = self._pasted, self._verdict
        if not token:
            return TokenStatus(state="none")
        exp = token_expiry(token)
        if exp and exp <= datetime.now(timezone.utc):
            state, why = "expired", f"The token expired at {_iso(exp)}."
        return TokenStatus(state=state, checked_at=checked, expires_at=_iso(exp) if exp else None,
                           message=why if state == "expired" else None)

    def _note(self, token: str, state: TokenState, why: Optional[str] = None) -> None:
        """Records what Navify said to a call made with `token`, if that is still the pasted token."""
        with self._lock:
            if token and token == self._pasted:
                self._verdict = (state, _iso(datetime.now(timezone.utc)), why)

    def check_token(self) -> TokenStatus:
        """Tries the pasted token with a light call (the edge list). Navify not answering changes nothing."""
        status = self.token_status()
        if status.state in ("none",) or (status.state == "expired" and status.expires_at):
            return status  # nothing to try, or it says itself that it has expired
        try:
            self._get("/edges", timeout=TOKEN_CHECK_TIMEOUT)
        except NavifyError:
            pass  # a refusal is noted by _get; Navify being unreachable says nothing about the token
        return self.token_status()

    def start_watching(self) -> None:
        """Checks the pasted token now, then every TOKEN_CHECK_SECONDS, until stop_watching()."""
        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.check_token()
                except Exception:  # noqa: BLE001 - the loop must keep going
                    log.exception("checking the Navify token failed")
                self._stop.wait(TOKEN_CHECK_SECONDS)
        threading.Thread(target=loop, name="navify-token", daemon=True).start()

    def stop_watching(self) -> None:
        self._stop.set()

    def _read_saved(self) -> Optional[str]:
        """The token saved by an earlier run, if any."""
        if not self._file:
            return None
        try:
            return self._file.read_text(encoding="utf-8").strip() or None
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as e:
            log.warning("could not read the saved Navify token (%s): %s", self._file, e)
            return None

    def _save(self, token: Optional[str]) -> None:
        """Writes the token for the next run (owner only, replaced in one step), or removes it. A failure is
        logged and the token still works until the app stops."""
        if not self._file:
            return
        try:
            if token is None:
                self._file.unlink(missing_ok=True)
                return
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._file.with_name(f".{self._file.name}.new")
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(token + "\n")
            try:
                os.chmod(tmp, 0o600)  # a credential: owner only (no effect on Windows ACLs, harmless)
            except OSError:
                pass
            os.replace(tmp, self._file)
        except OSError as e:
            log.warning("could not save the Navify token (%s): %s", self._file, e)

    def _login(self) -> SafeExecProvider:
        s = self.settings
        return SafeExecProvider({
            "apiVersion": "client.authentication.k8s.io/v1beta1",
            "command": "kubectl",
            "args": ["oidc-login", "get-token", f"--oidc-issuer-url={s.navify_oidc_issuer_url}",
                     f"--oidc-client-id={s.navify_oidc_client_id}"],
        }, cwd=None)

    def token(self) -> str:
        with self._lock:
            if self._pasted:
                return self._pasted
        try:
            status = self._login().run()
        except ExecPluginError as e:
            raise NavifyError(f"Could not sign in to Navify: {e}", 401)
        token = status.get("token")
        if not token:
            raise NavifyError("Signing in to Navify returned no token.", 401)
        return token

    # ---- API

    def _get(self, path: str, query: Optional[dict] = None, timeout: float = LIST_TIMEOUT) -> str:
        url = self.settings.navify_api_url.rstrip("/") + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        token = self.token()
        pasted = token if self.using_pasted_token else ""  # only a pasted token's state is tracked
        # Navify's firewall answers 403 to urllib's default "Python-urllib/x.y" User-Agent.
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "*/*",
                                                   "User-Agent": "vm-dashboard"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                body = res.read().decode("utf-8", errors="replace")
            self._note(pasted, "ok")
            return body
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                how = "the pasted token" if self.using_pasted_token else "the token from signing in with kubelogin"
                detail = ""
                try:
                    body = json.loads(e.read().decode("utf-8", errors="replace"))
                    if isinstance(body, dict) and body.get("detail"):
                        detail = f" Server: {str(body['detail']).rstrip('.')}."
                except (ValueError, OSError):
                    pass
                self._note(pasted, "expired", f"Navify no longer accepts the token ({e.code}): it has probably "
                                              f"expired or been revoked.{detail}")  # the UI says what to do
                raise NavifyError(
                    f"Navify refused {how} ({e.code})."
                    + detail
                    + (" It may have expired: paste a new one." if self.using_pasted_token
                       else " Paste a Control Plane API token (Console > Tokens > Create Token) instead."), e.code)
            if e.code == 404:
                self._note(pasted, "ok")  # it got past the sign-in: the token is fine
                raise NavifyError(f"Navify has no {path} (404).", 404)
            raise NavifyError(f"Navify answered {e.code} {e.reason} for {path}.")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise NavifyError(f"Could not reach Navify at {self.settings.navify_api_url}: {reason}")

    def edges(self, known_names: set[str]) -> list[Edge]:
        """The edges whose name matches the filters, sorted by name; `added` marks the ones already on the dashboard."""
        try:
            payload = json.loads(self._get("/edges"))
        except ValueError:
            raise NavifyError("Navify's /edges answer is not JSON.")
        known = {n.lower() for n in known_names}
        out = []
        for e in edges_from(payload):
            eid, name = str(e.get("id") or ""), str(e.get("name") or "")
            if eid and name and ID_RE.match(eid) and name_matches(name, self.settings.navify_name_filters):
                out.append(Edge(id=eid, name=name, added=name.lower() in known))
        return sorted(out, key=lambda x: x.name.lower())

    def kubeconfig(self, edge_id: str) -> str:
        """Asks Navify for the edge's kubeconfig and waits for it (this takes a while)."""
        if not ID_RE.match(edge_id):
            raise NavifyError("That is not a Navify edge id.", 400)
        body = self._get(f"/edges/{urllib.parse.quote(edge_id)}/kubeconfig", {"m2m": "false", "wait": "true"},
                         timeout=self.settings.navify_timeout_seconds)
        return kubeconfig_from(body)


# ---- adding edges in the background

JobState = Literal["waiting", "downloading", "checking", "done", "failed"]
FINISHED = ("done", "failed")


class Job(BaseModel):
    id: str  # the edge id
    name: str
    state: JobState = "waiting"  # downloading: Navify builds the kubeconfig; checking: saved, its first check runs
    error: Optional[str] = None
    result: Optional[dict] = None  # when done: the saved file and its VMs, as POST /api/kubeconfigs returns them


# add(edge_id, name, saved) downloads, saves and checks one edge; it calls saved() once the VM is on the dashboard.
AddEdge = Callable[[str, str, Callable[[], None]], dict]


class Jobs:
    """Adds edges in the background, a few at a time. Fetching a kubeconfig takes minutes, so the browser starts the
    jobs and polls them; closing the dialog or the page does not stop them."""

    def __init__(self, add: AddEdge, parallel: int = 3):
        self._add = add
        self._parallel = parallel
        self._jobs: dict[str, Job] = {}  # by edge id, in the order they were asked for
        self._lock = threading.Lock()
        self._queue: queue.Queue[str] = queue.Queue()
        self._workers: list[threading.Thread] = []

    def start(self, edges: list[tuple[str, str]]) -> list[Job]:
        """Queues (edge id, name) pairs. An edge already waiting or being added is not queued twice; a finished
        one (e.g. failed) is tried again."""
        with self._lock:
            for edge_id, name in edges:
                old = self._jobs.get(edge_id)
                if old and old.state not in FINISHED:
                    continue
                self._jobs[edge_id] = Job(id=edge_id, name=name)
                self._queue.put(edge_id)
            while len(self._workers) < self._parallel:
                # daemon: a download still waiting on Navify does not keep the app from quitting
                t = threading.Thread(target=self._work, name=f"navify-{len(self._workers) + 1}", daemon=True)
                t.start()
                self._workers.append(t)
        return self.all()

    def all(self) -> list[Job]:
        with self._lock:
            return [j.model_copy() for j in self._jobs.values()]

    def clear_finished(self) -> list[Job]:
        with self._lock:
            self._jobs = {k: j for k, j in self._jobs.items() if j.state not in FINISHED}
        return self.all()

    def _set(self, edge_id: str, **changes: Any) -> None:
        with self._lock:
            if edge_id in self._jobs:
                self._jobs[edge_id] = self._jobs[edge_id].model_copy(update=changes)

    def _work(self) -> None:
        while True:
            edge_id = self._queue.get()
            with self._lock:
                job = self._jobs.get(edge_id)
            if job is None or job.state != "waiting":
                continue
            self._set(edge_id, state="downloading")
            try:
                result = self._add(edge_id, job.name, lambda: self._set(edge_id, state="checking"))
            except NavifyError as e:
                self._set(edge_id, state="failed", error=str(e))
            except Exception as e:  # noqa: BLE001 - a worker must survive anything one job does
                detail = getattr(e, "detail", None)  # an HTTPException, e.g. the kubeconfig did not pass the check
                if not detail:
                    log.exception("adding Navify edge %s failed", edge_id)
                self._set(edge_id, state="failed", error=str(detail or e) or type(e).__name__)
            else:
                self._set(edge_id, state="done", result=result)
