"""Demo mode: a simulated fleet of VMs, each a one-node cluster running the same simulation project.

Nothing here talks to Kubernetes. It builds the raw JSON a real cluster would return and feeds it
through the same rules as a real check (collector.build_snapshot), so the demo shows exactly what
real problems would look like. A few VMs have problems that start at set times before the app
started, so the history strip and change log have something to show:

  sim-vm-02  terrain-service is on the right version, but pulled a different image build (tag re-pushed)
  sim-vm-03  memory pressure -> evicted pods, a pod stuck Pending
  sim-vm-04  bad rollout of physics-engine 2.5.0-rc1 -> CrashLoopBackOff, mixed versions
  sim-vm-05  disk pressure -> evicted pod, database not ready
  sim-vm-06  unreachable (API timeout)
  sim-vm-07  healthy, but still on the previous project version (older Software / Language Pack Version too)
  sim-vm-08  comms-gateway 2.4.2 cannot be pulled (ImagePullBackOff); api-gateway OOMKilled once
  sim-vm-09  last nightly report job failed
  sim-vm-10  cordoned for maintenance; execution-engine scaled to 0 (listed greyed, not counted)

Deleting evicted pods works here too, but only pretends: the pods are hidden until the app restarts.
"""

from __future__ import annotations

import hashlib
import math
import random
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from .clusters import ClusterRef
from .collector import RawState, Unreachable, build_snapshot, new_snapshot
from .config import Settings
from .health import utcnow
from .models import ClusterSnapshot
from .podactions import PodDeleteResult, why_not
from .store import Store

PROJECT = "simulation"
NAMESPACE = "team-autocu"  # the project's namespace, as on the real VMs (the VM page shows it by default)
PROJECT_VERSION = "2.4.1"
REGISTRY = "registry.sim.local/simulation"
K8S_VERSION = "v1.29.6+k3s1"


@dataclass(frozen=True)
class Svc:
    name: str
    kind: str  # Deployment | StatefulSet | DaemonSet | CronJob
    replicas: int
    cpu_m: int  # typical usage per pod
    mem_mi: int
    image: Optional[str] = None  # full image without tag; None -> project registry
    version: Optional[str] = None  # None -> project version
    namespace: str = NAMESPACE


SOFTWARE_VERSION = "1.2.0.3675723"  # automation-system-management: "Software Version" on the VM page
LANGUAGE_PACK_VERSION = "3.8.0.1204"  # static-content-server: "Language Pack Version"
# sim-vm-07 is still on the previous release
PREVIOUS = {"automation-system-management": "1.1.9.3600112", "static-content-server": "3.7.2.1150"}

SERVICES = [
    Svc("automation-system-management", "Deployment", 2, 230, 640, version=SOFTWARE_VERSION),
    Svc("static-content-server", "Deployment", 1, 20, 96, version=LANGUAGE_PACK_VERSION),
    Svc("api-gateway", "Deployment", 2, 140, 380),
    Svc("web-ui", "Deployment", 2, 25, 120),
    Svc("sim-orchestrator", "Deployment", 1, 320, 900),
    Svc("scenario-manager", "Deployment", 2, 90, 450),
    Svc("physics-engine", "Deployment", 3, 1450, 2300),
    Svc("terrain-service", "Deployment", 2, 260, 1800),
    Svc("entity-tracker", "Deployment", 2, 410, 1100),
    Svc("sensor-simulator", "Deployment", 3, 620, 1500),
    Svc("comms-gateway", "Deployment", 2, 180, 300),
    Svc("weather-model", "Deployment", 1, 540, 1300),
    Svc("replay-recorder", "StatefulSet", 1, 150, 700),
    Svc("results-db", "StatefulSet", 1, 380, 2600, image="docker.io/library/postgres", version="15.6"),
    Svc("message-broker", "StatefulSet", 1, 210, 900, image="docker.io/library/rabbitmq", version="3.12.13-management"),
    Svc("telemetry-agent", "DaemonSet", 1, 40, 90),
    Svc("report-generator", "CronJob", 0, 0, 0),
    Svc("node-exporter", "DaemonSet", 1, 15, 40, image="quay.io/prometheus/node-exporter", version="v1.8.1",
        namespace="monitoring"),
    Svc("coredns", "Deployment", 1, 8, 30, image="rancher/mirrored-coredns-coredns", version="1.10.1",
        namespace="kube-system"),
    Svc("metrics-server", "Deployment", 1, 12, 45, image="rancher/mirrored-metrics-server", version="v0.7.0",
        namespace="kube-system"),
]


@dataclass(frozen=True)
class DemoVM:
    name: str
    ip: str
    cores: int
    mem_gi: int
    cpu_base: float  # typical usage %
    mem_base: float


VMS = [
    DemoVM("sim-vm-01", "10.40.0.11", 16, 64, 41, 55),
    DemoVM("sim-vm-02", "10.40.0.12", 16, 64, 84, 61),
    DemoVM("sim-vm-03", "10.40.0.13", 16, 48, 47, 72),
    DemoVM("sim-vm-04", "10.40.0.14", 16, 64, 52, 58),
    DemoVM("sim-vm-05", "10.40.0.15", 16, 64, 36, 49),
    DemoVM("sim-vm-06", "10.40.0.16", 16, 64, 44, 66),
    DemoVM("sim-vm-07", "10.40.0.17", 12, 48, 39, 57),
    DemoVM("sim-vm-08", "10.40.0.18", 16, 64, 45, 60),
    DemoVM("sim-vm-09", "10.40.0.19", 16, 64, 33, 51),
    DemoVM("sim-vm-10", "10.40.0.20", 16, 64, 12, 34),
]

_ALPHABET = "bcdfghjklmnpqrstvwxz2456789"


def _h(seed: str, n: int) -> str:
    digest = hashlib.sha1(seed.encode()).digest()
    return "".join(_ALPHABET[b % len(_ALPHABET)] for b in digest[:n])


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def demo_refs() -> list[ClusterRef]:
    return [ClusterRef(id=vm.name, name=vm.name, kubeconfig="(demo)", context=vm.name, server=f"https://{vm.ip}:6443")
            for vm in VMS]


class _Builder:
    """Builds the raw state of one VM at one moment."""

    def __init__(self, vm: DemoVM, at: datetime, t0: datetime):
        self.vm, self.at, self.t0 = vm, at, t0
        self.raw = RawState(server_version="v1.28.9+k3s1" if vm.name == "sim-vm-07" else K8S_VERSION)
        # every namespace, as the API lists them: some have no workloads (and no events) at all
        self.raw.namespaces = sorted({s.namespace for s in SERVICES} | {"default", "kube-public", "kube-node-lease", "cert-manager"})
        self.raw.workloads = {"Deployment": [], "StatefulSet": [], "DaemonSet": [], "CronJob": []}
        self.raw.metrics_available = True
        self.rng = random.Random(f"{vm.name}-{int(at.timestamp()) // 60}")
        self.raw.latency_ms = self.rng.randint(4, 30)
        self.booted = t0 - timedelta(days=6, hours=VMS.index(vm) * 3)
        self.by_workload: dict[tuple[str, str], list[dict]] = {}

    # minutes since an incident that started `start` minutes before the app started (<0: not yet)
    def since(self, start: float) -> float:
        return (self.at - (self.t0 - timedelta(minutes=start))).total_seconds() / 60

    def active(self, start: float) -> bool:
        return self.since(start) >= 0

    def started_at(self, start: float) -> datetime:
        return self.t0 - timedelta(minutes=start)

    def wobble(self, phase: float, amp: float) -> float:
        return amp * math.sin(self.at.timestamp() / 1800 + phase)

    # ---- objects

    def node(self, pressure: tuple[str, ...] = (), cpu_pct: Optional[float] = None, mem_pct: Optional[float] = None,
             cordoned: bool = False) -> None:
        vm = self.vm
        conds = [{"type": "Ready", "status": "True", "reason": "KubeletReady", "message": "kubelet is posting ready status"}]
        for t in ("MemoryPressure", "DiskPressure", "PIDPressure"):
            bad = t in pressure
            conds.append({
                "type": t, "status": "True" if bad else "False",
                "reason": f"Kubelet{'Has' if bad else 'HasNo'}{t.replace('Pressure', '')}Pressure" if t != "PIDPressure" else
                ("KubeletHasInsufficientPID" if bad else "KubeletHasSufficientPID"),
                "message": f"kubelet has {t.replace('Pressure', '').lower()} pressure" if bad else "",
            })
        self.raw.nodes.append({
            "metadata": {"name": vm.name, "creationTimestamp": _iso(self.booted - timedelta(days=40)),
                         "labels": {"node-role.kubernetes.io/control-plane": "true", "node-role.kubernetes.io/master": "true"}},
            "spec": {"unschedulable": cordoned},
            "status": {
                "conditions": conds,
                "allocatable": {"cpu": str(vm.cores), "memory": f"{vm.mem_gi}Gi"},
                "addresses": [{"type": "InternalIP", "address": vm.ip}, {"type": "Hostname", "address": vm.name}],
                "nodeInfo": {"kubeletVersion": self.raw.server_version, "osImage": "Ubuntu 22.04.4 LTS"},
            },
        })
        cpu = min(99.0, cpu_pct if cpu_pct is not None else vm.cpu_base + self.wobble(VMS.index(vm), 4))
        mem = min(99.0, mem_pct if mem_pct is not None else vm.mem_base + self.wobble(VMS.index(vm) + 1, 2))
        self.raw.node_usage[vm.name] = {"usage": {"cpu": f"{int(vm.cores * 10 * cpu)}m",
                                                  "memory": f"{int(vm.mem_gi * 1024 * mem / 100)}Mi"}}

    def image(self, s: Svc, version: str) -> str:
        return f"{s.image or f'{REGISTRY}/{s.name}'}:{version}"

    def image_id(self, s: Svc, version: str) -> str:
        """The digest the VM pulled. On sim-vm-02 terrain-service's tag was re-pushed: same tag, other build."""
        seed = self.image(s, version) + ("#repushed" if self.vm.name == "sim-vm-02" and s.name == "terrain-service" else "")
        repo = self.image(s, version).rsplit(":", 1)[0]
        return f"{repo}@sha256:{hashlib.sha256(seed.encode()).hexdigest()}"

    def labels(self, s: Svc, version: str) -> dict:
        lab = {"app.kubernetes.io/name": s.name, "app.kubernetes.io/version": version}
        if s.namespace == NAMESPACE:
            lab["app.kubernetes.io/part-of"] = PROJECT
        return lab

    def workload(self, s: Svc, version: str) -> dict:
        tmpl = {"metadata": {"labels": self.labels(s, version)},
                "spec": {"containers": [{"name": s.name, "image": self.image(s, version)}]}}
        obj = {"metadata": {"name": s.name, "namespace": s.namespace, "labels": self.labels(s, version)}, "spec": {}, "status": {}}
        if s.kind == "CronJob":
            obj["spec"] = {"schedule": "5 * * * *", "jobTemplate": {"spec": {"template": tmpl}}}
        else:
            obj["spec"] = {"template": tmpl}
            if s.kind != "DaemonSet":
                obj["spec"]["replicas"] = s.replicas
        self.raw.workloads[s.kind].append(obj)
        return obj

    def pod(self, s: Svc, name: str, owner: tuple[str, str], version: str, created: datetime, *, phase: str = "Running",
            ready: bool = True, restarts: int = 0, waiting: Optional[tuple[str, str]] = None,
            terminated: Optional[tuple[str, int]] = None, last_reason: Optional[str] = None,
            status_reason: Optional[str] = None, message: Optional[str] = None,
            conditions: Optional[list] = None, node: Optional[str] = "") -> dict:
        if waiting:
            state = {"waiting": {"reason": waiting[0], "message": waiting[1]}}
        elif terminated:
            state = {"terminated": {"reason": terminated[0], "exitCode": terminated[1]}}
        elif phase == "Running":
            state = {"running": {"startedAt": _iso(created)}}
        else:
            state = {"waiting": {"reason": "ContainerCreating"}}
        cs = {"name": s.name, "image": self.image(s, version), "ready": ready, "restartCount": restarts, "state": state}
        if "running" in state or "terminated" in state or (waiting and waiting[0] == "CrashLoopBackOff"):
            cs["imageID"] = self.image_id(s, version)  # pulled; a pod that cannot pull has no imageID
        if last_reason:
            cs["lastState"] = {"terminated": {"reason": last_reason, "exitCode": 137 if last_reason == "OOMKilled" else 1}}
        status: dict = {"phase": phase, "containerStatuses": [] if phase == "Failed" and status_reason == "Evicted" else [cs]}
        if phase == "Pending" and conditions:
            status["containerStatuses"] = []
        if status_reason:
            status["reason"] = status_reason
        if message:
            status["message"] = message
        if conditions:
            status["conditions"] = conditions
        p = {
            "metadata": {"name": name, "namespace": s.namespace, "creationTimestamp": _iso(created),
                         "labels": self.labels(s, version),
                         "ownerReferences": [{"kind": owner[0], "name": owner[1], "controller": True}]},
            "spec": {"nodeName": self.vm.name if node == "" else node,
                     "containers": [{"name": s.name, "image": self.image(s, version),
                                     "imagePullPolicy": "IfNotPresent" if s.image else "Always"}]},
            "status": status,
        }
        self.raw.pods.append(p)
        self.by_workload.setdefault((s.namespace, s.name), []).append(p)
        if phase == "Running":
            f = 1 + self.rng.uniform(-0.15, 0.15)
            self.raw.pod_usage[(s.namespace, name)] = (s.cpu_m * f, s.mem_mi * 2**20 * f)
        return p

    def replicaset(self, s: Svc, version: str) -> str:
        rs = f"{s.name}-{_h(f'{s.name}:{version}', 10)}"
        self.raw.replicasets.append({"metadata": {"name": rs, "namespace": s.namespace,
                                                  "ownerReferences": [{"kind": "Deployment", "name": s.name, "controller": True}]}})
        return rs

    def event(self, reason: str, kind: str, name: str, ns: Optional[str], message: str, count: int = 1,
              minutes_ago: float = 2, type: str = "Warning") -> None:
        if minutes_ago > 60:  # Kubernetes drops events after about an hour
            return
        self.raw.events.append({
            "type": type, "reason": reason, "message": message, "count": count,
            "lastTimestamp": _iso(self.at - timedelta(minutes=minutes_ago)),
            "involvedObject": {"kind": kind, "name": name, "namespace": ns},
            "metadata": {"namespace": ns or "default", "name": f"{name}.{_h(reason + name, 8)}"},
        })

    def finish(self) -> RawState:
        def is_ready(p: dict) -> bool:
            cs = (p["status"].get("containerStatuses") or [{}])[0]
            return p["status"]["phase"] == "Running" and cs.get("ready", False)

        for kind, objs in self.raw.workloads.items():
            for obj in objs:
                pods = self.by_workload.get((obj["metadata"]["namespace"], obj["metadata"]["name"]), [])
                ready = sum(is_ready(p) for p in pods)
                if kind in ("Deployment", "StatefulSet"):
                    obj["status"] = {"readyReplicas": ready, "replicas": len(pods)}
                elif kind == "DaemonSet":
                    obj["status"] = {"desiredNumberScheduled": 1, "numberReady": ready}
        return self.raw


def _project_version(vm: DemoVM, s: Svc) -> str:
    if vm.name == "sim-vm-07" and s.name in PREVIOUS:
        return PREVIOUS[s.name]
    if s.version:
        return s.version
    return "2.3.8" if vm.name == "sim-vm-07" else PROJECT_VERSION


def build_raw(vm: DemoVM, at: datetime, t0: datetime) -> RawState:
    b = _Builder(vm, at, t0)
    v = vm.name

    # ---- unreachable VM
    if v == "sim-vm-06" and b.active(35):
        raise Unreachable(
            "API server unreachable",
            f"HTTPSConnectionPool(host='{vm.ip}', port=6443): Max retries exceeded with url: /version "
            f"(Caused by ConnectTimeoutError(<urllib3.connection.HTTPSConnection>, 'Connection to {vm.ip} timed out. "
            "(connect timeout=10)'))",
        )

    # ---- node
    pressure: tuple[str, ...] = ()
    mem_pct = cpu_pct = None
    if v == "sim-vm-03" and b.active(150):
        pressure, mem_pct = ("MemoryPressure",), 94 + b.wobble(0, 1.5)
    if v == "sim-vm-05" and b.active(240):
        pressure = ("DiskPressure",)
    if v == "sim-vm-06" and -180 <= b.since(35) < 0:  # memory crept from 70% to 95% in the 3 h before it went down
        mem_pct = 70 + 25 * (1 + b.since(35) / 180)
    b.node(pressure, cpu_pct, mem_pct, cordoned=(v == "sim-vm-10" and b.active(90)))
    if pressure:
        memory = pressure[0] == "MemoryPressure"
        b.event("EvictionThresholdMet", "Node", v, None, f"Attempting to reclaim {'memory' if memory else 'ephemeral-storage'}",
                count=int(b.since(150 if memory else 240) / 5) + 1, minutes_ago=1)
        if not memory:
            b.event("FreeDiskSpaceFailed", "Node", v, None,
                    "Failed to garbage collect required amount of images. Attempted to free 4.2GB, but only found 0 bytes eligible to free.",
                    count=int(b.since(240) / 5) + 1, minutes_ago=3)

    # ---- services
    for s in SERVICES:
        version = _project_version(vm, s)
        steady = b.booted + timedelta(minutes=SERVICES.index(s) * 2)

        if s.kind == "Deployment":
            rollout_bad = (v == "sim-vm-04" and s.name == "physics-engine" and b.active(60)) or (
                v == "sim-vm-08" and s.name == "comms-gateway" and b.active(20))
            new_version = {"physics-engine": "2.5.0-rc1", "comms-gateway": "2.4.2"}.get(s.name) if rollout_bad else None
            b.workload(s, new_version or version)
            rs = b.replicaset(s, version)
            keep = s.replicas - 1 if rollout_bad and s.name == "physics-engine" else s.replicas
            for i in range(keep):
                created = steady
                restarts, last_reason = 0, None
                if v == "sim-vm-08" and s.name == "api-gateway" and i == 0:
                    restarts, last_reason = (3 if b.active(10) else 2), "OOMKilled"
                if v == "sim-vm-03" and s.name == "sensor-simulator" and b.active(150):
                    created = b.started_at(150) + timedelta(minutes=1 + i)
                if v == "sim-vm-05" and s.name == "entity-tracker" and i == 0 and b.active(240):
                    created = b.started_at(240) + timedelta(minutes=2)
                pod_name = f"{rs}-{_h(f'{v}{rs}{i}{created}', 5)}"
                if v == "sim-vm-03" and s.name == "weather-model" and b.active(60):
                    b.pod(s, pod_name, ("ReplicaSet", rs), version, b.started_at(60) + timedelta(minutes=1),
                          phase="Pending", ready=False, node=None, conditions=[{
                              "type": "PodScheduled", "status": "False", "reason": "Unschedulable",
                              "message": "0/1 nodes are available: 1 node(s) had untolerated taint "
                                         "{node.kubernetes.io/memory-pressure: }. preemption: 0/1 nodes are available: "
                                         "1 Preemption is not helpful for scheduling."}])
                    continue
                b.pod(s, pod_name, ("ReplicaSet", rs), version, created, restarts=restarts, last_reason=last_reason)

            if new_version:
                new_rs = b.replicaset(s, new_version)
                b.event("ScalingReplicaSet", "Deployment", s.name, s.namespace,
                        f"Scaled up replica set {new_rs} to 1", minutes_ago=b.since(60 if s.name == "physics-engine" else 20),
                        type="Normal")
                pod_name = f"{new_rs}-{_h(v + new_rs, 5)}"
                if s.name == "physics-engine":
                    n = 1 + int(b.since(60) / 5)
                    b.pod(s, pod_name, ("ReplicaSet", new_rs), new_version, b.started_at(60), ready=False, restarts=n,
                          waiting=("CrashLoopBackOff", f"back-off 5m0s restarting failed container={s.name} pod={pod_name}"),
                          last_reason="Error")
                    b.event("BackOff", "Pod", pod_name, s.namespace,
                            f"Back-off restarting failed container {s.name} in pod {pod_name}", count=n * 3)
                else:
                    b.pod(s, pod_name, ("ReplicaSet", new_rs), new_version, b.started_at(20), phase="Pending", ready=False,
                          waiting=("ImagePullBackOff", f'Back-off pulling image "{b.image(s, new_version)}"'))
                    b.event("Failed", "Pod", pod_name, s.namespace,
                            f'Failed to pull image "{b.image(s, new_version)}": rpc error: code = NotFound desc = '
                            f"failed to pull and unpack image: manifest unknown", count=int(b.since(20) / 2) + 1)

            # evicted leftovers (stay until someone deletes them)
            if v == "sim-vm-03" and s.name == "sensor-simulator" and b.active(150):
                for i in range(2):
                    b.pod(s, f"{rs}-{_h(f'evicted{v}{i}', 5)}", ("ReplicaSet", rs), version, steady, phase="Failed",
                          status_reason="Evicted", ready=False,
                          message="The node was low on resource: memory. Threshold quantity: 100Mi, available: 84Mi. "
                                  f"Container {s.name} was using 2104Mi, request is 1Gi, has larger consumption of memory.")
                if b.since(150) < 15:
                    b.event("Evicted", "Pod", f"{rs}-{_h(f'evicted{v}0', 5)}", s.namespace,
                            "The node was low on resource: memory.", minutes_ago=max(0.5, b.since(150) - 1))
            if v == "sim-vm-03" and s.name == "weather-model" and b.active(60):
                b.pod(s, f"{rs}-{_h(f'evicted{v}w', 5)}", ("ReplicaSet", rs), version, steady, phase="Failed",
                      status_reason="Evicted", ready=False,
                      message="The node was low on resource: memory. Threshold quantity: 100Mi, available: 91Mi. "
                              f"Container {s.name} was using 1688Mi, request is 1Gi.")
                b.event("FailedScheduling", "Pod", f"{rs}-{_h(f'{v}{rs}0{steady}', 5)}", s.namespace,
                        "0/1 nodes are available: 1 node(s) had untolerated taint {node.kubernetes.io/memory-pressure: }.",
                        count=int(b.since(60) / 5) + 1, minutes_ago=1)
            if v == "sim-vm-05" and s.name == "entity-tracker" and b.active(240):
                # evictions pile up while the disk stays full: one more every 20 min, up to 12
                for i in range(min(12, 1 + int(b.since(240) / 20))):
                    b.pod(s, f"{rs}-{_h(f'evicted{v}{i or ""}', 5)}", ("ReplicaSet", rs), version, steady, phase="Failed",
                          status_reason="Evicted", ready=False,
                          message="The node was low on resource: ephemeral-storage. Threshold quantity: 4Gi, available: 3112Mi. "
                                  f"Container {s.name} was using 6Gi, request is 0, has larger consumption of ephemeral-storage.")

        elif s.kind == "StatefulSet":
            b.workload(s, version)
            for i in range(s.replicas):
                name = f"{s.name}-{i}"
                if v == "sim-vm-05" and s.name == "results-db" and b.active(30):
                    b.pod(s, name, ("StatefulSet", s.name), version, steady, ready=False, restarts=1)
                    b.event("Unhealthy", "Pod", name, s.namespace,
                            'Readiness probe failed: psql: error: could not write to file "pg_wal/xlogtemp.31": No space left on device',
                            count=int(b.since(30) / 1) * 2 + 1, minutes_ago=0.5)
                else:
                    b.pod(s, name, ("StatefulSet", s.name), version, steady)

        elif s.kind == "DaemonSet":
            b.workload(s, version)
            b.pod(s, f"{s.name}-{_h(v + s.name, 5)}", ("DaemonSet", s.name), version, b.booted)

        elif s.kind == "CronJob":
            b.workload(s, version)
            # hourly at :05; keep the last 3 runs
            last = b.at.replace(minute=5, second=0, microsecond=0)
            if last > b.at:
                last -= timedelta(hours=1)
            for k in range(3):
                run = last - timedelta(hours=k)
                job = f"{s.name}-{int(run.timestamp() // 60)}"
                b.raw.jobs.append({"metadata": {"name": job, "namespace": s.namespace,
                                                "ownerReferences": [{"kind": "CronJob", "name": s.name, "controller": True}]}})
                failed = v == "sim-vm-09" and k == 0 and run >= b.started_at(45)
                b.pod(s, f"{job}-{_h(job + v, 5)}", ("Job", job), version, run,
                      phase="Failed" if failed else "Succeeded", ready=False,
                      terminated=("Error", 1) if failed else ("Completed", 0),
                      message="Job has reached the specified backoff limit" if failed else None)
                pod = f"{job}-{_h(job + v, 5)}"
                ago = (b.at - run).total_seconds() / 60
                b.event("SuccessfulCreate", "Job", job, s.namespace, f"Created pod: {pod}", minutes_ago=ago, type="Normal")
                b.event("Scheduled", "Pod", pod, s.namespace, f"Successfully assigned {s.namespace}/{pod} to {v}",
                        minutes_ago=ago, type="Normal")
                b.event("Pulled", "Pod", pod, s.namespace,
                        f'Container image "{b.image(s, version)}" already present on machine', minutes_ago=ago, type="Normal")
                b.event("Started", "Pod", pod, s.namespace, f"Started container {s.name}", minutes_ago=ago, type="Normal")
                if not failed:
                    b.event("Completed", "Job", job, s.namespace, "Job completed", minutes_ago=max(0.5, ago - 1), type="Normal")
                if failed:
                    b.event("BackoffLimitExceeded", "Job", job, s.namespace, "Job has reached the specified backoff limit",
                            minutes_ago=min(10, max(0.5, (b.at - run).total_seconds() / 60 - 2)))

    if v == "sim-vm-10" and b.active(90):
        b.event("NodeNotSchedulable", "Node", v, None, f"Node {v} status is now: NodeNotSchedulable", minutes_ago=1,
                type="Normal")
    if v == "sim-vm-10":  # stopped for the maintenance: the Deployment is kept but scaled to 0, so nothing runs
        engine = Svc("execution-engine", "Deployment", 0, 0, 0)
        b.workload(engine, _project_version(vm, engine))
    return b.finish()


class DemoFleet:
    """Owns the demo timeline (anchored at app start) and produces snapshots."""

    def __init__(self, t0: Optional[datetime] = None):
        self.t0 = t0 or utcnow()
        self._vms = {vm.name: vm for vm in VMS}
        # pods deleted from the dashboard (fake: nothing is sent anywhere); they stay gone until the app restarts
        self._deleted: dict[str, set[tuple[str, str]]] = {}
        self._lock = threading.Lock()

    def refs(self, _settings: Optional[Settings] = None) -> list[ClusterRef]:
        return demo_refs()

    def _raw(self, vm_id: str, at: datetime) -> RawState:
        raw = build_raw(self._vms[vm_id], at, self.t0)
        with self._lock:
            gone = set(self._deleted.get(vm_id, ()))
        if gone:
            raw.pods = [p for p in raw.pods if (p["metadata"]["namespace"], p["metadata"]["name"]) not in gone]
        return raw

    def delete_evicted(self, ref: ClusterRef, settings: Settings, pods: list[tuple[str, str]]) -> list[PodDeleteResult]:
        """The demo's stand-in for podactions.delete_evicted: same checks, but it only hides the pods."""
        raw = self._raw(ref.id, utcnow())  # raises Unreachable for a VM that is down, like a real cluster
        live = {(p["metadata"]["namespace"], p["metadata"]["name"]): p for p in raw.pods}
        excluded = set(settings.exclude_namespaces)
        out = []
        for ns, name in pods:
            reason = why_not(live.get((ns, name)), ns, excluded)
            if reason is None:
                with self._lock:
                    self._deleted.setdefault(ref.id, set()).add((ns, name))
            outcome, detail = reason or ("deleted", None)
            out.append(PodDeleteResult(namespace=ns, name=name, outcome=outcome, detail=detail))
        return out

    def collect(self, ref: ClusterRef, settings: Settings, prev: Optional[ClusterSnapshot] = None,
                at: Optional[datetime] = None) -> ClusterSnapshot:
        at = at or utcnow()
        snap = new_snapshot(ref, at)
        rng = random.Random(f"{ref.id}{int(at.timestamp())}")
        try:
            build_snapshot(snap, self._raw(ref.id, at), settings, prev)
            snap.duration_ms = rng.randint(700, 2400)
        except Unreachable as e:
            snap.reason, snap.error = e.reason, e.error
            snap.duration_ms = int(settings.request_timeout_seconds * 1000) + rng.randint(5, 60)
        return snap

    def seed_history(self, store: Store, settings: Settings, hours: float = 24) -> None:
        """Fills the store with checks every interval over the past `hours`, as if the app had been running."""
        step = timedelta(minutes=settings.interval_minutes)
        n = int(hours * 60 / settings.interval_minutes)
        for ref in self.refs():
            prev = None
            for k in range(n, 0, -1):
                snap = self.collect(ref, settings, prev, at=self.t0 - k * step)
                store.save(snap)
                prev = snap
