"""Adding VMs from Navify: list the edge clusters, then download the kubeconfig of the ones picked.

    GET {navify_api_url}/edges                                     -> JSON array of edges ({id, name, ...})
    GET {navify_api_url}/edges/{id}/kubeconfig?m2m=false&wait=true -> the kubeconfig (slow: Navify builds it)

Signing in: the API wants a Bearer token from Navify's login (Keycloak). The app gets one the same way the
VMs' kubeconfigs do, by running `kubectl oidc-login get-token` with Navify's issuer and client id. The first
time, kubelogin opens the browser to log in; after that it reuses its cached login, also the one the VMs
use. If the API does not accept that token, a token can be pasted in the dialog instead; it is kept in
memory only, never written to disk, and never sent anywhere but the Navify API.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

import yaml
from pydantic import BaseModel

from .config import Settings
from .execauth import ExecPluginError, SafeExecProvider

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


class Navify:
    """Talks to the Navify API with the signed-in user's token."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._pasted: Optional[str] = None
        self._lock = threading.Lock()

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
        # Navify's firewall answers 403 to urllib's default "Python-urllib/x.y" User-Agent.
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token()}", "Accept": "*/*",
                                                   "User-Agent": "vm-dashboard"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return res.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                how = "the pasted token" if self.using_pasted_token else "the token from signing in with kubelogin"
                detail = ""
                try:
                    body = json.loads(e.read().decode("utf-8", errors="replace"))
                    if isinstance(body, dict) and body.get("detail"):
                        detail = f" Server: {body['detail']}"
                except (ValueError, OSError):
                    pass
                raise NavifyError(
                    f"Navify refused {how} ({e.code})."
                    + detail
                    + (" It may have expired: paste a new one." if self.using_pasted_token
                       else " Paste a Control Plane API token (Console > Tokens > Create Token) instead."), e.code)
            if e.code == 404:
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
