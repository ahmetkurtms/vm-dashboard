"""Works out a service's / pod's version and which image build it runs.

The version is the main container's image tag (registry/app:1.2.0.3675723 -> 1.2.0.3675723), as OpenLens
shows it. Only when the image has no usable tag (none, `latest`, or a bare digest) does a version label decide.
The build is the image digest the VM actually pulled (status.containerStatuses[].imageID).
"""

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


def explicit_tag(image: Optional[str]) -> Optional[str]:
    """The tag written in the image reference, or None (no tag / digest only)."""
    if not image or image.startswith("sha256:"):  # a bare image id, as containerd sometimes reports
        return None
    last = image.partition("@")[0].rsplit("/", 1)[-1]
    return last.rsplit(":", 1)[1] if ":" in last else None


def image_digest(image_id: Optional[str]) -> Optional[str]:
    """docker-pullable://r/app@sha256:ab.. , r/app@sha256:ab.. or sha256:ab.. -> sha256:ab.."""
    if not image_id:
        return None
    i = image_id.find("sha256:")
    return image_id[i:] if i >= 0 else None


# Container "waiting" reasons that mean the image could not be pulled.
PULL_FAILED_REASONS = {
    "ErrImagePull", "ImagePullBackOff", "InvalidImageName", "ErrImageNeverPull",
    "RegistryUnavailable", "SignatureValidationFailed", "ImageInspectError",
}


def image_status(spec_image: Optional[str], running_image: Optional[str], image_id: Optional[str],
                 state: str, reason: Optional[str]) -> str:
    """pulled | failed | mismatch (runs another tag than the spec asks for) | pulling | unknown"""
    if state == "waiting" and reason in PULL_FAILED_REASONS:
        return "failed"
    if image_id or state in ("running", "terminated"):
        want, have = explicit_tag(spec_image), explicit_tag(running_image)
        if want and have and want != have:
            return "mismatch"
        return "pulled"
    if state == "waiting":
        return "pulling"
    return "unknown"


IMAGE_SEVERITY = {"pulled": 0, "unknown": 1, "pulling": 2, "mismatch": 3, "failed": 4}


def _version(images: list[str], *label_sets: Optional[dict]) -> Optional[str]:
    tag = explicit_tag(images[0]) if images else None
    if tag and tag != "latest":
        return tag
    return _label_version(*label_sets) or (image_tag(images[0]) if images else None)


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
    return _version(images, (pod.get("metadata") or {}).get("labels")), images


def workload_version(obj: dict) -> tuple[Optional[str], list[str]]:
    spec = obj.get("spec") or {}
    template = spec.get("template") or ((spec.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}
    images = _main_images(template.get("spec"))
    return _version(images, (obj.get("metadata") or {}).get("labels"), (template.get("metadata") or {}).get("labels")), images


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
