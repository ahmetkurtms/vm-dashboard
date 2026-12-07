"""Renews Navify kubeconfigs before they stop working.

A kubeconfig built by Navify works for 16 hours, and says so in its last line:

    # Temporary access to cluster ch-vm-autocu-6932(f893a706-...). Will expire in 16.0 hours at 2026-12-02T23:26:57Z

It also names its edge (the VM's id in Navify): in that line, in its cluster name and in its server address. So for
every file in the app's kubeconfigs/ folder the app knows when it expires and where to get a new one. A file
without that line expires kubeconfig_lifetime_hours after it was fetched (pulled, uploaded or pasted, as
kubeconfigs.SOURCES_FILE records), or after it was last written when that is unknown.

At start-up, then every few minutes while the app runs, each file close to expiring is downloaded again from
Navify with its edge id. The new kubeconfig is compared with the current one: Navify may hand back the same one
while it is still valid, and that one would expire just the same. Only a different kubeconfig that lasts longer is
written over the old file (then its VMs are checked again); otherwise the app asks again a few minutes later.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from pydantic import BaseModel

from .clusters import SKIP_SUFFIXES
from .config import Settings
from .kubeconfigs import MAX_BYTES, load_sources, navify_facts, parse_time, same_content
from .navify import Navify, NavifyError

log = logging.getLogger(__name__)

CHECK_EVERY_SECONDS = 300  # how often expiry times are looked at while the app runs
SAME_RETRY_SECONDS = 300  # Navify gave back the current kubeconfig: ask again after this long
RETRY_AFTER_SECONDS = 15 * 60  # a failed renewal is tried again after this long
NO_EDGE_RETRY_SECONDS = 60 * 60  # ... or this long when the file names no Navify edge

# (file, new kubeconfig, edge id): checks the new kubeconfig, writes it over the file and checks its VMs again.
Apply = Callable[[Path, str, str], None]


class NoEdge(NavifyError):
    """The kubeconfig names no Navify edge, so it cannot be renewed."""


class SameKubeconfig(NavifyError):
    """Navify gave back the kubeconfig the file already has (or one that expires no later)."""


class RenewalState(BaseModel):
    expires_at: str  # when the kubeconfig stops working
    renew_at: str  # when the app renews it
    edge_id: Optional[str] = None
    renewing: bool = False
    error: Optional[str] = None  # why the last renewal did not work; it is tried again


@dataclass
class _Expiry:
    expires: datetime
    exact: bool  # Navify wrote the time in the kubeconfig (else it is estimated from the fetch time)
    edge_id: Optional[str]


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


class Renewer:
    def __init__(self, settings: Settings, navify: Navify, apply: Apply, parallel: int = 3):
        self.settings = settings
        self.navify = navify
        self._apply = apply
        self._lock = threading.Lock()
        self._busy: set[str] = set()  # file names being renewed
        self._later: dict[str, tuple[float, Optional[str]]] = {}  # file name -> (try again after, error or None)
        self._pool = ThreadPoolExecutor(max_workers=parallel, thread_name_prefix="renew")
        self._stop = threading.Event()

    @property
    def kube_dir(self) -> Path:
        return Path(self.settings.kubeconfig_dir)

    # ---- lifecycle

    def start(self) -> None:
        """Checks the expiry times now (renewing what is due), then every few minutes."""
        threading.Thread(target=self._loop, name="kubeconfig-renewal", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception:  # noqa: BLE001 - the loop must keep going
                log.exception("checking kubeconfig expiry times failed")
            self._stop.wait(CHECK_EVERY_SECONDS)

    # ---- expiry times

    def _files(self) -> list[Path]:
        if not self.kube_dir.is_dir():
            return []
        return sorted(f for f in self.kube_dir.iterdir()
                      if f.is_file() and not f.name.startswith(".") and f.suffix.lower() not in SKIP_SUFFIXES)

    def _expiry(self, path: Path, sources: dict[str, dict], content: Optional[str] = None) -> _Expiry:
        if content is None:
            content = path.read_text(encoding="utf-8") if path.stat().st_size <= MAX_BYTES else ""
        facts = navify_facts(content)
        entry = sources.get(path.name) or {}
        edge_id = facts.edge_id or entry.get("edge_id")
        expires = parse_time(facts.expires_at) if facts.expires_at else None
        if expires:
            return _Expiry(expires, True, edge_id)
        fetched = parse_time(entry.get("fetched_at")) if entry.get("fetched_at") else None
        fetched = fetched or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        return _Expiry(fetched + timedelta(hours=self.settings.kubeconfig_lifetime_hours), False, edge_id)

    def _renew_at(self, expires: datetime) -> datetime:
        lifetime = timedelta(hours=self.settings.kubeconfig_lifetime_hours)
        return expires - min(timedelta(minutes=self.settings.kubeconfig_renew_early_minutes), lifetime / 2)

    def states(self) -> dict[str, RenewalState]:
        """The renewal state of each kubeconfig in the app's folder, by file name."""
        sources = load_sources(self.kube_dir)
        with self._lock:
            busy, later = set(self._busy), dict(self._later)
        out: dict[str, RenewalState] = {}
        for f in self._files():
            try:
                exp = self._expiry(f, sources)
            except (OSError, UnicodeDecodeError):
                continue
            out[f.name] = RenewalState(expires_at=_iso(exp.expires), renew_at=_iso(self._renew_at(exp.expires)),
                                       edge_id=exp.edge_id, renewing=f.name in busy,
                                       error=later.get(f.name, (0, None))[1])
        return out

    def check(self) -> list[str]:
        """Starts renewing (in the background) every kubeconfig that is due; returns their file names."""
        sources = load_sources(self.kube_dir)
        now = datetime.now(timezone.utc)
        started = []
        for f in self._files():
            try:
                exp = self._expiry(f, sources)
            except (OSError, UnicodeDecodeError):
                continue
            if now >= self._renew_at(exp.expires) and self._start(f):
                log.info("kubeconfig %s expire%s at %s: renewing it from Navify", f.name,
                         "d" if now >= exp.expires else "s", _iso(exp.expires))
                started.append(f.name)
        return started

    # ---- renewing

    def _start(self, path: Path) -> bool:
        with self._lock:
            if self._stop.is_set() or path.name in self._busy:
                return False
            later = self._later.get(path.name)
            if later and later[0] > time.time():
                return False
            self._busy.add(path.name)
        try:
            self._pool.submit(self._renew, path)
        except RuntimeError:  # the app is shutting down
            with self._lock:
                self._busy.discard(path.name)
            return False
        return True

    def _renew(self, path: Path) -> None:
        retry, error = 0.0, None
        try:
            current = path.read_text(encoding="utf-8")
            exp = self._expiry(path, load_sources(self.kube_dir), current)
            if not exp.edge_id:
                raise NoEdge(f"kubeconfigs/{path.name} does not name a Navify edge (no id in its cluster name, server "
                             "address or Navify's note), so it cannot be renewed. Add the VM again from Navify.", 404)
            content = self.navify.kubeconfig(exp.edge_id)
            new_expires = navify_facts(content).expires_at
            if same_content(content, current) or (
                    exp.exact and new_expires and parse_time(new_expires) <= exp.expires):  # type: ignore[operator]
                raise SameKubeconfig(f"Navify gave back the kubeconfig that expires at {_iso(exp.expires)}.")
            self._apply(path, content, exp.edge_id)
        except SameKubeconfig as e:
            # Navify keeps a kubeconfig until it expires: ask again soon. Only a problem once it has expired.
            retry = SAME_RETRY_SECONDS
            expired = datetime.now(timezone.utc) >= exp.expires
            error = f"{e} It has expired; asking Navify again every few minutes." if expired else None
            log.info("kubeconfig %s not renewed yet: %s", path.name, e)
        except Exception as e:  # noqa: BLE001 - a worker must survive anything one renewal does
            error = str(getattr(e, "detail", None) or e) or type(e).__name__
            if isinstance(e, NavifyError):
                log.warning("could not renew kubeconfig %s: %s", path.name, error)
            else:
                log.exception("renewing kubeconfig %s failed", path.name)
            retry = NO_EDGE_RETRY_SECONDS if isinstance(e, NoEdge) else RETRY_AFTER_SECONDS
        else:
            log.info("renewed kubeconfig %s from Navify edge %s (now expires at %s)", path.name, exp.edge_id,
                     new_expires or "unknown")
        finally:
            with self._lock:
                self._busy.discard(path.name)
                if retry:
                    self._later[path.name] = (time.time() + retry, error)
                else:
                    self._later.pop(path.name, None)
