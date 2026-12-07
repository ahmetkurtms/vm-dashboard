"""Deleting pods: the one thing the dashboard changes on a cluster.

Mostly finished pods (evicted, succeeded, failed); the VM page can also delete one chosen pod, or every pod of a
namespace, whatever their state (kinds=None). A running pod that a Deployment, StatefulSet... owns is started
again by it, so deleting it restarts it; a pod nothing owns is gone for good.

A finished pod has already stopped: an evicted one was killed by the kubelet (its controller started a
replacement), a succeeded one ran to the end (e.g. a Job's), a failed one ended with an error. What is left is a
record that stays until someone removes it. Pods are removed the way OpenLens removes them: with an
Eviction (POST .../pods/<name>/eviction, policy/v1), not a DELETE. For a pod that has already stopped, Kubernetes
skips the disruption budget check and simply deletes it. So the permission needed is the same as OpenLens':
`create` on `pods/eviction`.

Unlike OpenLens, each pod is read again just before, and removed only if it is still finished in one of the
ways asked for (evicted, succeeded, failed), unless any pod was asked for; the eviction
carries the pod's uid, so a newer pod that got the same name (a StatefulSet's) is never hit. A running pod is
removed only when any pod was asked for, and a disruption budget can still refuse it (as with kubectl drain).
"""

from __future__ import annotations

import json
import logging
from typing import Callable, Collection, Literal, Optional

from kubernetes import client
from kubernetes.client.exceptions import ApiException
from pydantic import BaseModel

from .clusters import ClusterRef
from .collector import _err
from .config import Settings

log = logging.getLogger(__name__)

MAX_PODS = 1000  # per request

Outcome = Literal["deleted", "gone", "skipped", "forbidden", "failed"]
# How a pod finished: the kinds of pods that can be deleted
FinishedKind = Literal["evicted", "succeeded", "failed"]
FINISHED_KINDS: tuple[FinishedKind, ...] = ("evicted", "succeeded", "failed")


class PodDeleteResult(BaseModel):
    namespace: str
    name: str
    outcome: Outcome  # gone: it was already deleted (counts as done)
    detail: Optional[str] = None


# (ref, settings, [(namespace, name)], kinds) -> one result per pod; each is deleted only if it finished as one of
# kinds (None: any pod, running ones too)
DeletePods = Callable[[ClusterRef, Settings, list[tuple[str, str]], Optional[Collection[FinishedKind]]],
                      list[PodDeleteResult]]


def finished_kind(phase: Optional[str], reason: Optional[str]) -> Optional[FinishedKind]:
    """evicted | succeeded | failed for a pod that has stopped for good; None for one still running or starting."""
    if phase == "Failed":
        return "evicted" if reason == "Evicted" else "failed"
    if phase == "Succeeded":
        return "succeeded"
    return None


def pod_kind(pod: dict) -> Optional[FinishedKind]:
    st = pod.get("status") or {}
    return finished_kind(st.get("phase"), st.get("reason"))


def why_not(pod: Optional[dict], namespace: str, excluded: set[str],
            kinds: Optional[Collection[FinishedKind]] = ("evicted",)) -> Optional[tuple[Outcome, str]]:
    """Why this pod must not be deleted (None: delete it). `pod` None: it no longer exists. kinds None: any pod."""
    if namespace in excluded:
        return "skipped", "its namespace is hidden in the settings"
    if pod is None:
        return "gone", "already deleted"
    if kinds is None:
        return None
    kind = pod_kind(pod)
    if kind is None:
        return "skipped", "it is no longer finished"
    if kind not in kinds:
        return "skipped", "its status changed"
    return None


def _api_error(e: ApiException, action: str) -> tuple[Outcome, str]:
    if e.status == 404:
        return "gone", "already deleted"
    if e.status == 403:
        return "forbidden", f"the kubeconfig's user may not {action} pods in this namespace"
    if e.status == 409:  # the uid precondition failed: a new pod has this name now
        return "skipped", "a new pod with the same name replaced it"
    if e.status == 429:  # a disruption budget blocks it (only for pods still running)
        return "failed", "its disruption budget (PodDisruptionBudget) does not allow it right now"
    return "failed", _err(e)


def _eviction(name: str, ns: str, uid: Optional[str]) -> client.V1Eviction:
    """What OpenLens sends to remove a pod, plus the uid it must still have."""
    return client.V1Eviction(
        api_version="policy/v1", kind="Eviction", metadata=client.V1ObjectMeta(name=name, namespace=ns),
        delete_options=client.V1DeleteOptions(preconditions=client.V1Preconditions(uid=uid)) if uid else None,
    )


def delete_pods(ref: ClusterRef, settings: Settings, pods: list[tuple[str, str]],
                kinds: Optional[Collection[FinishedKind]] = ("evicted",)) -> list[PodDeleteResult]:
    """Removes the given pods on the cluster with an Eviction (as OpenLens does), each only if it has still
    finished as one of `kinds` (evicted, succeeded, failed); kinds None: whatever its state, running too. Raises
    when the cluster cannot be reached at all (bad kubeconfig, login plugin failed)."""
    excluded = set(settings.exclude_namespaces)
    timeout = settings.request_timeout_seconds
    out: list[PodDeleteResult] = []
    with ref.api_client() as api:
        core = client.CoreV1Api(api)
        for ns, name in pods:
            result = lambda outcome, detail=None: out.append(  # noqa: E731
                PodDeleteResult(namespace=ns, name=name, outcome=outcome, detail=detail))
            if ns in excluded:
                result(*why_not(None, ns, excluded))
                continue
            try:
                pod = json.loads(core.read_namespaced_pod(name, ns, _preload_content=False, _request_timeout=timeout).data)
            except ApiException as e:
                result(*_api_error(e, "read"))
                continue
            except Exception as e:
                result("failed", _err(e))
                continue
            reason = why_not(pod, ns, excluded, kinds)
            if reason:
                result(*reason)
                continue
            uid = (pod.get("metadata") or {}).get("uid")
            try:  # the response is a Status, not an Eviction: leave it unparsed
                core.create_namespaced_pod_eviction(name, ns, body=_eviction(name, ns, uid),
                                                    _preload_content=False, _request_timeout=timeout)
            except ApiException as e:
                result(*_api_error(e, "evict"))
                continue
            except Exception as e:
                result("failed", _err(e))
                continue
            result("deleted")
    return out


delete_evicted = delete_pods  # its first name, when only evicted pods could be deleted
