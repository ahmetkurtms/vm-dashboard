"""Health rules. Pure functions over raw Kubernetes JSON (as `kubectl get -o json` returns it)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional

from .models import ContainerInfo, NodeCondition, NodeInfo, PodInfo, ServiceInfo
from .versions import IMAGE_SEVERITY, SIDECARS, image_digest, image_status, most_common, pod_version

SEVERITY = {"healthy": 0, "pending": 0, "evicted": 1, "warning": 1, "unhealthy": 2, "unreachable": 3}

# Container "waiting" reasons that mean the pod is broken, not just starting.
BAD_WAITING_REASONS = {
    "CrashLoopBackOff",
    "ImagePullBackOff",
    "ErrImagePull",
    "InvalidImageName",
    "CreateContainerConfigError",
    "CreateContainerError",
    "RunContainerError",
    "ErrImageNeverPull",
}
BAD_TERMINATED_REASONS = {"OOMKilled", "Error", "ContainerCannotRun", "DeadlineExceeded"}
PRESSURE_CONDITIONS = {"MemoryPressure", "DiskPressure", "PIDPressure", "NetworkUnavailable"}


def worst(statuses: Iterable[str], default: str = "healthy") -> str:
    result = default
    for s in statuses:
        if SEVERITY.get(s, 0) > SEVERITY.get(result, 0):
            result = s
    return result


def vm_status(status: str, evicted: int = 0, evicted_limit: Optional[int] = None) -> str:
    """A VM (or cluster) is only Healthy, Unhealthy or Unreachable (or not checked yet). Warnings and
    evicted pods on it are shown as issues, not as its status, unless it has `evicted_limit` evicted pods
    or more: then it is Unhealthy."""
    if evicted_limit and evicted >= evicted_limit and SEVERITY.get(status, 0) < SEVERITY["unhealthy"]:
        return "unhealthy"
    return "healthy" if status in ("warning", "evicted") else status


# ---------------------------------------------------------------- quantities

_BIN = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40, "Pi": 2**50, "Ei": 2**60}
_DEC = {"n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "P": 1e15, "E": 1e18}


def parse_quantity(q: Optional[str]) -> Optional[float]:
    """Kubernetes quantity ("250m", "1Gi", "128974848", "1e3") to a float in base units."""
    if q is None:
        return None
    q = str(q).strip()
    if not q:
        return None
    for suffix, mult in _BIN.items():
        if q.endswith(suffix):
            return float(q[: -len(suffix)]) * mult
    try:
        return float(q)  # plain number or exponent form
    except ValueError:
        pass
    suffix = q[-1]
    if suffix in _DEC:
        try:
            return float(q[:-1]) * _DEC[suffix]
        except ValueError:
            return None
    return None


def cpu_millicores(q: Optional[str]) -> Optional[float]:
    v = parse_quantity(q)
    return None if v is None else v * 1000


# ---------------------------------------------------------------- time

def parse_time(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- pods

def _containers(pod: dict) -> list[ContainerInfo]:
    st = pod.get("status") or {}
    spec = pod.get("spec") or {}
    specs = {c.get("name"): c for key in ("initContainers", "containers") for c in spec.get(key) or []}
    out: list[ContainerInfo] = []
    for init, key in ((True, "initContainerStatuses"), (False, "containerStatuses")):
        for cs in st.get(key) or []:
            state = cs.get("state") or {}
            name, detail = next(iter(state.items()), ("unknown", {}))
            detail = detail or {}
            last_term = ((cs.get("lastState") or {}).get("terminated") or {}).get("reason")
            cspec = specs.get(cs.get("name")) or {}
            want = cspec.get("image") or cs.get("image")
            out.append(
                ContainerInfo(
                    name=cs.get("name", "?"),
                    init=init,
                    ready=bool(cs.get("ready")),
                    restarts=int(cs.get("restartCount") or 0),
                    state=name,
                    reason=detail.get("reason"),
                    message=detail.get("message"),
                    last_termination_reason=last_term,
                    image=want,
                    running_image=cs.get("image"),
                    image_digest=image_digest(cs.get("imageID")),
                    pull_policy=cspec.get("imagePullPolicy"),
                    memory_request=((cspec.get("resources") or {}).get("requests") or {}).get("memory"),
                    memory_limit=((cspec.get("resources") or {}).get("limits") or {}).get("memory"),
                    ephemeral_storage_limit=((cspec.get("resources") or {}).get("limits") or {}).get("ephemeral-storage"),
                    image_status=image_status(want, cs.get("image"), cs.get("imageID"), name, detail.get("reason")),
                )
            )
    return out


def classify_pod(
    pod: dict,
    now: Optional[datetime] = None,
    prev_restarts: Optional[int] = None,
    pending_grace_minutes: float = 5,
) -> PodInfo:
    now = now or utcnow()
    meta = pod.get("metadata") or {}
    spec = pod.get("spec") or {}
    st = pod.get("status") or {}
    phase = st.get("phase")
    containers = _containers(pod)
    main = [c for c in containers if not c.init]
    restarts = sum(c.restarts for c in containers)
    total = len(spec.get("containers") or []) or len(main)
    ready_count = sum(1 for c in main if c.ready)
    created = meta.get("creationTimestamp")

    status, reason, message = "healthy", None, None

    def set_(s: str, r: Optional[str], m: Optional[str] = None) -> None:
        nonlocal status, reason, message
        if SEVERITY[s] > SEVERITY[status] or (status == "healthy" and reason is None):
            status, reason, message = s, r, m

    if phase == "Failed" and st.get("reason") == "Evicted":
        status, reason, message = "evicted", "Evicted", st.get("message")
    elif phase == "Failed":
        status, reason, message = "unhealthy", st.get("reason") or "Failed", st.get("message")
    elif phase == "Succeeded":
        status, reason = "healthy", "Completed"
    elif phase == "Unknown":
        status, reason, message = "unhealthy", "Unknown", st.get("message") or "Node lost contact with the pod"
    else:
        for c in containers:
            if c.state == "waiting" and c.reason in BAD_WAITING_REASONS:
                set_("unhealthy", c.reason, c.message)
            elif c.state == "terminated" and c.reason in BAD_TERMINATED_REASONS and not c.init:
                set_("unhealthy", c.reason, c.message)
            elif c.image_status == "mismatch" and not c.init:
                set_("warning", "ImageMismatch",
                     f"Container {c.name} runs {c.running_image} but its spec asks for {c.image}")
        if status == "healthy":
            age_min = None
            ct = parse_time(created)
            if ct:
                age_min = (now - ct).total_seconds() / 60
            if meta.get("deletionTimestamp"):
                set_("warning", "Terminating")
            elif phase == "Pending":
                why = _pending_reason(st, containers)
                if age_min is None or age_min >= pending_grace_minutes:
                    set_("warning", why or "Pending", _pending_message(st))
                else:
                    reason = f"Starting ({why})" if why else "Starting"
                    message = _pending_message(st)
            elif phase == "Running" and total and ready_count < total:
                set_("warning", "NotReady", f"{ready_count}/{total} containers ready")
        if status == "healthy" and prev_restarts is not None and restarts > prev_restarts:
            n = restarts - prev_restarts
            oom = next((c for c in containers if c.last_termination_reason == "OOMKilled"), None)
            if oom:
                set_("warning", "OOMKilled", f"Container {oom.name} was OOMKilled; {n} restart(s) since last check")
            else:
                set_("warning", "Restarted", f"{n} restart(s) since last check")

    if status == "healthy" and reason is None:
        reason = phase or "Running"
    version, images = pod_version(pod)
    app = [c for c in main if c.name not in SIDECARS] or main

    return PodInfo(
        name=meta.get("name", "?"),
        namespace=meta.get("namespace", "default"),
        node=spec.get("nodeName"),
        phase=phase,
        status=status,
        reason=reason,
        message=message,
        restarts=restarts,
        ready_containers=ready_count,
        total_containers=total,
        created_at=created,
        containers=containers,
        version=version,
        images=images,
        image_digest=next((c.image_digest for c in app if c.image_digest), None),
        image_status=max((c.image_status for c in app), key=IMAGE_SEVERITY.__getitem__, default="unknown"),
    )


def _pending_reason(st: dict, containers: list[ContainerInfo]) -> Optional[str]:
    for cond in st.get("conditions") or []:
        if cond.get("type") == "PodScheduled" and cond.get("status") == "False":
            return cond.get("reason") or "Unschedulable"
    for c in containers:
        if c.state == "waiting" and c.reason:
            return c.reason
    return None


def _pending_message(st: dict) -> Optional[str]:
    for cond in st.get("conditions") or []:
        if cond.get("status") == "False" and cond.get("message"):
            return cond["message"]
    return st.get("message")


# ---------------------------------------------------------------- services

def classify_service(svc: ServiceInfo) -> ServiceInfo:
    """Sets status/reason/evicted_count on a workload from its pods and replica counts."""
    evicted = [p for p in svc.pods if p.status == "evicted"]
    active = [p for p in svc.pods if p.status != "evicted"]
    svc.evicted_count = len(evicted)
    _image_summary(svc, active)

    if svc.kind in ("CronJob", "Job"):
        # Old failed runs should not keep a CronJob red forever: judge it by its newest pod.
        newest = max(active, key=lambda p: p.created_at or "", default=None)
        status = newest.status if newest else "healthy"
        reason = (newest.reason if newest and status != "healthy" else None) or (
            "Last run completed" if newest and newest.phase == "Succeeded" else None
        )
    else:
        status = worst(p.status for p in active)
        bad = [p for p in active if p.status == status and status != "healthy"]
        reason = f"{len(bad)} pod(s) {bad[0].reason}" if bad else None

    if svc.desired is not None and svc.ready is not None:
        if svc.desired > 0 and svc.ready == 0:
            status, reason = "unhealthy", f"0/{svc.desired} ready"
        elif svc.ready < svc.desired:
            if SEVERITY[status] < SEVERITY["warning"]:
                status = "warning"
            reason = f"{svc.ready}/{svc.desired} ready" + (f", {reason}" if reason else "")
        elif svc.desired == 0 and not active:
            reason = reason or ("Runs on no node" if svc.kind == "DaemonSet" else "Scaled to 0")
    # Leftover evicted pods do not make it running: they are what is left of earlier runs.
    svc.not_running = svc.desired == 0 and not active

    if svc.mixed_builds and SEVERITY[status] < SEVERITY["warning"]:
        status, reason = "warning", svc.builds_note

    svc.status = status
    svc.reason = reason
    return svc


def _image_summary(svc: ServiceInfo, active: list[PodInfo]) -> None:
    """Which image builds the pods run, and whether the VM pulled them."""
    svc.pods_pulled = sum(p.image_status == "pulled" for p in active)
    svc.pods_pull_failed = sum(p.image_status == "failed" for p in active)
    svc.image_digests = sorted({p.image_digest for p in active if p.image_digest})
    svc.image_digest = most_common(p.image_digest for p in active)
    by_version: dict[Optional[str], list[PodInfo]] = {}
    for p in active:
        if p.image_digest:
            by_version.setdefault(p.version, []).append(p)
    svc.mixed_builds, svc.builds_note = False, None
    for version, pods in by_version.items():
        usual = most_common(p.image_digest for p in pods)
        odd = [p.name for p in pods if p.image_digest != usual]
        if odd:
            svc.mixed_builds, svc.builds_note = True, _builds_note(version, odd, len(pods))
            break


def _builds_note(version: Optional[str], odd: list[str], total: int) -> str:
    """E.g. "1 of 3 pods runs a different image than the others, though all are tagged 1.2.0 (web-7d4f)"."""
    tag = f"tagged {version}" if version else "on the same tag"
    names = ", ".join(odd[:3]) + (f" +{len(odd) - 3} more" if len(odd) > 3 else "")
    verb = "runs" if len(odd) == 1 else "run"
    return f"{len(odd)} of {total} pods {verb} a different image than the others, though all are {tag} ({names})"


# ---------------------------------------------------------------- nodes

def classify_node(
    node: dict,
    usage: Optional[dict] = None,
    usage_warning_percent: float = 90,
) -> NodeInfo:
    meta = node.get("metadata") or {}
    spec = node.get("spec") or {}
    st = node.get("status") or {}
    labels = meta.get("labels") or {}
    roles = sorted(k.split("/", 1)[1] for k in labels if k.startswith("node-role.kubernetes.io/") and "/" in k)

    conditions: list[NodeCondition] = []
    status, reason = "healthy", None
    for c in st.get("conditions") or []:
        ctype, cstat = c.get("type"), c.get("status")
        if ctype == "Ready":
            ok = cstat == "True"
            if not ok:
                status, reason = "unhealthy", "NotReady" if cstat == "False" else "Unknown (node not reporting)"
        elif ctype in PRESSURE_CONDITIONS:
            ok = cstat != "True"
            if not ok and status == "healthy":
                status, reason = "warning", ctype
        else:
            ok = True
        conditions.append(
            NodeCondition(type=ctype or "?", status=cstat or "?", reason=c.get("reason"), message=c.get("message"), ok=ok)
        )
    if not any(c.type == "Ready" for c in conditions):
        status, reason = "unhealthy", "No Ready condition reported"

    alloc = st.get("allocatable") or st.get("capacity") or {}
    cpu_cap = cpu_millicores(alloc.get("cpu"))
    mem_cap = parse_quantity(alloc.get("memory"))
    cpu_use = mem_use = cpu_pct = mem_pct = None
    if usage:
        u = usage.get("usage") or {}
        cpu_use = cpu_millicores(u.get("cpu"))
        mem_use = parse_quantity(u.get("memory"))
        if cpu_use is not None and cpu_cap:
            cpu_pct = round(100 * cpu_use / cpu_cap, 1)
        if mem_use is not None and mem_cap:
            mem_pct = round(100 * mem_use / mem_cap, 1)
        for label, pct in (("High CPU", cpu_pct), ("High memory", mem_pct)):
            if pct is not None and pct >= usage_warning_percent and status == "healthy":
                status, reason = "warning", f"{label} ({pct:.0f}%)"

    if spec.get("unschedulable") and status == "healthy":
        reason = "Cordoned"

    ip = next((a.get("address") for a in st.get("addresses") or [] if a.get("type") == "InternalIP"), None)
    info = st.get("nodeInfo") or {}
    return NodeInfo(
        name=meta.get("name", "?"),
        status=status,
        reason=reason,
        roles=roles,
        internal_ip=ip,
        kubelet_version=info.get("kubeletVersion"),
        os_image=info.get("osImage"),
        created_at=meta.get("creationTimestamp"),
        unschedulable=bool(spec.get("unschedulable")),
        taints=[f"{t.get('key')}:{t.get('effect')}" for t in spec.get("taints") or [] if t.get("key")],
        disk_capacity_bytes=parse_quantity((st.get("capacity") or {}).get("ephemeral-storage")),
        conditions=conditions,
        cpu_capacity_millicores=cpu_cap,
        memory_capacity_bytes=mem_cap,
        cpu_usage_millicores=cpu_use,
        memory_usage_bytes=mem_use,
        cpu_percent=cpu_pct,
        memory_percent=mem_pct,
    )
