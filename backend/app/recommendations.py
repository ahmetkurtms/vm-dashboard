"""Recommendations: what to do about each problem on a VM.

What is wrong is decided in code (health.py). What to *do* about it lives in recommendations.yaml,
which the team edits: each rule matches a problem and gives a title, the evidence ("why") and the
steps, with ready-to-paste commands. The file is re-read when it changes, so no restart is needed.

A rule can `explain` other rules. When DiskPressure explains the evicted and unschedulable pods on
the same VM, the page shows one root cause with those as its consequences, not 20 separate problems.

Steps may carry an `action` (an id, a runner such as kubectl or azure-devops, and parameters). The app
does not run actions yet; they are passed through so buttons and automation can be added later.
"""

from __future__ import annotations

import logging
import re
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Literal, Optional, Union
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field, ValidationError

from .health import parse_quantity
from .models import NodeInfo, PodInfo, ServiceInfo, KubeEvent

log = logging.getLogger(__name__)

Severity = Literal["critical", "warning", "info"]
Level = Literal["vm", "node", "service", "pod"]
SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}
LIST_LIMIT = 5  # how many names a {pods} / {services} list shows before "and N more"


# ---------------------------------------------------------------- the rule file

class StepSpec(BaseModel, extra="forbid"):
    text: str
    command: Union[str, dict[str, str], None] = None  # a dict picks by OS: {talos: ..., default: ...}
    when: dict[str, str] = Field(default_factory=dict)  # only show the step if these variables match
    destructive: bool = False
    action: Optional[dict[str, Any]] = None  # reserved for automation buttons; not run by the app


class RuleSpec(BaseModel, extra="forbid"):
    id: str
    level: Level
    match: dict[str, Any] = Field(default_factory=dict)
    severity: Severity = "warning"
    title: str
    why: list[str] = Field(default_factory=list)
    steps: list[StepSpec] = Field(default_factory=list)
    explains: list[str] = Field(default_factory=list)
    group_by: Literal["vm", "service", "pod"] = "service"  # pod rules: one card per VM, service or pod
    docs: Optional[str] = None


class RuleFile(BaseModel, extra="forbid"):
    rules: list[RuleSpec]


class Catalog:
    """recommendations.yaml, re-read when it changes. A broken edit keeps the last good rules and reports why."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.rules: list[RuleSpec] = []
        self.error: Optional[str] = None
        self._mtime: Optional[float] = None
        self._lock = threading.Lock()

    def get(self) -> tuple[list[RuleSpec], Optional[str]]:
        with self._lock:
            try:
                mtime = self.path.stat().st_mtime
            except OSError:
                self.rules, self._mtime = [], None
                self.error = f"Recommendations file not found: {self.path}"
                return self.rules, self.error
            if mtime != self._mtime:
                self._mtime = mtime
                try:
                    self.rules = load_rules(self.path.read_text(encoding="utf-8"))
                    self.error = None
                except (OSError, ValueError) as e:
                    self.error = f"{self.path.name} has an error, using the last good version: {e}"
                    log.warning(self.error)
            return self.rules, self.error


def load_rules(text: str) -> list[RuleSpec]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"not valid YAML ({e})") from None
    try:
        rules = RuleFile.model_validate(data).rules
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(x) for x in first["loc"])
        raise ValueError(f"{where}: {first['msg']}") from None
    ids = [r.id for r in rules]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"duplicate rule ids: {', '.join(dupes)}")
    for r in rules:
        for key, value in r.match.items():
            if isinstance(value, str):
                try:
                    re.compile(value)
                except re.error as e:
                    raise ValueError(f"rule {r.id}: match.{key} is not a valid pattern ({e})") from None
    return rules


# ---------------------------------------------------------------- output

class Step(BaseModel):
    text: str
    command: Optional[str] = None
    destructive: bool = False
    action: Optional[dict[str, Any]] = None


class Recommendation(BaseModel):
    key: str  # unique on the VM
    rule: str
    severity: Severity
    level: Level
    title: str
    why: list[str] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    services: list[str] = Field(default_factory=list)  # service ids it is about
    pods: list[str] = Field(default_factory=list)  # namespace/name
    docs: Optional[str] = None
    explained: list["Recommendation"] = Field(default_factory=list)  # consequences of this root cause


# ---------------------------------------------------------------- facts the rules match on

def _pod_reason(p: PodInfo) -> str:
    r = p.reason or ""
    m = re.fullmatch(r"Starting \((.+)\)", r)
    return m.group(1) if m else r


def _workload_ref(kind: str, name: str) -> str:
    return f"{kind.lower()}/{name}"


def _human_bytes(n: Optional[float]) -> Optional[str]:
    if n is None:
        return None
    for unit, size in (("TiB", 2**40), ("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
        if abs(n) >= size:
            return f"{n / size:.1f} {unit}"
    return f"{n:.0f} B"


def _names(items: list[str]) -> str:
    items = list(dict.fromkeys(items))
    if len(items) <= LIST_LIMIT:
        return ", ".join(items)
    return f"{', '.join(items[:LIST_LIMIT])} and {len(items) - LIST_LIMIT} more"


EVICTION_RE = re.compile(
    r"low on resource: ([\w.-]+)\.\s*Threshold quantity: ([^,]+), available: ([^.\s]+)", re.IGNORECASE)
USING_RE = re.compile(r"Container (\S+) was using (\S+?),", re.IGNORECASE)


def _eviction_vars(evicted: list[PodInfo]) -> dict[str, str]:
    """From the kubelet's eviction messages: how much free space/memory it wants, and how much there was."""
    out: dict[str, str] = {}
    heavy: list[tuple[float, str]] = []
    for p in sorted(evicted, key=lambda p: p.created_at or "", reverse=True):  # newest first
        msg = p.message or ""
        m = EVICTION_RE.search(msg)
        if m:
            resource, threshold, available = m.groups()
            kind = "disk" if "storage" in resource or "fs" in resource else "memory" if "memory" in resource else None
            if kind and f"{kind}_threshold" not in out:
                t, a = parse_quantity(threshold.strip()), parse_quantity(available.strip())
                if t is not None and a is not None:
                    out[f"{kind}_threshold"] = _human_bytes(t) or ""
                    out[f"{kind}_available"] = _human_bytes(a) or ""
                    if t > a:
                        out[f"{kind}_to_free"] = _human_bytes(t - a) or ""
        for c, used in USING_RE.findall(msg):
            q = parse_quantity(used)
            if q:
                heavy.append((q, f"{p.name} ({c}: {_human_bytes(q)})"))
    if heavy:
        out["heaviest_evicted"] = _names([label for _, label in sorted(heavy, reverse=True)])
    return out


def _kubectl(kubeconfig: Optional[str], context: str) -> str:
    if not kubeconfig or kubeconfig.startswith("("):  # demo
        return f'kubectl --context "{context}"'
    return f'kubectl --kubeconfig "{kubeconfig}" --context "{context}"'


def _matches(match: dict[str, Any], facts: dict[str, Any]) -> bool:
    """strings are patterns (case-insensitive, anywhere: use ^...$ for exact), numbers are minimums, booleans exact."""
    for key, want in match.items():
        have = facts.get(key)
        if isinstance(want, bool):
            if bool(have) != want:
                return False
        elif isinstance(want, (int, float)):
            if have is None or not isinstance(have, (int, float)) or have < want:
                return False
        elif want is None:
            if have is not None:
                return False
        else:
            if have is None or not re.search(str(want), str(have), re.IGNORECASE):
                return False
    return True


VAR_RE = re.compile(r"\{(\w+)\}")  # only {name}: no attribute access, so the file cannot reach into Python


def _fill(template: str, vars: dict[str, Any], missing: Optional[str] = "<{}>") -> Optional[str]:
    """Replaces {name}. With missing=None, returns None if a variable is unknown (the line is skipped)."""
    gone = False

    def sub(m: re.Match) -> str:
        nonlocal gone
        v = vars.get(m.group(1))
        if v is None or v == "":
            gone = True
            return missing.format(m.group(1)) if missing else ""
        return str(v)

    out = VAR_RE.sub(sub, template)
    return None if gone and missing is None else out


def _pick_command(cmd: Union[str, dict[str, str], None], os_image: str) -> Optional[str]:
    if cmd is None or isinstance(cmd, str):
        return cmd
    os_l = (os_image or "").lower()
    for key, value in cmd.items():
        if key != "default" and key.lower() in os_l:
            return value
    return cmd.get("default")


# ---------------------------------------------------------------- the engine

class VMContext(BaseModel):
    """What the engine needs to know about one VM."""

    name: str
    status: str
    reason: Optional[str] = None
    error: Optional[str] = None
    reachable: bool = True
    context: str
    kubeconfig: Optional[str] = None
    server: Optional[str] = None
    node: Optional[NodeInfo] = None
    services: list[ServiceInfo] = Field(default_factory=list)
    fleet_versions: dict[str, str] = Field(default_factory=dict)
    fleet_digests: dict[str, str] = Field(default_factory=dict)
    events: list[KubeEvent] = Field(default_factory=list)


def recommend(vm: VMContext, rules: list[RuleSpec], usage_warning_percent: float = 90) -> list[Recommendation]:
    node = vm.node
    os_image = (node.os_image if node else None) or ""
    server = urlparse(vm.server) if vm.server else None
    pods_all = [p for s in vm.services for p in s.pods]
    base: dict[str, Any] = {
        "vm": vm.name,
        "context": vm.context,
        "kubeconfig": vm.kubeconfig,
        "kubectl": _kubectl(vm.kubeconfig, vm.context),
        "server": vm.server,
        "server_host": server.hostname if server else None,
        "server_port": (server.port or (443 if server.scheme == "https" else 80)) if server else None,
        "node": node.name if node else None,
        "ip": (node.internal_ip if node else None),
        "os": os_image or None,
        "error": vm.error,
        "reason": vm.reason,
        "cpu_percent": f"{node.cpu_percent:.0f}" if node and node.cpu_percent is not None else None,
        "memory_percent": f"{node.memory_percent:.0f}" if node and node.memory_percent is not None else None,
        "disk_size": _human_bytes(node.disk_capacity_bytes) if node else None,
        "usage_warning_percent": f"{usage_warning_percent:.0f}",
        **_eviction_vars([p for p in pods_all if p.status == "evicted"]),
    }
    svc_of = {(p.namespace, p.name): s for s in vm.services for p in s.pods}
    pod_events: dict[tuple[str, str], list[KubeEvent]] = {}
    for e in sorted(vm.events, key=lambda e: e.last_seen or "", reverse=True):  # newest first
        if e.type == "Warning" and e.object_kind == "Pod" and e.object_name:
            pod_events.setdefault((e.namespace or "", e.object_name), []).append(e)

    # (rule, group key) -> matched targets
    found: dict[tuple[str, str], dict[str, Any]] = {}
    order = {r.id: i for i, r in enumerate(rules)}

    def add(rule: RuleSpec, group: str, vars: dict[str, Any], service: Optional[ServiceInfo] = None,
            pod: Optional[PodInfo] = None) -> None:
        entry = found.setdefault((rule.id, group), {"rule": rule, "vars": vars, "services": [], "pods": []})
        if service and service.id not in entry["services"]:
            entry["services"].append(service.id)
        if pod:
            entry["pods"].append(pod)

    by_level: dict[str, list[RuleSpec]] = {}
    for r in rules:
        by_level.setdefault(r.level, []).append(r)

    # VM (cluster-level: unreachable, auth...)
    vm_facts = {"status": vm.status, "reason": vm.reason, "error": vm.error, "reachable": vm.reachable}
    for r in by_level.get("vm", []):
        if _matches(r.match, vm_facts):
            add(r, "vm", dict(base))

    # node
    if node:
        failing = [c for c in node.conditions if not c.ok]
        node_facts = {
            "name": node.name, "status": node.status, "reason": node.reason, "os": os_image,
            "condition": " ".join(c.type for c in failing), "cordoned": node.unschedulable,
            "taints": " ".join(node.taints), "cpu_percent": node.cpu_percent, "memory_percent": node.memory_percent,
            "high_cpu": node.cpu_percent is not None and node.cpu_percent >= usage_warning_percent,
            "high_memory": node.memory_percent is not None and node.memory_percent >= usage_warning_percent,
        }
        for r in by_level.get("node", []):
            if _matches(r.match, node_facts):
                vars = dict(base)
                pattern = r.match.get("condition")
                cond = next((c for c in failing if isinstance(pattern, str) and re.search(pattern, c.type, re.I)),
                            failing[0] if failing else None)
                if cond:
                    vars.update(condition=cond.type, condition_message=cond.message)
                add(r, "node", vars)

    # services
    for s in vm.services:
        usual_v, usual_d = vm.fleet_versions.get(s.id), vm.fleet_digests.get(s.id)
        facts = {
            "namespace": s.namespace, "name": s.name, "kind": s.kind, "status": s.status, "reason": s.reason,
            "version_drift": bool(usual_v and s.version != usual_v),
            "build_drift": bool(usual_v and s.version == usual_v and usual_d and s.image_digest and s.image_digest != usual_d),
            "mixed_builds": s.mixed_builds, "pull_failed": s.pods_pull_failed,
        }
        for r in by_level.get("service", []):
            if _matches(r.match, facts):
                vars = {**base, **_service_vars(s), "usual_version": usual_v, "usual_digest": usual_d}
                add(r, "vm" if r.group_by == "vm" else s.id, vars, service=s)

    # pods: the first matching rule wins (more specific rules come first in the file)
    for p in pods_all:
        if p.status == "healthy" and not (p.reason or "").startswith("Starting ("):
            continue
        s = svc_of.get((p.namespace, p.name))
        if s and s.kind in ("CronJob", "Job") and s.status == "healthy":
            continue  # an old failed run; the newest run is fine
        events = pod_events.get((p.namespace, p.name), [])
        facts = {
            "namespace": p.namespace, "name": p.name, "service": s.name if s else None, "kind": s.kind if s else None,
            "status": p.status, "reason": _pod_reason(p), "phase": p.phase,
            # the pod's own message plus its warning events (the registry's answer to a failed pull is there)
            "message": " ".join(filter(None, [p.message, *(e.message for e in events)])) or None,
            "last_termination": " ".join(c.last_termination_reason or "" for c in p.containers).strip() or None,
            "image_status": p.image_status, "restarts": p.restarts,
        }
        for r in by_level.get("pod", []):
            if _matches(r.match, facts):
                group = "vm" if r.group_by == "vm" else (s.id if s and r.group_by == "service" else f"{p.namespace}/{p.name}")
                if (r.id, group) not in found:
                    vars = {**base, **(_service_vars(s) if s else {}), **_pod_vars(p),
                            "event": events[0].message if events else None}
                    add(r, group, vars, service=s, pod=p)
                else:
                    add(r, group, {}, service=s, pod=p)
                break

    recs: dict[tuple[str, str], Recommendation] = {}
    for (rule_id, group), entry in found.items():
        recs[(rule_id, group)] = _build(entry, group, os_image)

    # root causes: a rule that explains others takes them under it
    nested: set[tuple[str, str]] = set()
    for key, rec in sorted(recs.items(), key=lambda kv: order[kv[0][0]]):
        if key in nested:
            continue
        explains = set(entry_rule(found, key).explains)
        for other_key, other in recs.items():
            if other_key != key and other_key[0] in explains and other_key not in nested:
                rec.explained.append(other)
                nested.add(other_key)

    top = [r for k, r in recs.items() if k not in nested]
    top.sort(key=lambda r: (SEVERITY_RANK[r.severity], -len(r.explained), order[r.rule]))
    for r in top:
        r.explained.sort(key=lambda x: (SEVERITY_RANK[x.severity], order[x.rule]))
    return top


def entry_rule(found: dict, key: tuple[str, str]) -> RuleSpec:
    return found[key]["rule"]


def _service_vars(s: ServiceInfo) -> dict[str, Any]:
    return {
        "service": s.name, "namespace": s.namespace, "kind": s.kind,
        "workload_ref": _workload_ref(s.kind, s.name), "version": s.version,
        "digest": s.image_digest, "image": s.images[0] if s.images else None,
        "builds_note": s.builds_note,
    }


def _pod_vars(p: PodInfo) -> dict[str, Any]:
    main = [c for c in p.containers if not c.init]
    bad = next((c for c in main if not c.ready), main[0] if main else None)
    m = USING_RE.search(p.message or "")
    return {
        "pod": p.name, "namespace": p.namespace, "message": p.message, "pod_reason": _pod_reason(p),
        "restarts": p.restarts, "version": p.version, "image": p.images[0] if p.images else None,
        "container": (bad.name if bad else None) or (m.group(1) if m else None),
        "memory_limit": bad.memory_limit if bad else None,
        "memory_request": bad.memory_request if bad else None,
        "running_image": bad.running_image if bad else None,
    }


def _build(entry: dict[str, Any], group: str, os_image: str) -> Recommendation:
    rule: RuleSpec = entry["rule"]
    vars = dict(entry["vars"])
    pods: list[PodInfo] = entry["pods"]
    if pods:
        names = [p.name for p in pods]
        namespaces = Counter(p.namespace for p in pods)
        vars.update(count=len(pods), pods=_names(names), namespaces=_names(list(namespaces)))
        vars.setdefault("namespace", namespaces.most_common(1)[0][0])
    services = [sid.split("/")[-1] for sid in entry["services"]]
    if services:
        vars["services"] = _names(services)
        vars["service_count"] = len(set(services))

    steps = []
    for st in rule.steps:
        if st.when and not _matches(st.when, vars):
            continue
        cmd = _pick_command(st.command, os_image)
        steps.append(Step(
            text=_fill(st.text, vars) or "",
            command=_fill(cmd, vars) if cmd else None,
            destructive=st.destructive,
            action=_fill_action(st.action, vars),
        ))
    return Recommendation(
        key=f"{rule.id}:{group}",
        rule=rule.id,
        severity=rule.severity,
        level=rule.level,
        title=_fill(rule.title, vars) or rule.title,
        why=[line for t in rule.why if (line := _fill(t, vars, missing=None))],
        steps=steps,
        services=list(entry["services"]),
        pods=[f"{p.namespace}/{p.name}" for p in pods],
        docs=rule.docs,
    )


def _fill_action(action: Optional[dict[str, Any]], vars: dict[str, Any]) -> Optional[dict[str, Any]]:
    if not action:
        return None
    out: dict[str, Any] = {}
    for k, v in action.items():
        if isinstance(v, str):
            out[k] = _fill(v, vars)
        elif isinstance(v, dict):
            out[k] = {kk: _fill(vv, vars) if isinstance(vv, str) else vv for kk, vv in v.items()}
        else:
            out[k] = v
    return out


def count_all(recs: list[Recommendation]) -> int:
    return sum(1 + count_all(r.explained) for r in recs)

