"""SQLite history: one row per cluster per check, plus a log of status changes."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .models import Change, ClusterSnapshot

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cluster_id TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_snapshots_cluster ON snapshots(cluster_id, checked_at);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cluster_id TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    old_status TEXT,
    new_status TEXT NOT NULL,
    reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_changes_cluster ON changes(cluster_id, checked_at);
CREATE INDEX IF NOT EXISTS ix_changes_time ON changes(checked_at);
"""


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.execute("PRAGMA journal_mode=WAL")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- snapshots

    def latest(self, cluster_id: str) -> Optional[ClusterSnapshot]:
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM snapshots WHERE cluster_id=? ORDER BY id DESC LIMIT 1", (cluster_id,)
            ).fetchone()
        return ClusterSnapshot.model_validate_json(row["data"]) if row else None

    def save(self, snap: ClusterSnapshot, prev: Optional[ClusterSnapshot] = None, slim: bool = False) -> list[Change]:
        """Stores the snapshot and the changes since the previous one, and returns those changes.
        prev: the previous snapshot, when the caller has it (else it is read back). slim: store it without its
        services and events. Only the latest snapshot is ever read back whole, so this is for older history
        written in bulk (the demo's past day); its status and changes are kept as usual."""
        prev = prev if prev is not None else self.latest(snap.id)
        changes = diff_snapshots(prev, snap)
        stored = snap.model_copy(update={"services": [], "events": [], "namespaces": []}) if slim else snap
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO snapshots(cluster_id, checked_at, status, data) VALUES (?,?,?,?)",
                (snap.id, snap.checked_at, snap.status, stored.model_dump_json()),
            )
            self._db.executemany(
                "INSERT INTO changes(cluster_id, checked_at, kind, name, old_status, new_status, reason) VALUES (?,?,?,?,?,?,?)",
                [(c.cluster_id, c.checked_at, c.kind, c.name, c.old_status, c.new_status, c.reason) for c in changes],
            )
        return changes

    def status_history(self, cluster_id: str, since: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT checked_at, status FROM snapshots WHERE cluster_id=? AND checked_at>=? ORDER BY id",
                (cluster_id, since),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- changes

    def changes(self, cluster_id: Optional[str] = None, since: Optional[str] = None, limit: int = 200) -> list[Change]:
        sql, args = "SELECT * FROM changes WHERE 1=1", []
        if cluster_id:
            sql += " AND cluster_id=?"
            args.append(cluster_id)
        if since:
            sql += " AND checked_at>=?"
            args.append(since)
        # newest check first; within one check keep the cluster -> VM -> service -> pod order they were saved in
        sql += " ORDER BY checked_at DESC, id ASC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [Change(**{k: r[k] for k in r.keys() if k != "id"}) for r in rows]

    def forget(self, cluster_id: str) -> None:
        """Drops a removed cluster's history."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM snapshots WHERE cluster_id=?", (cluster_id,))
            self._db.execute("DELETE FROM changes WHERE cluster_id=?", (cluster_id,))

    # ---- retention

    def purge(self, days: float) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        with self._lock, self._db:
            # Always keep each cluster's latest snapshot, however old.
            self._db.execute(
                "DELETE FROM snapshots WHERE checked_at<? AND id NOT IN (SELECT MAX(id) FROM snapshots GROUP BY cluster_id)",
                (cutoff,),
            )
            self._db.execute("DELETE FROM changes WHERE checked_at<?", (cutoff,))


def _statuses(snap: ClusterSnapshot) -> dict[tuple[str, str], tuple[str, Optional[str]]]:
    out: dict[tuple[str, str], tuple[str, Optional[str]]] = {("cluster", snap.name): (snap.status, snap.reason or snap.error)}
    for n in snap.nodes:
        out[("node", n.name)] = (n.status, n.reason)
    for s in snap.services:
        out[("service", f"{s.namespace}/{s.name} ({s.kind})")] = (s.status, s.reason)
        for p in s.pods:
            out[("pod", f"{p.namespace}/{p.name}")] = (p.status, p.message or p.reason)
    return out


def diff_snapshots(prev: Optional[ClusterSnapshot], new: ClusterSnapshot) -> list[Change]:
    """
    Status transitions between two checks. On the very first check only the cluster's own status is
    recorded, so pods that were already evicted before the app started don't flood the log.
    New pods are recorded only when they are not healthy; pods that disappear are not recorded
    (that is normal during rollouts).
    """
    mk = lambda kind, name, old, cur: Change(  # noqa: E731
        cluster_id=new.id, checked_at=new.checked_at, kind=kind, name=name,
        old_status=old, new_status=cur[0], reason=cur[1],
    )
    cur = _statuses(new)
    if prev is None:
        return [mk("cluster", new.name, None, cur[("cluster", new.name)])]
    if not new.reachable:  # nothing below the cluster is known; only record the cluster change
        old = prev.status
        return [] if old == new.status else [mk("cluster", new.name, old, cur[("cluster", new.name)])]

    old_map = _statuses(prev)
    old_map[("cluster", new.name)] = old_map.pop(("cluster", prev.name))
    changes = []
    for key, val in cur.items():
        kind, name = key
        before = old_map.get(key)
        if before is None:
            if val[0] not in ("healthy", "pending"):
                changes.append(mk(kind, name, None, val))
        elif before[0] != val[0]:
            changes.append(mk(kind, name, before[0], val))
    order = {"cluster": 0, "node": 1, "service": 2, "pod": 3}
    changes.sort(key=lambda c: (order[c.kind], c.name))
    return changes
