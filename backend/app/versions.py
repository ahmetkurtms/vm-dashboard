"""Works out a service's / pod's version: a version label if there is one, else the main image tag."""

from __future__ import annotations

from collections import Counter
from typing import Iterable, Optional

VERSION_LABELS = ("app.kubernetes.io/version", "version", "app.version", "appVersion")
# Sidecars that should not decide a pod's version.
SIDECARS = {"istio-proxy", "linkerd-proxy", "envoy", "vault-agent", "cloud-sql-proxy", "cloudsql-proxy", "fluent-bit"}


def image_tag(image: Optional[str]) -> Optional[str]:
    """registry:5000/team/app:1.2.3@sha256:... -> 1.2.3 ; app@sha256:abcd... -> abcd...(12) ; app -> latest"""
    if not image:
        return None
    name, _, digest = image.partition("@")
    last = name.rsplit("/", 1)[-1]  # a ':' before the last '/' is a registry port, not a tag
    if ":" in last:
        return last.rsplit(":", 1)[1]
    if digest:
        return digest.split(":")[-1][:12]
    return "latest"


def _label_version(*label_sets: Optional[dict]) -> Optional[str]:
    for labels in label_sets:
        for key in VERSION_LABELS:
            if labels and labels.get(key):
                return str(labels[key])
    return None


def _main_images(pod_spec: Optional[dict]) -> list[str]:
    containers = (pod_spec or {}).get("containers") or []
    main = [c for c in containers if c.get("name") not in SIDECARS] or containers
    return [c.get("image", "") for c in main if c.get("image")]


def pod_version(pod: dict) -> tuple[Optional[str], list[str]]:
    images = _main_images(pod.get("spec"))
    labels = (pod.get("metadata") or {}).get("labels")
    return _label_version(labels) or (image_tag(images[0]) if images else None), images


def workload_version(obj: dict) -> tuple[Optional[str], list[str]]:
    spec = obj.get("spec") or {}
    template = spec.get("template") or ((spec.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}
    images = _main_images(template.get("spec"))
    version = _label_version((obj.get("metadata") or {}).get("labels"), (template.get("metadata") or {}).get("labels"))
    return version or (image_tag(images[0]) if images else None), images


def most_common(values: Iterable[Optional[str]]) -> Optional[str]:
    counts = Counter(v for v in values if v)
    if not counts:
        return None
    best = max(counts.values())
    return sorted(v for v, n in counts.items() if n == best)[0]


def majority(values: Iterable[Optional[str]]) -> Optional[str]:
    """The version more VMs run than any other one, or None on a tie (e.g. 2 VMs on 2 versions):
    then no VM can be called the odd one out."""
    counts = Counter(v for v in values if v).most_common(2)
    if not counts or (len(counts) == 2 and counts[0][1] == counts[1][1]):
        return None
    return counts[0][0]
