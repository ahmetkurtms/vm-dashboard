"""Runs the health check for all clusters on an interval, and on demand."""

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


class Monitor:
    def __init__(self, settings: Settings, store: Store, discover: Discover = discover_clusters,
                 collect: Collect = collect_cluster):
        self.settings = settings
        self.store = store
        self._discover, self._collect = discover, collect
        self.clusters: list[ClusterRef] = discover(settings)
        self.last_run_at: Optional[str] = None
        self.running = False
        self._run_lock = threading.Lock()
        self._scheduler: Optional[BackgroundScheduler] = None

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
        with self._run_lock:
            self.running = True
            try:
                # Re-scan kubeconfigs each run so newly added kubeconfig files show up.
                self.clusters = self._discover(self.settings)
                return self._run(self.clusters)
            finally:
                self.running = False

    def run_one(self, cluster_id: str) -> Optional[ClusterSnapshot]:
        ref = self.get_ref(cluster_id)
        if not ref:
            return None
        with self._run_lock:
            self.running = True
            try:
                return self._run([ref])[0]
            finally:
                self.running = False

    def _run(self, refs: list[ClusterRef]) -> list[ClusterSnapshot]:
        if not refs:
            log.warning("no clusters found in %s", self.settings.kubeconfigs)
        workers = max(1, min(self.settings.max_parallel_clusters, len(refs)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="collect") as pool:
            snaps = list(pool.map(lambda r: self._collect(r, self.settings, self.store.latest(r.id)), refs))
        for snap in snaps:
            changes = self.store.save(snap)
            log.info("%s: %s (%s) in %sms, %d change(s)", snap.id, snap.status, snap.reason, snap.duration_ms, len(changes))
        self.store.purge(self.settings.history_days)
        self.last_run_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return snaps

    def rediscover(self) -> list[ClusterRef]:
        """Re-reads the kubeconfigs (e.g. after one was added) and returns the clusters that are new."""
        before = {c.id for c in self.clusters}
        self.clusters = self._discover(self.settings)
        return [c for c in self.clusters if c.id not in before]

    def run_refs(self, refs: list[ClusterRef]) -> list[ClusterSnapshot]:
        with self._run_lock:
            self.running = True
            try:
                return self._run(refs) if refs else []
            finally:
                self.running = False

    def get_ref(self, cluster_id: str) -> Optional[ClusterRef]:
        return next((c for c in self.clusters if c.id == cluster_id), None)
