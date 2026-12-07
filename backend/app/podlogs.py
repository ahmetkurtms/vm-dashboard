"""Reading a pod's logs, as OpenLens' Logs tab does (GET .../pods/<name>/log).

OpenLens asks for the last 500 lines, always with timestamps (they tell old lines from new ones and are hidden
when not wanted), of one container, optionally of its previous (terminated) run. Scrolled to the top it asks for
500 more; every few seconds it asks for the lines since the last one. The Python client has no sinceTime, so
"since the last line" is sinceSeconds with a margin, and the lines at or before the last one seen are dropped here.
Needs `get` on `pods/log` in the pod's namespace (as OpenLens).
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Callable, Optional

from kubernetes import client
from kubernetes.client.exceptions import ApiException
from pydantic import BaseModel

from .clusters import ClusterRef
from .collector import _err
from .config import Settings

TAIL_LINES = 500  # the first load, and each "load more" (OpenLens' logLinesToLoad)
MAX_TAIL_LINES = 100_000
MAX_BYTES = 20 * 2**20  # a whole log (download) stops here
NEW_LINES_MARGIN_SECONDS = 60  # the cluster's clock may run behind this machine's


class LogLines(BaseModel):
    lines: list[str]  # each starts with its RFC 3339 timestamp, as `kubectl logs --timestamps` prints it
    more: bool = False  # tail_lines lines came back: older ones may exist
    truncated: bool = False  # the whole log was cut at MAX_BYTES


class LogsError(Exception):
    """The cluster refused or could not give the logs; status is the HTTP status for the browser."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# (ref, settings, namespace, pod, container, tail_lines (None: all), previous, after) -> lines
ReadLogs = Callable[[ClusterRef, Settings, str, str, Optional[str], Optional[int], bool, Optional[str]], LogLines]


def line_time(line: str) -> Optional[datetime]:
    """The timestamp a line starts with ("2026-12-07T13:22:01.123456789Z ..."), to the microsecond."""
    head = line.split(" ", 1)[0]
    if not head[:1].isdigit():
        return None
    head = head.replace("Z", "+00:00")
    if "." in head:  # Python reads at most 6 fraction digits
        whole, rest = head.split(".", 1)
        digits = "".join(c for c in rest if c.isdigit())
        head = f"{whole}.{digits[:6].ljust(6, '0')}{rest[len(digits):]}"
    try:
        return datetime.fromisoformat(head)
    except ValueError:
        return None


def split_lines(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    return text.split("\n") if text else []


def lines_after(lines: list[str], after: str) -> list[str]:
    """The lines logged after the line with timestamp `after` (lines without a timestamp follow the one before)."""
    last = line_time(after)
    if last is None:
        return lines
    out: list[str] = []
    keep = False
    for line in lines:
        t = line_time(line)
        if t is not None:
            keep = t > last
        if keep:
            out.append(line)
    return out


def since_seconds(after: str, now: Optional[datetime] = None) -> Optional[int]:
    last = line_time(after)
    if last is None:
        return None
    now = now or datetime.now(timezone.utc)
    return max(1, math.ceil((now - last).total_seconds()) + NEW_LINES_MARGIN_SECONDS)


def _api_error(e: ApiException) -> LogsError:
    """The cluster's own words where it gives them ('container "x" in pod "y" is waiting to start')."""
    message = None
    try:
        message = json.loads(e.body or "{}").get("message")
    except (ValueError, AttributeError):
        pass
    if e.status == 403:
        return LogsError(403, "The kubeconfig's user may not read pod logs in this namespace (needs get on pods/log).")
    if e.status == 404:
        return LogsError(404, message or "The pod no longer exists.")
    return LogsError(400 if e.status == 400 else 502, message or _err(e))


def read_logs(ref: ClusterRef, settings: Settings, namespace: str, pod: str, container: Optional[str],
              tail_lines: Optional[int] = TAIL_LINES, previous: bool = False, after: Optional[str] = None) -> LogLines:
    """The pod's log lines with timestamps: the last tail_lines (None: the whole log, up to MAX_BYTES), or only
    those after the line timestamped `after`. Raises LogsError."""
    kw: dict = {"timestamps": True, "previous": previous}
    if container:
        kw["container"] = container
    if after:
        kw["since_seconds"] = since_seconds(after)
    elif tail_lines is not None:
        kw["tail_lines"] = min(tail_lines, MAX_TAIL_LINES)
    if tail_lines is None or after:
        kw["limit_bytes"] = MAX_BYTES
    try:
        with ref.api_client() as api:
            resp = client.CoreV1Api(api).read_namespaced_pod_log(
                pod, namespace, _preload_content=False, _request_timeout=settings.request_timeout_seconds, **kw)
            data = resp.data
    except ApiException as e:
        raise _api_error(e) from e
    except Exception as e:  # cannot reach the cluster (bad kubeconfig, login plugin failed, timeout)
        raise LogsError(502, f"Could not reach the VM: {getattr(e, 'error', None) or _err(e)}") from e
    lines = split_lines(data.decode("utf-8", errors="replace"))
    if after:
        return LogLines(lines=lines_after(lines, after))
    if tail_lines is None:
        return LogLines(lines=lines, truncated=len(data) >= MAX_BYTES)
    return LogLines(lines=lines, more=len(lines) >= kw["tail_lines"])
