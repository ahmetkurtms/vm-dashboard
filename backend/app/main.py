"""FastAPI app: JSON API under /api, and the built React UI at /."""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles

from .config import DATA_DIR, FRONTEND_DIST, Settings, config_file_path, load_settings, save_config_values
from .kubeconfigs import (MAX_BYTES, KubeconfigCheck, forget_names, forget_source, inspect_kubeconfig, load_names,
                          replace_kubeconfig, save_kubeconfig)
from .models import ClusterSnapshot
from .navify import ID_RE, Jobs, Navify, NavifyError
from .podactions import MAX_PODS, DeletePods, FinishedKind, delete_pods as delete_on_cluster, finished_kind
from .podlogs import MAX_TAIL_LINES, TAIL_LINES, LogsError, ReadLogs, read_logs as read_logs_on_cluster
from .renewal import Renewer
from .scheduler import Monitor
from .store import Store
from .recommendations import Catalog, VMContext, count_all, recommend
from .vms import (NO_NODE, VMDetail, add_drift, add_key_versions, add_version_spread, fleet_digests,
                  fleet_key_versions, fleet_spread, fleet_versions, vms_of)

log = logging.getLogger(__name__)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}  # testserver: FastAPI's TestClient


class KubeconfigIn(BaseModel):
    content: str = Field(max_length=MAX_BYTES)
    display_name: Optional[str] = Field(None, max_length=100)


class NavifyTokenIn(BaseModel):
    token: Optional[str] = Field(None, max_length=20_000)  # None or "": sign in with kubelogin again


class NavifyAddIn(BaseModel):
    id: str = Field(max_length=128)
    name: str = Field(max_length=100)  # the edge's name, used as the VM's display name


class NavifyJobsIn(BaseModel):
    edges: list[NavifyAddIn] = Field(min_length=1, max_length=500)


class DeletePodsIn(BaseModel):
    service: Optional[str] = Field(None, max_length=600)  # a service id (namespace/Kind/name); None: the whole VM
    # which finished pods: evicted, succeeded (e.g. a Job's that ran to the end), failed (ended with an error)
    kinds: list[FinishedKind] = Field(default_factory=lambda: ["evicted"], min_length=1, max_length=3)


class DeleteAnyPodsIn(BaseModel):
    """Pods of one namespace on the VM, whatever their state (running ones too): all of them, or one by name."""

    namespace: str = Field(..., min_length=1, max_length=253)
    pod: Optional[str] = Field(None, min_length=1, max_length=253)  # None: every pod of the namespace on the VM


class SettingsIn(BaseModel):
    """Settings that can be changed from the Settings page. Paths (kubeconfigs, extra_path) are not here on
    purpose: they decide which files are read and which login programs run, so they stay in config.yaml."""

    model_config = {"extra": "forbid"}
    interval_minutes: Optional[float] = Field(None, gt=0, le=1440)
    history_days: Optional[float] = Field(None, gt=0, le=365)
    request_timeout_seconds: Optional[float] = Field(None, gt=0, le=600)
    auth_plugin_timeout_seconds: Optional[float] = Field(None, gt=0, le=3600)
    pending_grace_minutes: Optional[float] = Field(None, ge=0, le=1440)
    usage_warning_percent: Optional[float] = Field(None, gt=0, le=100)
    evicted_unhealthy_count: Optional[int] = Field(None, ge=1, le=1000)
    allow_deleting_evicted_pods: Optional[bool] = None
    max_parallel_clusters: Optional[int] = Field(None, ge=1, le=64)
    exclude_namespaces: Optional[list[str]] = Field(None, max_length=500)
    critical_namespaces: Optional[list[str]] = Field(None, max_length=500)
    display_names: Optional[dict[str, str]] = None  # cluster id -> name; "" resets to the default name


EDITABLE = list(SettingsIn.model_fields)


# Fields of a VM detail that the overview does not need.
DETAIL_ONLY = {"services", "events", "namespaces", "node_info", "fleet_versions", "fleet_digests", "version_spread",
               "recommendations", "recommendations_error", "partial_errors", "duration_ms", "shared_cluster",
               "can_delete_evicted"}


def create_app(settings: Optional[Settings] = None, start_scheduler: bool = True, demo: bool = False,
               local_only: bool = True, config_path: Optional[str] = None) -> FastAPI:
    """local_only: the app listens on 127.0.0.1. Only then can kubeconfigs be added and settings saved
    from the browser. config_path: the config.yaml the Settings page writes to."""
    settings = settings or load_settings(config_path)
    config_file = config_file_path(config_path)

    if demo:
        from .demo import DemoFleet

        db = Path(settings.db_path).with_name("demo.db") if settings.db_path != ":memory:" else None
        db = db or DATA_DIR / "demo.db"
        for suffix in ("", "-wal", "-shm"):
            Path(f"{db}{suffix}").unlink(missing_ok=True)
        settings = settings.model_copy(update={"db_path": str(db)})
        fleet = DemoFleet()
        store = Store(settings.db_path)
        fleet.seed_history(store, settings)
        monitor = Monitor(settings, store, fleet.refs, fleet.collect)
        delete_pods: DeletePods = fleet.delete_pods  # pretends: hides the pods until a restart
        read_logs: ReadLogs = fleet.read_logs  # made-up lines
    else:
        store = Store(settings.db_path)
        monitor = Monitor(settings, store)
        delete_pods = delete_on_cluster
        read_logs = read_logs_on_cluster

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        log.info("watching %d cluster(s)%s", len(monitor.clusters), " (demo data)" if demo else f" from {settings.kubeconfigs}")
        if start_scheduler:
            if renewer:
                # first, so that VMs the first check finds unreachable can start a renewal at once; renews kubeconfigs
                # that are already too old right away, then keeps watching
                renewer.start()
            if not demo:
                navify.start_watching()  # is the saved Navify token still good? now, then every 15 minutes
            monitor.start()
        yield
        navify.stop_watching()
        if renewer:
            renewer.stop()
        monitor.stop()
        store.close()

    app = FastAPI(title="VM Dashboard", lifespan=lifespan)
    app.state.monitor = monitor
    app.state.store = store

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        """Blocks other websites from driving this local app (CSRF) and DNS-rebinding hosts.
        Matters because an added kubeconfig can run a program (its exec login plugin)."""
        if local_only:
            host = (request.url.hostname or "").strip("[]")
            if host not in LOOPBACK_HOSTS:
                return JSONResponse({"detail": "Open the dashboard at http://127.0.0.1"}, status_code=403)
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                origin = request.headers.get("origin")
                if origin and (urlparse(origin).hostname or "").strip("[]") not in LOOPBACK_HOSTS:
                    return JSONResponse({"detail": "Cross-site request blocked"}, status_code=403)
        return await call_next(request)

    def latest(ref) -> ClusterSnapshot:
        snap = store.latest(ref.id)
        if snap is None:
            return ClusterSnapshot(id=ref.id, name=ref.name, context=ref.context, checked_at="", status="pending",
                                   reason="Not checked yet")
        snap.name = ref.name  # display names may have changed since the snapshot was stored
        return snap

    catalog = Catalog(settings.recommendations_file)
    delete_lock = threading.Lock()  # one pod deletion request at a time

    def add_recommendations(vm: VMDetail) -> None:
        rules, vm.recommendations_error = catalog.get()
        ref = monitor.get_ref(vm.cluster_id)
        ctx = VMContext(
            name=vm.name, status=vm.status, reason=vm.reason, error=vm.error, reachable=vm.reachable,
            context=ref.context if ref else vm.cluster_id, kubeconfig=ref.kubeconfig if ref else None,
            server=ref.server if ref else None, node=vm.node_info, services=vm.services,
            fleet_versions=vm.fleet_versions, fleet_digests=vm.fleet_digests, events=vm.events,
        )
        vm.recommendations = recommend(ctx, rules, settings.usage_warning_percent)
        vm.advice_count = count_all(vm.recommendations)
        if vm.recommendations:
            vm.advice, vm.advice_severity = vm.recommendations[0].title, vm.recommendations[0].severity

    def own_file(ref) -> Optional[Path]:
        """The ref's kubeconfig when it is in the app's own folder. Files listed in config.yaml are never removed."""
        if demo:
            return None
        path = Path(ref.kubeconfig).resolve()
        return path if path.parent == Path(settings.kubeconfig_dir).resolve() else None

    def all_vms() -> list[VMDetail]:
        details: list[VMDetail] = []
        renewals = renewer.states() if renewer else {}
        for ref in monitor.clusters:
            own = own_file(ref)
            renewal = renewals.get(own.name) if own else None
            for vm in vms_of(latest(ref), detail=True, evicted_limit=settings.evicted_unhealthy_count,
                             critical=settings.critical_namespaces):
                vm.kubeconfig_file = own.name if own else None
                if renewal:
                    vm.kubeconfig_expires_at = renewal.expires_at
                    vm.kubeconfig_renewing = renewal.renewing
                    vm.kubeconfig_renew_error = renewal.error
                    vm.kubeconfig_renewable = bool(renewal.edge_id)
                    vm.kubeconfig_renew_result = renewal.result
                    vm.kubeconfig_renew_result_at = renewal.result_at
                    if not vm.reachable:
                        vm.kubeconfig_confirmed_at = renewal.confirmed_at
                details.append(vm)  # type: ignore[arg-type]
        fleet = fleet_versions(details)
        digests = fleet_digests(details, fleet)
        key_fleet = fleet_key_versions(details, settings.key_versions)
        spread = fleet_spread(details)
        for vm in details:
            add_drift(vm, vm.services, fleet, digests)
            add_version_spread(vm, spread, fleet, details)
            add_key_versions(vm, vm.services, settings.key_versions, key_fleet)
            vm.fleet_versions = {s.id: fleet[s.id] for s in vm.services if s.id in fleet}
            vm.fleet_digests = {s.id: digests[s.id] for s in vm.services if s.id in digests}
            add_recommendations(vm)
        return details

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/api/overview")
    def overview() -> dict:
        return {
            "demo": demo,
            "interval_minutes": settings.interval_minutes,
            "default_namespace": settings.default_namespace,
            "evicted_unhealthy_count": settings.evicted_unhealthy_count,
            "critical_namespaces": settings.critical_namespaces,
            "recommendations_error": catalog.get()[1],
            "last_run_at": monitor.last_run_at,
            "next_run_at": monitor.next_run_at,
            "running": monitor.running,  # a check of all VMs
            "checking": monitor.checking,  # clusters being checked now, by any check (ids)
            "kubeconfig_sources": [] if demo else settings.kubeconfigs,
            # whether the pasted Navify token still works: every page warns when it has expired
            "navify_token": None if demo else navify.token_status().model_dump(),
            "vms": [vm.model_dump(exclude=DETAIL_ONLY) for vm in all_vms()],
        }

    @app.get("/api/vms/{cluster_id}/{node}", response_model=VMDetail)
    def vm_detail(cluster_id: str, node: str) -> VMDetail:
        key = f"{cluster_id}/{node or NO_NODE}"
        vm = next((v for v in all_vms() if v.key == key), None)
        if vm is None:
            raise HTTPException(404, "Unknown VM")
        vm.can_delete_evicted = settings.allow_deleting_evicted_pods and local_only and vm.reachable
        return vm

    def vm_to_delete_on(cluster_id: str, node: str, request: Request):
        """The VM's cluster and its last check, after the checks every pod deletion needs."""
        if not settings.allow_deleting_evicted_pods:
            raise HTTPException(403, "Deleting pods is turned off in the settings.")
        if not local_only:
            raise HTTPException(403, "Pods can only be deleted when the app listens on 127.0.0.1.")
        if not request.headers.get("content-type", "").startswith("application/json"):
            raise HTTPException(415, "Send the request as JSON.")
        ref = monitor.get_ref(cluster_id)
        if ref is None:
            raise HTTPException(404, "Unknown VM")
        vm = next((v for v in vms_of(latest(ref), detail=True) if v.node == (node if node != NO_NODE else None)), None)
        if vm is None:
            raise HTTPException(404, "Unknown VM")
        return ref, vm

    def run_delete(ref, vm, pods: list[tuple[str, str]], kinds: Optional[set[FinishedKind]], what: str) -> dict:
        """Deletes the pods (each only if it still finished as one of kinds; None: any pod), logs it, then checks
        the VM again."""
        if len(pods) > MAX_PODS:
            raise HTTPException(400, f"Too many pods at once ({len(pods)}); delete at most {MAX_PODS} per request.")
        if not pods:
            return {"results": [], "deleted": 0, "demo": demo}
        with delete_lock:
            try:
                results = delete_pods(ref, settings, pods, kinds)
            except Exception as e:  # cannot reach the cluster at all: nothing was deleted
                log.warning("deleting pods on %s failed: %s", vm.key, e)
                raise HTTPException(502, f"Could not reach the VM, nothing was deleted: {getattr(e, 'error', None) or e}")
        done = [r for r in results if r.outcome in ("deleted", "gone")]
        log.info("%s %d of %d %s on %s: %s", "hid (demo)" if demo else "deleted", len(done), len(pods), what, vm.key,
                 ", ".join(f"{r.namespace}/{r.name}" for r in done))
        for r in results:
            if r.outcome not in ("deleted", "gone"):
                log.info("  not deleted: %s/%s: %s (%s)", r.namespace, r.name, r.outcome, r.detail)
        if done:
            monitor.run_one(ref.id)  # the page shows the pods gone (and the VM's status) right away
        return {"results": [r.model_dump() for r in results], "deleted": len(done), "demo": demo}

    @app.post("/api/vms/{cluster_id}/{node}/delete-pods")
    @app.post("/api/vms/{cluster_id}/{node}/delete-evicted")  # its first name, when only evicted pods could be deleted
    def delete_finished_pods(cluster_id: str, node: str, body: DeletePodsIn, request: Request) -> dict:
        """Deletes the finished pods (body.kinds: evicted, succeeded, failed) the VM page shows, one service's or all
        of the VM's, then checks the VM again. Each pod is deleted only if it has still finished that way; running
        pods are never touched. With demo data nothing is deleted: the pods are hidden."""
        ref, vm = vm_to_delete_on(cluster_id, node, request)
        services = vm.services
        if body.service is not None:
            services = [s for s in services if s.id == body.service]
            if not services:
                raise HTTPException(404, "Unknown service")
        # the finished pods of the VM's last check: what the page showed when the user chose to delete them
        kinds = set(body.kinds)
        pods = [(p.namespace, p.name) for s in services for p in s.pods
                if finished_kind(p.phase, "Evicted" if p.status == "evicted" else p.reason) in kinds]
        what = f"{'/'.join(sorted(kinds))} pod(s){f' ({body.service})' if body.service else ''}"
        return run_delete(ref, vm, pods, kinds, what)

    @app.post("/api/vms/{cluster_id}/{node}/delete-namespace-pods")
    def delete_any_pods(cluster_id: str, node: str, body: DeleteAnyPodsIn, request: Request) -> dict:
        """Deletes one pod (body.pod) or every pod of a namespace on the VM, whatever its state: running ones too.
        Pods a Deployment, StatefulSet... owns are started again by it. Only pods the VM's last check saw on this
        VM (its node) are deleted, so on a cluster of several VMs the others' pods are not touched."""
        ref, vm = vm_to_delete_on(cluster_id, node, request)
        pods = [(p.namespace, p.name) for s in vm.services for p in s.pods
                if p.namespace == body.namespace and (body.pod is None or p.name == body.pod)]
        if body.pod is not None and not pods:
            raise HTTPException(404, "Unknown pod: it was not on this VM at its last check.")
        what = f"pod {body.namespace}/{body.pod}" if body.pod else f"pod(s) in namespace {body.namespace}"
        return run_delete(ref, vm, pods, None, what)

    @app.get("/api/vms/{cluster_id}/{node}/pods/{namespace}/{pod}/logs")
    def pod_logs(cluster_id: str, node: str, namespace: str, pod: str, container: Optional[str] = None,
                 tail_lines: Optional[int] = Query(TAIL_LINES, ge=1, le=MAX_TAIL_LINES), all: bool = False,
                 previous: bool = False, after: Optional[str] = Query(None, max_length=64)) -> dict:
        """A pod's log lines, with timestamps, as OpenLens' Logs tab shows them: the last tail_lines of one container
        (previous: its run before the last restart), the whole log (all), or only the lines after the line
        timestamped `after` (to follow it). Only for a pod the VM's last check saw on this VM."""
        ref = monitor.get_ref(cluster_id)
        if ref is None:
            raise HTTPException(404, "Unknown VM")
        vm = next((v for v in vms_of(latest(ref), detail=True) if v.node == (node if node != NO_NODE else None)), None)
        if vm is None:
            raise HTTPException(404, "Unknown VM")
        found = next((p for s in vm.services for p in s.pods if p.namespace == namespace and p.name == pod), None)
        if found is None or namespace in settings.exclude_namespaces:
            raise HTTPException(404, "Unknown pod: it was not on this VM at its last check.")
        if container is not None and found.containers and container not in {c.name for c in found.containers}:
            raise HTTPException(404, f"The pod has no container {container}.")
        try:
            result = read_logs(ref, settings, namespace, pod, container, None if all else tail_lines, previous, after)
        except LogsError as e:
            raise HTTPException(e.status, str(e))
        return result.model_dump()

    @app.get("/api/clusters/{cluster_id}", response_model=ClusterSnapshot)
    def cluster(cluster_id: str) -> ClusterSnapshot:
        ref = monitor.get_ref(cluster_id)
        if not ref:
            raise HTTPException(404, "Unknown cluster")
        return latest(ref)

    @app.get("/api/clusters/{cluster_id}/changes")
    def cluster_changes(cluster_id: str, since: Optional[str] = None, limit: int = Query(200, le=2000)):
        return store.changes(cluster_id, since, limit)

    @app.get("/api/clusters/{cluster_id}/history")
    def cluster_history(cluster_id: str, hours: float = Query(24, gt=0, le=24 * 31)):
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
        return store.status_history(cluster_id, since)

    @app.get("/api/changes")
    def all_changes(since: Optional[str] = None, limit: int = Query(100, le=2000)):
        names = {c.id: c.name for c in monitor.clusters}
        return [dict(c.model_dump(), cluster_name=names.get(c.cluster_id, c.cluster_id)) for c in store.changes(None, since, limit)]

    # ---- settings page

    def settings_view() -> dict:
        namespaces: set[str] = set(settings.exclude_namespaces) | set(settings.critical_namespaces)
        clusters = []
        for ref in monitor.clusters:
            snap = store.latest(ref.id)
            if snap:
                namespaces.update(s.namespace for s in snap.services)
            custom = settings.display_names.get(ref.id) or settings.display_names.get(ref.context) or ""
            clusters.append({"id": ref.id, "context": ref.context, "name": ref.name, "display_name": custom})
        return {
            "demo": demo,
            "can_save": local_only and not demo,
            "config_path": str(config_file),
            "values": {k: getattr(settings, k) for k in EDITABLE},
            "namespaces": sorted(namespaces),
            "clusters": clusters,
            "read_only": {
                "kubeconfigs": [] if demo else settings.kubeconfigs,
                "extra_path": settings.extra_path,
                "kubeconfig_dir": settings.kubeconfig_dir,
            },
        }

    @app.get("/api/settings")
    def get_settings() -> dict:
        return settings_view()

    @app.put("/api/settings")
    def put_settings(body: SettingsIn, request: Request) -> dict:
        """Applies the changes right away. With real clusters they are also saved to config.yaml;
        with demo data they last until the app restarts."""
        if not local_only:
            raise HTTPException(403, "Settings can only be changed when the app listens on 127.0.0.1.")
        if not request.headers.get("content-type", "").startswith("application/json"):
            raise HTTPException(415, "Send the settings as JSON.")
        updates = body.model_dump(exclude_none=True)
        for key in ("exclude_namespaces", "critical_namespaces"):
            if key in updates:
                updates[key] = sorted({n.strip() for n in updates[key] if n.strip()})
        if "display_names" in updates:
            names = dict(settings.display_names)
            refs = {r.id: r for r in monitor.clusters}
            for cid, name in updates["display_names"].items():
                ref = refs.get(cid)
                if ref is None:
                    raise HTTPException(400, f"Unknown VM: {cid}")
                names.pop(ref.context, None)  # one entry per VM, keyed by its id
                names.pop(cid, None)
                if name.strip():
                    names[cid] = name.strip()[:100]
            updates["display_names"] = names
        Settings(**{**settings.model_dump(), **updates})  # validates the combination
        for key, value in updates.items():
            if key == "interval_minutes":
                monitor.reschedule(value)
            else:
                setattr(settings, key, value)
        if "display_names" in updates:
            monitor.rediscover()
        if updates and not demo:
            save_config_values(config_file, updates)
            log.info("settings saved to %s: %s", config_file, ", ".join(updates))
        return dict(settings_view(), saved=bool(updates) and not demo)

    # ---- adding VMs from a kubeconfig

    def _kubeconfig_guard(request: Request) -> Path:
        if demo:
            raise HTTPException(409, "Adding VMs is not available with demo data. Start the app without --demo.")
        if not local_only:
            raise HTTPException(403, "Adding kubeconfigs from the browser only works when the app listens on 127.0.0.1.")
        if not request.headers.get("content-type", "").startswith("application/json"):
            raise HTTPException(415, "Send the kubeconfig as JSON.")
        return Path(settings.kubeconfig_dir)

    @app.post("/api/kubeconfigs/check", response_model=KubeconfigCheck)
    def check_kubeconfig(body: KubeconfigIn, request: Request) -> KubeconfigCheck:
        """Reads the kubeconfig and says which VMs it would add. Runs nothing, saves nothing."""
        kube_dir = _kubeconfig_guard(request)
        return inspect_kubeconfig(body.content, {c.context for c in monitor.clusters}, kube_dir)

    @app.post("/api/kubeconfigs")
    def add_kubeconfig(body: KubeconfigIn, request: Request) -> dict:
        """Saves the kubeconfig into the app's folder and checks the VMs it adds right away."""
        kube_dir = _kubeconfig_guard(request)
        check = inspect_kubeconfig(body.content, {c.context for c in monitor.clusters}, kube_dir)
        if not check.ok:
            raise HTTPException(400, " ".join(check.errors))
        path = save_kubeconfig(kube_dir, body.content, check, body.display_name)
        log.info("added kubeconfig %s (%d context(s))", path.name, len(check.contexts))
        monitor.rediscover()
        added = [c for c in monitor.clusters if Path(c.kubeconfig).resolve() == path.resolve()]
        return added_result(path, monitor.run_refs(added))

    def added_result(path: Path, snaps: list[ClusterSnapshot]) -> dict:
        """What adding a kubeconfig answers: its file, and the VMs in it with the result of their first check."""
        vms = [vm for snap in snaps for vm in vms_of(snap, evicted_limit=settings.evicted_unhealthy_count,
                                                         critical=settings.critical_namespaces)]
        return {
            "file": path.name,
            "vms": [{"key": v.key, "cluster_id": v.cluster_id, "node": v.node, "name": v.name, "status": v.status,
                     "reason": v.reason, "error": v.error} for v in vms],
        }

    # ---- adding VMs from Navify

    navify = Navify(settings, remember=not demo)  # demo data never reads or writes the saved token
    save_lock = threading.Lock()  # one kubeconfig saved (and the VM list rebuilt) at a time

    def known_vm_names() -> set[str]:
        names = {c.name for c in monitor.clusters} | {c.context for c in monitor.clusters}
        return names | set(load_names(Path(settings.kubeconfig_dir)).values())

    def navify_call(fn):
        try:
            return fn()
        except NavifyError as e:
            raise HTTPException(e.status, str(e))

    @app.post("/api/navify/edges")
    def navify_edges(request: Request) -> dict:
        """The Navify edges matching the name filters. Signs in first if needed (may open the browser)."""
        _kubeconfig_guard(request)
        edges = navify_call(lambda: navify.edges(known_vm_names()))
        return {
            "edges": [e.model_dump() for e in edges],
            "filters": settings.navify_name_filters,
            "api_url": settings.navify_api_url,
            "pasted_token": navify.using_pasted_token,
        }

    @app.get("/api/navify/status")
    def navify_status() -> dict:
        """Whether a token is in use, pasted now or saved by an earlier run (the Add VMs page then lists the VMs
        right away), and where Navify is. Says only yes or no about the token; the token never leaves the backend."""
        return {
            "pasted_token": navify.using_pasted_token,
            "token": navify.token_status().model_dump(),  # still accepted? expires when? (never the token)
            "api_url": settings.navify_api_url,
            "filters": settings.navify_name_filters,
            "available": not demo and local_only,  # adding VMs works here at all
        }

    @app.post("/api/navify/token")
    def navify_token(body: NavifyTokenIn, request: Request) -> dict:
        """Use a pasted token instead of signing in (saved in data/ for the next run); an empty token removes it
        and goes back to signing in."""
        _kubeconfig_guard(request)
        navify.set_token(body.token)
        return {"pasted_token": navify.using_pasted_token}

    def add_edge(edge_id: str, name: str, saved=lambda: None) -> dict:
        """Downloads one edge's kubeconfig from Navify (slow), saves it named after the edge and checks it.
        saved() is called once the VM is on the dashboard, before its first check."""
        kube_dir = Path(settings.kubeconfig_dir)
        content = navify.kubeconfig(edge_id)
        with save_lock:
            check = inspect_kubeconfig(content, {c.context for c in monitor.clusters}, kube_dir)
            if not check.ok:
                raise HTTPException(400, " ".join(check.errors))
            path = save_kubeconfig(kube_dir, content, check, name, edge_id=edge_id)
            log.info("added kubeconfig %s from Navify edge %s (%d context(s))", path.name, edge_id, len(check.contexts))
            monitor.rediscover()
            added = [c for c in monitor.clusters if Path(c.kubeconfig).resolve() == path.resolve()]
        saved()
        return added_result(path, monitor.run_refs(added))

    navify_jobs = Jobs(add_edge)

    def renew_file(path: Path, content: str, edge_id: str) -> None:
        """Writes a kubeconfig renewed from Navify over the old one, then checks its VMs again."""
        kube_dir = Path(settings.kubeconfig_dir)
        with save_lock:
            if not path.exists():
                raise NavifyError(f"kubeconfigs/{path.name} was removed while it was being renewed.", 410)
            check = inspect_kubeconfig(content)
            if not check.ok:
                raise NavifyError("Navify's new kubeconfig cannot be used: " + " ".join(check.errors))
            replace_kubeconfig(kube_dir, path, content, check, edge_id)
            monitor.rediscover()
            renewed = [c for c in monitor.clusters if Path(c.kubeconfig).resolve() == path.resolve()]
        monitor.run_refs(renewed)

    # Kubeconfigs from Navify expire (kubeconfig_lifetime_hours): renew them at start-up and while the app runs.
    renewer = None if demo else Renewer(settings, navify, renew_file)

    def after_check(ref, snap: ClusterSnapshot) -> None:
        """A VM that cannot be reached may only have an expired kubeconfig: ask Navify for a new one. The renewal runs
        in the renewer's own threads, so the check (and every other check) goes on without waiting for it."""
        if renewer and not snap.reachable:
            path = own_file(ref)
            if path:
                renewer.unreachable(path)

    monitor.on_checked = after_check

    @app.post("/api/navify/add")
    def navify_add(body: NavifyAddIn, request: Request) -> dict:
        """Adds one edge and answers when it is done (takes minutes). The UI uses /api/navify/jobs instead."""
        _kubeconfig_guard(request)
        return navify_call(lambda: add_edge(body.id, body.name))

    @app.get("/api/navify/jobs")
    def navify_jobs_list() -> list[dict]:
        """The edges being added in the background, and the ones that finished (until cleared)."""
        return [j.model_dump() for j in navify_jobs.all()]

    @app.post("/api/navify/jobs")
    def navify_jobs_start(body: NavifyJobsIn, request: Request) -> list[dict]:
        """Starts adding the edges in the background and answers right away; poll GET /api/navify/jobs."""
        _kubeconfig_guard(request)
        bad = [e.id for e in body.edges if not ID_RE.match(e.id)]
        if bad:
            raise HTTPException(400, f"Not a Navify edge id: {bad[0]}")
        return [j.model_dump() for j in navify_jobs.start([(e.id, e.name) for e in body.edges])]

    @app.delete("/api/navify/jobs")
    def navify_jobs_clear(request: Request) -> list[dict]:
        """Forgets the finished jobs (done or failed); jobs still running carry on."""
        _kubeconfig_guard(request)
        return [j.model_dump() for j in navify_jobs.clear_finished()]

    # ---- removing VMs

    @app.delete("/api/clusters/{cluster_id}")
    def remove_cluster(cluster_id: str, request: Request) -> dict:
        """Deletes the VM's kubeconfig file from the app's folder, with every VM in that file, and their history."""
        kube_dir = _kubeconfig_guard(request)
        with save_lock:
            ref = monitor.get_ref(cluster_id)
            if ref is None:
                raise HTTPException(404, "Unknown VM")
            path = own_file(ref)
            if path is None:
                raise HTTPException(400, f"{ref.kubeconfig} is not in the app's kubeconfigs folder, so the app does "
                                         "not remove it. Delete it there, or remove it from config.yaml.")
            gone = [c for c in monitor.clusters if own_file(c) == path]
            path.unlink(missing_ok=True)
            forget_source(kube_dir, path.name)
            monitor.rediscover()
            still = {c.context for c in monitor.clusters if Path(c.kubeconfig).resolve().parent == kube_dir.resolve()}
            forget_names(kube_dir, {c.context for c in gone} - still)
            for c in gone:
                store.forget(c.id)
        log.info("removed kubeconfig %s (%s)", path.name, ", ".join(c.id for c in gone))
        return {"file": path.name, "removed": [c.id for c in gone]}

    @app.post("/api/clusters/{cluster_id}/renew-kubeconfig")
    def renew_kubeconfig(cluster_id: str, request: Request) -> dict:
        """Gets the VM's kubeconfig from Navify again now, in the background (it can take minutes), whatever its
        expiry time says. Every VM of that kubeconfig file is checked again when the new one arrives. Poll the VM for
        kubeconfig_renewing, then kubeconfig_renew_result (or kubeconfig_renew_error)."""
        if renewer is None:
            raise HTTPException(409, "Renewing kubeconfigs is not available with demo data.")
        if not local_only:
            raise HTTPException(403, "Kubeconfigs can only be renewed when the app listens on 127.0.0.1.")
        if not request.headers.get("content-type", "").startswith("application/json"):
            raise HTTPException(415, "Send the request as JSON.")
        ref = monitor.get_ref(cluster_id)
        if ref is None:
            raise HTTPException(404, "Unknown VM")
        path = own_file(ref)
        if path is None:
            raise HTTPException(400, f"{ref.kubeconfig} is not in the app's kubeconfigs folder, so the app does not "
                                     "renew it.")
        state = renewer.states().get(path.name)
        if state is None or not state.edge_id:
            raise HTTPException(400, f"kubeconfigs/{path.name} does not name a Navify edge, so it cannot be renewed. "
                                     "Add the VM again from Navify.")
        started = renewer.renew_now(path)
        return {"file": path.name, "started": started, "renewing": True}

    @app.post("/api/refresh")
    def refresh(cluster: Optional[str] = None) -> dict:
        # Sync endpoint: FastAPI runs it in a worker thread, so the event loop stays free.
        if cluster:
            snap = monitor.run_one(cluster)
            if snap is None:
                raise HTTPException(404, "Unknown cluster")
            return {"checked": 1}
        return {"checked": len(monitor.run_all())}

    # ---- UI
    if FRONTEND_DIST.is_dir():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            file = (FRONTEND_DIST / path).resolve()
            if path and file.is_file() and FRONTEND_DIST.resolve() in file.parents:
                return FileResponse(file)
            return FileResponse(FRONTEND_DIST / "index.html")

    return app
