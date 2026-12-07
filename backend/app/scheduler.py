"""Runs the health check for all clusters on an interval, and on demand.

Each cluster has its own lock, held while it is checked: two checks of the same cluster never overlap (so its
snapshots are stored in order), but a check of one cluster never waits for another. So a VM that was just added, or
whose kubeconfig was just renewed, is checked right away, even while a full check is still waiting on slow or
unreachable VMs. Two full checks do not run at once: the second waits for the first.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable, Optional

from apscheduler.schedulers.background import BackgroundScheduler

from .clusters import ClusterRef, discover_clusters
from .collector import collect_cluster
from .config import Settings
from .models import ClusterSnapshot
from .store import Store

log = logging.getLogger(__name__)
JOB_ID = "health-check"


Discover = Callable[[Settings], list[ClusterRef]]
Collect = Callable[[ClusterRef, Settings, Optional[ClusterSnapshot]], ClusterSnapshot]
# Called after each cluster's check, outside its lock; must not block (e.g. starts a kubeconfig renewal in the background).
OnChecked = Callable[[ClusterRef, ClusterSnapshot], None]


class Monitor:
    def __init__(self, settings: Settings, store: Store, discover: Discover = discover_clusters,
                 collect: Collect = collect_cluster, on_checked: Optional[OnChecked] = None):
        self.settings = settings
        self.store = store
        self._discover, self._collect = discover, collect
        self.on_checked = on_checked
        self.clusters: list[ClusterRef] = discover(settings)
        self.last_run_at: Optional[str] = None
        self._all_lock = threading.Lock()  # one full check at a time
        self._guard = threading.Lock()  # guards _locks and _checking
        self._locks: dict[str, threading.Lock] = {}  # cluster id -> held while that cluster is checked
        self._checking: set[str] = set()  # clusters being checked now, by any kind of check
        self._full = False  # a check of every cluster is running
        self._scheduler: Optional[BackgroundScheduler] = None

    @property
    def running(self) -> bool:
        """A check of every cluster is running. Checks of single clusters (a VM just added, a kubeconfig just
        renewed, Check this VM) do not count: they hold up nothing else, so see `checking` for them."""
        return self._full

    @property
    def checking(self) -> list[str]:
        """The clusters being checked now (ids), whatever started the check."""
        with self._guard:
            return sorted(self._checking)

    # ---- lifecycle

    def start(self) -> None:
        self._scheduler = BackgroundScheduler(timezone=timezone.utc)
        self._scheduler.add_job(
            self.run_all,
            "interval",
            minutes=self.settings.interval_minutes,
            id=JOB_ID,
            next_run_time=datetime.now(timezone.utc),  # first check right away
            max_instances=1,
            coalesce=True,
        )
        self._scheduler.start()

    def reschedule(self, minutes: float) -> None:
        """Applies a new check interval right away; the next check is `minutes` from now."""
        self.settings.interval_minutes = minutes
        if self._scheduler and self._scheduler.get_job(JOB_ID):
            self._scheduler.reschedule_job(JOB_ID, trigger="interval", minutes=minutes)

    def stop(self) -> None:
        if self._scheduler:
            self._scheduler.shutdown(wait=False)

    @property
    def next_run_at(self) -> Optional[str]:
        job = self._scheduler.get_job(JOB_ID) if self._scheduler else None
        return job.next_run_time.isoformat(timespec="seconds") if job and job.next_run_time else None

    # ---- checks

    def run_all(self) -> list[ClusterSnapshot]:
        with self._all_lock:
            self._full = True
            try:
                # Re-scan kubeconfigs each run so newly added kubeconfig files show up.
                self.clusters = self._discover(self.settings)
                if not self.clusters:
                    log.warning("no clusters found in %s", self.settings.kubeconfigs)
                return self._run(self.clusters)
            finally:
                self._full = False

    def run_one(self, cluster_id: str) -> Optional[ClusterSnapshot]:
        ref = self.get_ref(cluster_id)
        return self._run([ref])[0] if ref else None

    def run_refs(self, refs: list[ClusterRef]) -> list[ClusterSnapshot]:
        """Checks these clusters now. Waits only for checks of these same clusters, never for a full check."""
        return self._run(refs) if refs else []

    def _run(self, refs: list[ClusterRef]) -> list[ClusterSnapshot]:
        workers = max(1, min(self.settings.max_parallel_clusters, len(refs)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="collect") as pool:
            snaps = list(pool.map(self._check, refs))
        self.store.purge(self.settings.history_days)
        self.last_run_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return snaps

    def _lock_of(self, cluster_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(cluster_id, threading.Lock())

    def _check(self, ref: ClusterRef) -> ClusterSnapshot:
        with self._lock_of(ref.id):
            with self._guard:
                self._checking.add(ref.id)
            try:
                snap = self._collect(ref, self.settings, self.store.latest(ref.id))
                changes = self.store.save(snap)
            finally:
                with self._guard:
                    self._checking.discard(ref.id)
        log.info("%s: %s (%s) in %sms, %d change(s)", snap.id, snap.status, snap.reason, snap.duration_ms, len(changes))
        if self.on_checked:
            try:
                self.on_checked(ref, snap)
            except Exception:  # noqa: BLE001 - a hook must never fail the check
                log.exception("after checking %s", ref.id)
        return snap

    def rediscover(self) -> list[ClusterRef]:
        """Re-reads the kubeconfigs (e.g. after one was added) and returns the clusters that are new."""
        before = {c.id for c in self.clusters}
        self.clusters = self._discover(self.settings)
        return [c for c in self.clusters if c.id not in before]

    def get_ref(self, cluster_id: str) -> Optional[ClusterRef]:
        return next((c for c in self.clusters if c.id == cluster_id), None)
