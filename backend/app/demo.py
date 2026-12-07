"""Demo mode: a simulated fleet shaped after checks of a real one: 12 VMs, each a one-node Talos cluster.

The services, namespaces, versions, resource use and problems follow what live checks of a real fleet found, so
the demo looks like a live test. Everything that would identify the real fleet is made up: VM and node names,
cluster IDs, IP addresses, the registry and the image digests.

Every VM runs the same edge platform (Flux, Cilium, monitoring, cert-manager, operators... in the navify-anywhere-*
and team-edgeplatformcore-* namespaces) and the team's application in team-autocu: about 100 services and 110 to
330 pods on 8 cores, 23 GiB of memory and a 98 GiB disk (Talos v1.10.7, Kubernetes v1.33.3). As on the real VMs:
  - thanos-sidecar restarts every hour: a CronJob restarts it and it exits cleanly, so that is not a warning
  - kube-controller-manager and kube-scheduler restarted a few times when the VM booted
  - execution-engine is scaled to 0 (no pods, so not listed)
  - Completed pods of navify-anywhere-operator (and a few others) are left over from earlier restarts
  - a steady "Unable to retrieve some image pull secrets" warning for kernel-edge-agent

Nothing here talks to Kubernetes. It builds the raw JSON a real cluster would return and feeds it through the same
rules as a real check (collector.build_snapshot), so the demo shows exactly what real problems would look like.
Problems start at set times before the app started, so the history strip and change log have something to show:

  eu-vm-autocu-4101  healthy
  eu-vm-autocu-4102  management-ui pulled another image build under the same tag (the tag was re-pushed)
  eu-vm-autocu-4103  DiskPressure for 5 h: ~100 evicted pods (most rejected as they arrived), pods stuck Pending
  eu-vm-autocu-4104  had DiskPressure 20 to 14 h ago: 104 evicted pods left behind (10 or more: unhealthy)
  eu-vm-autocu-4105  iam-idp (Keycloak) in CrashLoopBackOff for 14 h
  eu-vm-autocu-4106  team-autocu reinstalled 50 min ago: a database secret is missing, services not ready, one crashing
  eu-vm-autocu-4107  still on the previous release (older layout: automation-system-management is a Deployment)
  eu-vm-autocu-4108  simulator 1.2.0.3675723 cannot be pulled (ImagePullBackOff; the rollout is stuck after 10 min);
                     an admission policy blocks test-nginx (no pods, so not listed); ultracu-prometheus-server was OOMKilled 10 min ago
  eu-vm-autocu-4109  rhapsody cannot be scheduled (not enough CPU); the last regenerate-management-token run failed
  eu-vm-autocu-4110  cordoned for maintenance; regenerate-management-token suspended
  lab-autocu01       bigger VM (45 GiB, 479 GiB disk) with only the platform installed
  lab-autocu02       unreachable for 35 min: the API server answers 403 Forbidden

Deleting finished pods (evicted, succeeded, failed) works here too, but only pretends: the pods are hidden until
the app restarts.
"""

from __future__ import annotations

import hashlib
import math
import random
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Collection, Optional

from .clusters import ClusterRef
from .collector import RawState, Unreachable, build_snapshot, new_snapshot
from .config import Settings
from .health import utcnow
from .models import ClusterSnapshot
from .podactions import FinishedKind, PodDeleteResult, why_not
from .podlogs import TAIL_LINES, LogLines, LogsError, line_time
from .store import Store

PROJECT = "autocu"
NAMESPACE = "team-autocu"  # the team's namespace, as on the real VMs (the VM page shows it by default)
K8S_VERSION = "v1.33.3"
OS_IMAGE = "Talos (v1.10.7)"
REGISTRY = "registry.example.com"
PLATFORM = f"{REGISTRY}/edge/platform"  # images of the navify-anywhere-* platform
CORE = f"{REGISTRY}/edge/core-services"  # team-edgeplatformcore-*
LNI = f"{REGISTRY}/edge/lni"
TEAM = f"{REGISTRY}/dev/nxa-acu"  # the team's own images
MIRROR = f"{REGISTRY}/edge/nxa-acu"  # third-party images the team uses (Grafana, Loki...)
PULL_SECRET = "edge-pull-secret-dev-only"

SOFTWARE_VERSION = "1.2.0.3675723"  # automation-system-management: "Software Version" on the VM page
LANGUAGE_PACK_VERSION = "1.2.0.3675895"  # static-content-server: "Language Pack Version"
NEW_SIMULATOR = "1.2.0.3675723"  # the simulator build eu-vm-autocu-4108 cannot pull

D, SS, DS, CJ, PG, JOB = "Deployment", "StatefulSet", "DaemonSet", "CronJob", "Cluster", "Job"


@dataclass(frozen=True)
class Svc:
    ns: str
    name: str
    kind: str  # Deployment | StatefulSet | DaemonSet | CronJob | Cluster (a CloudNativePG database) | Job
    image: str  # repository, without the tag
    version: str
    cpu_m: float = 0  # typical use of one pod
    mem_mi: float = 20
    replicas: int = 1
    containers: tuple[str, ...] = ()  # main containers; the first decides the version (default: the service's name)
    inits: tuple[str, ...] = ()
    mem_limit: Optional[str] = None
    on: str = "base"  # which VMs run it: one of DemoVM.has
    schedule: Optional[str] = None  # CronJob ...
    every: int = 0  # ... minutes between runs (0: none in the demo's time) ...
    offset: int = 0  # ... minutes into that period ...
    keep: int = 0  # ... and how many finished runs keep their pod (the others are removed once done)

    @property
    def main(self) -> tuple[str, ...]:
        return self.containers or (self.name,)


def _maker(base: str):
    def make(ns: str, name: str, kind: str, image: str, version: str, cpu: float = 0, mem: float = 20, **kw) -> Svc:
        return Svc(ns, name, kind, f"{base}/{image}", version, cpu, mem, **kw)
    return make


P, C, L, T, M = _maker(PLATFORM), _maker(CORE), _maker(LNI), _maker(TEAM), _maker(MIRROR)
MON = "navify-anywhere-monitoring"
IAM = "team-edgeplatformcore-iam-system"
OBS = "team-edgeplatformcore-observability-system"
PGOP = "team-edgeplatformcore-postgresql-cluster-operator"
RMQOP = "team-edgeplatformcore-rabbitmq-cluster-operator"
S3 = "team-edgeplatformcore-s3"
KERNEL = "team-infinity--kernel"
LNIENV = "team-lni-environment"
RADID = "team-lni-radid"
TOOL = "team-autocu-tool"
WAIT_KC = ("wait-for-keycloak-config-job",)

SERVICES = [
    # ---- the edge platform: on every VM
    P("flux-system", "helm-controller", D, "fluxcd/helm-controller", "v1.3.0", 12, 103, containers=("manager",)),
    P("flux-system", "kustomize-controller", D, "fluxcd/kustomize-controller", "v1.6.0", 5, 92, containers=("manager",)),
    P("flux-system", "notification-controller", D, "fluxcd/notification-controller", "v1.6.0", 0, 34, containers=("manager",)),
    P("flux-system", "source-controller", D, "fluxcd/source-controller", "v1.6.1", 8, 78, containers=("manager",)),
    P("kube-system", "cilium", DS, "isovalent/cilium", "v1.17.8-cee.1", 43, 241, containers=("cilium-agent",),
      inits=("config", "apply-sysctl-overwrites", "mount-bpf-fs", "clean-cilium-state", "install-cni-binaries")),
    P("kube-system", "cilium-envoy", DS, "isovalent/cilium-envoy", "v1.17.8-cee.1", 3, 53),
    P("kube-system", "cilium-operator", D, "isovalent/operator-generic", "v1.17.8-cee.1", 1, 53),
    P("kube-system", "coredns", D, "coredns/coredns", "v1.12.2", 2, 28, replicas=2),
    P("kube-system", "coredns-k8s-gateway", D, "k8s-gateway/k8s_gateway", "1.5.2", 0, 22, containers=("k8s-gateway",)),
    P("kube-system", "hubble-generate-certs", CJ, "isovalent/certgen", "v1.17.8-cee.1", containers=("certgen",),
      schedule="0 0 1 */4 *"),
    P("kube-system", "hubble-generate-certs", JOB, "isovalent/certgen", "v1.17.8-cee.1", containers=("certgen",), on="jobs"),
    P("kube-system", "hubble-relay", D, "isovalent/hubble-relay", "v1.17.8-cee.1", 0, 26),
    P("kube-system", "hubble-ui", D, "isovalent/hubble-ui-backend", "v1.3.5", 0, 21, containers=("backend", "frontend")),
    P("kube-system", "kube-proxy", DS, "kube-proxy", K8S_VERSION, 0, 31),
    P("kube-system", "tetragon", DS, "isovalent/hubble-export-stdout", "v1.0.4", 27, 981, containers=("export-stdout", "tetragon")),
    P("kube-system", "tetragon-operator", D, "isovalent/tetragon-operator", "v1.16.0", 0, 28),
    P("navify-anywhere-cert-manager", "cert-manager", D, "jetstack/cert-manager-controller", "v1.18.2", 0, 32,
      containers=("cert-manager-controller",)),
    P("navify-anywhere-cert-manager", "cert-manager-cainjector", D, "jetstack/cert-manager-cainjector", "v1.18.2", 0, 52),
    P("navify-anywhere-cert-manager", "cert-manager-webhook", D, "jetstack/cert-manager-webhook", "v1.18.2", 0, 20),
    P("navify-anywhere-eso", "external-secrets-operator", D, "external-secrets/external-secrets", "v0.16.2", 0, 35,
      containers=("external-secrets",)),
    P("navify-anywhere-eso", "external-secrets-operator-cert-controller", D, "external-secrets/external-secrets", "v0.16.2",
      0, 41, containers=("cert-controller",)),
    P("navify-anywhere-eso", "external-secrets-operator-webhook", D, "external-secrets/external-secrets", "v0.16.2", 0, 26,
      containers=("webhook",)),
    P("navify-anywhere-generic-device-plugin", "generic-device-plugin", DS, "squat/generic-device-plugin",
      "5b2e8c17d04f9a3e61c7b0d82f4a95e3c6d1b07a", 0, 6),
    P("navify-anywhere-kube-replicator", "replicator-kubernetes-replicator", D, "mittwald/kubernetes-replicator", "v2.12.0",
      0, 21, containers=("kubernetes-replicator",)),
    P("navify-anywhere-local-path-storage", "local-path-provisioner", D, "rancher/local-path-provisioner", "v0.0.31", 0, 19),
    P("navify-anywhere-metallb", "metallb-controller", D, "metallb/controller", "v0.14.9", 0, 58, containers=("controller",)),
    P("navify-anywhere-metallb", "metallb-speaker", DS, "metallb/speaker", "v0.14.9", 10, 73,
      containers=("speaker", "frr", "frr-metrics", "reloader"), inits=("cp-frr-files", "cp-reloader", "cp-metrics")),
    P(MON, "alertmanager-kube-prometheus-stack-alertmanager", SS, "prometheus/alertmanager", "v0.27.0", 0, 35,
      containers=("alertmanager", "config-reloader"), inits=("init-config-reloader",)),
    P(MON, "kube-prometheus-stack-grafana", D, "kiwigrid/k8s-sidecar", "1.26.1", 1, 149,
      containers=("grafana-sc-dashboard", "grafana"), inits=("grafana-init-sc-datasources",)),
    P(MON, "kube-prometheus-stack-kube-state-metrics", D, "kube-state-metrics/kube-state-metrics", "v2.12.0", 1, 46,
      containers=("kube-state-metrics", "kube-rbac-proxy-http")),
    P(MON, "kube-prometheus-stack-operator", D, "prometheus-operator/prometheus-operator", "v0.75.0", 0, 35,
      containers=("kube-prometheus-stack",)),
    P(MON, "kube-prometheus-stack-prometheus-node-exporter", DS, "prometheus/node-exporter", "v1.8.1", 1, 31,
      containers=("node-exporter", "kube-rbac-proxy")),
    P(MON, "ntp-exporter", D, "sapcc/ntp_exporter", "v2.9.0", 0, 8),
    P(MON, "prometheus-adapter", D, "prometheus-adapter/prometheus-adapter", "v0.11.2", 1, 32),
    P(MON, "prometheus-blackbox-exporter", D, "prometheus/blackbox-exporter", "v0.27.0", 0, 18, containers=("blackbox-exporter",)),
    P(MON, "prometheus-kube-prometheus-stack-prometheus", SS, "prometheus/prometheus", "v2.53.0", 75, 1120,
      containers=("prometheus", "config-reloader", "thanos-sidecar"), inits=("init-config-reloader",), mem_limit="3584Mi"),
    P(MON, "restart-thanos-sidecar", CJ, "kubectl", "1.33.3", containers=("kubectl",), schedule="0 * * * *", every=60),
    P(MON, "x509-certificate-exporter", D, "enix/x509-certificate-exporter", "3.12.0", 0, 18),
    P("navify-anywhere-openebs", "openebs-localpv-provisioner", D, "openebs/provisioner-localpv", "4.2.0", 1, 14),
    P("navify-anywhere-openebs", "openebs-resizer-controller-manager", D, "openebs-resizer", "v0.0.2", 0, 16,
      containers=("manager",)),
    P("navify-anywhere-operator", "na-operator-cluster-controller-manager", D, "na-operator-cluster", "v0.4.1", 0, 20,
      containers=("manager",)),
    P("navify-anywhere-operator", "navify-anywhere-operator", D, "na-operator", "0.14.14", 0, 257, containers=("operator",)),
    P("navify-anywhere-reloader", "reloader-reloader", D, "stakater/reloader", "v1.2.0", 0, 24),
    P("navify-anywhere-reverse-tunnel", "chisel-agent", D, "jpillora/chisel", "1.10.0", 0, 11),
    P("navify-anywhere-reverse-tunnel", "regenerate-management-token", CJ, "regenerate-management-token", "v0.0.5",
      containers=("run",), inits=("init-run",), schedule="0 */6 * * *", every=360),
    P("navify-anywhere-traefik", "traefik", DS, "library/traefik", "v3.3.6", 0, 60),
    P("navify-anywhere-opentelemetry-collector", "node-os-collector", DS, "otel/opentelemetry-collector-k8s", "0.127.0",
      29, 117, containers=("otc-container",), on="otel"),
    P("navify-anywhere-opentelemetry-collector", "node-pods-collector", DS, "otel/opentelemetry-collector-k8s", "0.127.0",
      238, 133, containers=("otc-container",), on="otel"),
    P("navify-anywhere-opentelemetry-operator", "opentelemetry-operator", D, "open-telemetry/opentelemetry-operator",
      "v0.129.1", 1, 49, containers=("manager",), on="otel"),

    # ---- core services of the edge platform
    C("team-edgeplatformcore-cc", "cloud-connectivity-connector", D, "cloud-connectivity/connector", "1.8.1", 1, 403,
      containers=("cc-connector", "daprd", "ics-sidecar"), inits=("ics-init",), on="core"),
    C("team-edgeplatformcore-dapr-system", "dapr-operator", D, "daprio/operator", "1.13.2", 1, 39, on="core"),
    C("team-edgeplatformcore-dapr-system", "dapr-sentry", D, "daprio/sentry", "1.13.2", 0, 30, on="core"),
    C("team-edgeplatformcore-dapr-system", "dapr-sidecar-injector", D, "daprio/injector", "1.13.2", 0, 20, on="core"),
    C("team-edgeplatformcore-fts-system", "fts-operator", D, "file-transfer/fts-operator", "0.0.16", 0, 20,
      containers=("manager",), on="core"),
    C(IAM, "ecs-iam-nginx", D, "iam/edge-iam-console-nginx", "1.1.0", 0, 8, containers=("nginx",), on="core"),
    C(IAM, "iam-console", D, "iam/edge-iam-console", "2.19.1", 0, 16, inits=WAIT_KC, on="core"),
    C(IAM, "iam-controller", D, "iam/edge-iam-controller", "1.2.40", 1, 503, inits=WAIT_KC, on="core"),
    C(IAM, "iam-idp", SS, "iam/edge-iam-keycloak", "1.2.40", 2, 677, containers=("iam-idp-keycloak", "iam-idp-rsr-api"),
      inits=("wait-for-secret", "wait-for-postgresql", "admin-password-patch"), mem_limit="1Gi", on="core"),
    C(IAM, "iam-operator-controller-manager", D, "iam/edge-iam-kubernetes-operator", "1.2.40", 0, 29, inits=WAIT_KC,
      on="core"),
    C(IAM, "idp-kc-pgsql", PG, "cloudnative-pg/postgresql", "16.3-1", 9, 125, containers=("postgres", "plugin-barman-cloud"),
      inits=("bootstrap-controller",), on="core"),
    C("team-edgeplatformcore-ics-system", "a00-ics-operator", D, "identity-certificate/ics-operator", "2.13.8", 0, 27,
      containers=("manager",), on="core"),
    C(PGOP, "ecs-db-op-controller-manager", D, "xaas/edge-xaas-database-operator", "v3.0.6", 1, 37, containers=("manager",),
      on="core"),
    C(PGOP, "postgresql-cluster-operator-barman-barman-cloud", D, "barman-cloud/plugin-barman-cloud", "v0.12.0", 0, 21,
      containers=("barman-cloud",), on="core"),
    C(PGOP, "postgresql-cluster-operator-cloudnative-pg", D, "cloudnative-pg/cloudnative-pg", "1.29.1", 1, 51,
      containers=("manager",), on="core"),
    C(RMQOP, "rabbitmq-cluster-operator", D, "rabbitmq/cluster-operator", "2.20.1", 0, 30, on="core"),
    C(RMQOP, "rabbitmq-cluster-operator-messaging-topology-operator", D, "rabbitmq/messaging-topology-operator", "1.19.1",
      0, 26, containers=("rabbitmq-cluster-operator",), on="core"),
    C(S3, "ecs-s3-operator-edge-xaas-s3-operator-controller-manager", D, "xaas/edge-xaas-s3-operator", "1.9.14", 0, 30,
      containers=("manager",), on="core"),
    C(S3, "s3-minio", D, "minio/minio", "RELEASE.2026-04-17T00-00-00Z", 1, 201, containers=("minio", "sftp-proxy"),
      inits=("ssh-key-generator",), on="core"),
    C(S3, "s3-operator-controller-manager", D, "inseefrlab/s3-operator", "v0.10.2", 0, 23, containers=("manager",), on="core"),
    Svc(KERNEL, "kernel-edge-agent", D, f"{REGISTRY}/dev/infinity/kernel-edge-agent", "latest", 0, 256,
        inits=("init-secrets",), on="core"),
    C(KERNEL, "kernel-edge-agent-cc-connector", D, "identity-certificate/cc-connector", "2.10.1", 0, 552,
      containers=("cc-connector", "ics-sidecar"), inits=("ics-init",), on="core"),
    C(OBS, "observability-api", D, "observability/edge-observability-api", "1.2.2", 0, 18, containers=("api",), on="obs"),
    C(OBS, "observability-archiver", CJ, "observability/edge-observability-archiver", "0.1.12",
      containers=("edge-observability-archiver",), schedule="15 2 * * *", every=1440, offset=135, keep=3, on="obs"),
    P(OBS, "observability-collector", DS, "otel/opentelemetry-collector-k8s", "0.127.0", 127, 106,
      containers=("otc-container",), on="obs"),
    C(OBS, "observability-grafana", D, "observability/edge-observability-grafana", "2.14.3", 19, 409,
      containers=("grafana", "grafana-sc-dashboard", "grafana-sc-datasources"), on="obs"),
    C(OBS, "observability-ldap", D, "observability/ldap-facade", "1.1.2", 0, 7, containers=("ldap", "rsr-cli"), on="obs"),
    C(OBS, "observability-loki", SS, "observability/loki", "3.7.9", 21, 235, containers=("loki", "loki-proxy"), on="obs"),

    # ---- other teams' services
    L(LNIENV, "event-schema-provider", D, "event-schema-provider", "3.1.4", 0, 2, on="lni"),
    L(LNIENV, "ics-secrets-provider", D, "docker.io/busybox", "1.36.1-musl", 0, 11,
      containers=("ics-secrets-provider", "ics-sidecar"), inits=("ics-init",), on="lni"),
    L(LNIENV, "keda-admission-webhooks", D, "keda-admission-webhooks", "2.15.1", 0, 9, on="lni"),
    L(LNIENV, "keda-operator", D, "keda", "2.15.1", 0, 27, on="lni"),
    L(LNIENV, "keda-operator-metrics-apiserver", D, "keda-metrics-apiserver", "2.15.1", 1, 29, on="lni"),
    L(LNIENV, "monitoring-base-pods-app", D, "docker.io/bitnami/kubectl", "1.28.7", 0, 13, containers=("app", "ics-sidecar"),
      inits=("ics-init",), on="lni"),
    C(LNIENV, "rabbitmq-ecs-server", SS, "docker.io/rabbitmq", "3.13.7-management-alpine-1", 3, 128,
      containers=("rabbitmq",), inits=("setup-container",), on="lni"),
    L(LNIENV, "rhapsody", SS, "rhapsody/rhapsody7", "7.3.1", 0, 0, on="rhapsody"),
    C(LNIENV, "rhapsody-postgresql", PG, "cloudnative-pg/postgresql", "16.3-1", 3, 49, containers=("postgres",),
      inits=("bootstrap-controller",), on="rhapsody"),
    Svc(RADID, "radid-modular-runtime", D, f"{REGISTRY}/dev/lni/radid-modular-runtime", "1.3.15", 2, 675,
        containers=("radid-modular-runtime", "ics-sidecar"), inits=("ics-init",), on="radid"),
    C(RADID, "radid-postgresql", PG, "cloudnative-pg/postgresql", "16.13", 15, 63, containers=("postgres",),
      inits=("bootstrap-controller",), on="radid"),

    # ---- the team's application (on="current": this release only, "old": the previous release only)
    M(NAMESPACE, "autocu-observability-grafana", D, "docker.io/grafana/grafana", "13.3.0", 6, 228, containers=("grafana",),
      on="team"),
    C(NAMESPACE, "autocu-pgsql-db", PG, "cloudnative-pg/postgresql", "16.3-1", 58, 187,
      containers=("postgres", "plugin-barman-cloud"), inits=("bootstrap-controller",), on="team"),
    T(NAMESPACE, "automation-system-management", SS, "nxa-acu-automation-system-management", SOFTWARE_VERSION, 43, 237,
      replicas=3, mem_limit="1Gi", on="current"),
    T(NAMESPACE, "automation-system-management", D, "nxa-acu-automation-system-management", "1.1.0.3460085", 4, 250,
      mem_limit="1Gi", on="old"),
    T(NAMESPACE, "backend-for-frontend", D, "nxa-acu-backend-for-frontend", SOFTWARE_VERSION, 2, 331, mem_limit="512Mi",
      on="team"),
    T(NAMESPACE, "configuration-management", D, "nxa-acu-configuration-management", SOFTWARE_VERSION, 1, 272,
      mem_limit="512Mi", on="team"),
    T(NAMESPACE, "event-router", D, "nxa-acu-event-router", SOFTWARE_VERSION, 4, 145, mem_limit="512Mi", on="current"),
    T(NAMESPACE, "execution-engine", D, "nxa-acu-execution-engine", SOFTWARE_VERSION, replicas=0, on="team"),
    T(NAMESPACE, "lifecycle-management", D, "nxa-acu-lifecycle-management", SOFTWARE_VERSION, 0, 95, mem_limit="512Mi",
      on="current"),
    T(NAMESPACE, "management-ui", D, "nxa-acu-management-ui", SOFTWARE_VERSION, 0, 4, on="team"),
    T(NAMESPACE, "otel-collector", D, "docker.io/otel/opentelemetry-collector-contrib", "0.123.0", 0, 32, on="team"),
    T(NAMESPACE, "pvc-monitor", SS, "docker.io/busybox", "1.37.0", 0, 1, containers=("monitor",), on="team"),
    M(NAMESPACE, "rabbitmq", SS, "docker.io/bitnami/rabbitmq", "3.13.5", 3, 134, containers=("rabbitmq",),
      inits=("prepare-plugins-dir",), on="old"),
    Svc(NAMESPACE, "rabbitmq-server", SS, f"{REGISTRY}/dev/core-services/docker.io/rabbitmq", "4.2.9-management-alpine",
        8, 125, containers=("rabbitmq",), inits=("setup-container",), on="current"),
    T(NAMESPACE, "static-content-server", D, "static-content-server", LANGUAGE_PACK_VERSION, 0, 9, on="team"),
    M(NAMESPACE, "ultracu-alloy", D, "docker.io/grafana/alloy", "v1.21.3", 6, 77, containers=("alloy",), on="team"),
    M(NAMESPACE, "ultracu-loki", SS, "docker.io/grafana/loki", "3.7.9", 5, 98, containers=("loki", "debug-sidecar"),
      on="team"),
    M(NAMESPACE, "ultracu-prometheus-server", D, "docker.io/prometheus/prometheus", "v0.90.0", 17, 526,
      containers=("prometheus-server", "prometheus-server-configmap-reload"), mem_limit="1Gi", on="team"),
    M(NAMESPACE, "ultracu-tempo", SS, "docker.io/grafana/tempo", "3.1.1", 16, 233, containers=("tempo",), on="team"),
    M(NAMESPACE, "valkey", D, "docker.io/valkey/valkey", "8.1.1", 5, 13, inits=("valkey-init",), on="current"),
    M(NAMESPACE, "valkey-primary", SS, "docker.io/bitnami/valkey", "8.1.1", 12, 29, containers=("valkey",), on="old"),
    M(NAMESPACE, "auto-cu-development-alloy", D, "docker.io/grafana/alloy", "v1.21.3", 4, 58, containers=("alloy",), on="dev"),
    M(NAMESPACE, "auto-cu-development-loki", SS, "docker.io/grafana/loki", "3.7.9", 5, 74, containers=("loki", "debug-sidecar"),
      on="dev"),
    M(NAMESPACE, "auto-cu-development-prometheus-server", D, "docker.io/prometheus/prometheus", "v0.90.0", 14, 444,
      containers=("prometheus-server", "prometheus-server-configmap-reload"), on="dev"),
    T(NAMESPACE, "auto-cu-development-pyroscope", SS, "docker.io/grafana/pyroscope", "2.2.1", 5, 153, containers=("pyroscope",),
      on="dev"),
    M(NAMESPACE, "auto-cu-development-tempo", SS, "docker.io/grafana/tempo", "3.1.1", 14, 208, containers=("tempo",), on="dev"),
    T("team-autocu-telepresence", "traffic-manager", D, "docker.io/ghcr.io/telepresenceio/tel2", "2.23.0", 0, 50, on="tool"),
    T(TOOL, "px01-rabbitmq", SS, "docker.io/bitnami/rabbitmq", "3.13.5", 2, 123, containers=("rabbitmq",),
      inits=("prepare-plugins-dir",), on="tool"),
    T(TOOL, "rabbitmq", SS, "docker.io/bitnami/rabbitmq", "3.13.5", 2, 122, containers=("rabbitmq",),
      inits=("prepare-plugins-dir",), on="tool"),
    T(TOOL, "simulator", D, "nxa-simulator", "1.2.0.3638174", 3, 403, on="tool"),
    T(TOOL, "simulator-ui", D, "nxa-simulator-ui", "1.2.0.3638174", 0, 2, on="tool"),
    Svc("external-package-test", "test-nginx", D, "nginx", "latest", on="nginx"),
]

# The previous release (eu-vm-autocu-4107), where it differs from SERVICES
OLD_VERSIONS = {name: "1.1.0.3460085" for name in (
    "backend-for-frontend", "configuration-management", "execution-engine", "management-ui")}
OLD_VERSIONS["static-content-server"] = "1.1.0.3460110"

# Images of sidecars and init containers that are not the service's own: repository and tag (never used for a
# service's first container, which runs its own image)
OTHER_IMAGES = {
    "thanos-sidecar": (f"{PLATFORM}/thanos/thanos", "v0.35.1"),
    "config-reloader": (f"{PLATFORM}/prometheus-operator/prometheus-config-reloader", "v0.75.0"),
    "init-config-reloader": (f"{PLATFORM}/prometheus-operator/prometheus-config-reloader", "v0.75.0"),
    "kube-rbac-proxy": (f"{PLATFORM}/brancz/kube-rbac-proxy", "v0.18.0"),
    "kube-rbac-proxy-http": (f"{PLATFORM}/brancz/kube-rbac-proxy", "v0.18.0"),
    "grafana": (f"{PLATFORM}/grafana/grafana", "11.1.0"),
    "tetragon": (f"{PLATFORM}/isovalent/tetragon", "v1.4.1"),
    "daprd": (f"{CORE}/daprio/daprd", "1.13.2"),
    "ics-init": (f"{CORE}/identity-certificate/ics-sidecar", "2.13.8"),
    "ics-sidecar": (f"{CORE}/identity-certificate/ics-sidecar", "2.13.8"),
    "plugin-barman-cloud": (f"{CORE}/barman-cloud/plugin-barman-cloud", "v0.12.0"),
    "bootstrap-controller": (f"{CORE}/cloudnative-pg/cloudnative-pg", "1.29.1"),
    "debug-sidecar": (f"{MIRROR}/docker.io/busybox", "1.37.0"),
    "prometheus-server-configmap-reload": (f"{MIRROR}/docker.io/jimmidyson/configmap-reload", "v0.14.0"),
}


@dataclass(frozen=True)
class DemoVM:
    name: str  # the cluster's name, shown as the VM's name
    node: str
    ip: str
    has: frozenset[str]  # which parts of SERVICES it runs (Svc.on)
    mem_gi: float = 22.9
    disk_gi: int = 98
    cpu_base: float = 10  # typical use, %
    mem_base: float = 64
    leftovers: int = 0  # Completed pods of navify-anywhere-operator left over from earlier restarts

    @property
    def id(self) -> str:
        return f"edge-{uuid.uuid5(uuid.NAMESPACE_DNS, f'{self.name}.demo.example.com')}"


_STD = frozenset({"base", "core", "lni", "team", "current", "tool"})


def _cp(name: str) -> str:
    return f"{name}-controlplane-1"


VMS = [
    DemoVM("eu-vm-autocu-4101", _cp("eu-vm-autocu-4101"), "10.40.12.101", _STD, cpu_base=9, mem_base=64, leftovers=6),
    DemoVM("eu-vm-autocu-4102", _cp("eu-vm-autocu-4102"), "10.40.12.102", _STD | {"radid"}, cpu_base=12, mem_base=67,
           leftovers=25),
    DemoVM("eu-vm-autocu-4103", _cp("eu-vm-autocu-4103"), "10.40.12.103", _STD | {"radid"}, cpu_base=14, mem_base=58),
    DemoVM("eu-vm-autocu-4104", _cp("eu-vm-autocu-4104"), "10.40.12.104", _STD, cpu_base=9, mem_base=62),
    DemoVM("eu-vm-autocu-4105", _cp("eu-vm-autocu-4105"), "10.40.12.105", _STD | {"obs"}, cpu_base=21, mem_base=66,
           leftovers=23),
    DemoVM("eu-vm-autocu-4106", "talos-7kd-m2x", "10.40.12.106", _STD | {"radid", "dev", "otel"}, cpu_base=15, mem_base=73),
    DemoVM("eu-vm-autocu-4107", _cp("eu-vm-autocu-4107"), "10.40.12.107",
           frozenset({"base", "core", "lni", "team", "old", "tool", "jobs"}), cpu_base=8, mem_base=57, leftovers=41),
    DemoVM("eu-vm-autocu-4108", _cp("eu-vm-autocu-4108"), "10.40.12.108", _STD | {"nginx"}, cpu_base=12, mem_base=65,
           leftovers=6),
    DemoVM("eu-vm-autocu-4109", "talos-q4p-8wn", "10.40.12.109", _STD | {"rhapsody", "radid", "jobs"}, cpu_base=33,
           mem_base=51, leftovers=208),
    DemoVM("eu-vm-autocu-4110", _cp("eu-vm-autocu-4110"), "10.40.12.110", _STD | {"obs"}, cpu_base=8, mem_base=63),
    DemoVM("lab-autocu01", "talos-2hv-x9c", "192.168.50.21", frozenset({"base", "otel"}), mem_gi=45.2, disk_gi=479,
           cpu_base=7, mem_base=14),
    DemoVM("lab-autocu02", "talos-6mt-r3j", "192.168.50.22", _STD | {"otel"}, mem_gi=45.2, disk_gi=479, cpu_base=13,
           mem_base=31),
]
(HEALTHY, REPUSHED, DISK_NOW, DISK_BEFORE, IDP_CRASH, REINSTALL, PREVIOUS, ROLLOUT, NO_CPU, MAINTENANCE, PLATFORM_ONLY,
 FORBIDDEN) = (vm.name for vm in VMS)


def demo_vm(name: str) -> DemoVM:
    return next(vm for vm in VMS if vm.name == name)


@dataclass(frozen=True)
class DiskEpisode:
    start: float  # minutes before the app started
    end: Optional[float]  # None: the disk is still full
    evicted: dict[str, int]  # service -> its running pods the kubelet evicted when the disk filled up
    rejected: dict[str, int]  # service -> how many of its new pods the kubelet rejects at most while it is full
    waiting: frozenset[str]  # services whose new pods wait (Pending, the disk-pressure taint) while it is full


DISK = {
    DISK_NOW: DiskEpisode(
        300, None,
        evicted={"navify-anywhere-operator": 3, "openebs-localpv-provisioner": 1, "cloud-connectivity-connector": 1,
                 "postgresql-cluster-operator-cloudnative-pg": 1},
        rejected={"navify-anywhere-operator": 75, "openebs-localpv-provisioner": 20},
        waiting=frozenset({"navify-anywhere-operator", "openebs-localpv-provisioner", "cloud-connectivity-connector",
                           "idp-kc-pgsql", "autocu-pgsql-db", "px01-rabbitmq"})),
    DISK_BEFORE: DiskEpisode(
        1200, 840,
        evicted={"navify-anywhere-operator": 3, "openebs-localpv-provisioner": 1},
        rejected={"navify-anywhere-operator": 87, "openebs-localpv-provisioner": 13},
        waiting=frozenset({"navify-anywhere-operator", "openebs-localpv-provisioner"})),
}
REJECT_EVERY = {"navify-anywhere-operator": 4, "openebs-localpv-provisioner": 15}  # minutes between two rejected pods
REJECTED = "Pod was rejected: The node had condition: [DiskPressure]. "
DISK_TAINTED = ("0/1 nodes are available: 1 node(s) had untolerated taint {node.kubernetes.io/disk-pressure: }. "
                "preemption: 0/1 nodes are available: 1 Preemption is not helpful for scheduling.")
NO_CPU_LEFT = ("0/1 nodes are available: 1 Insufficient cpu. preemption: 0/1 nodes are available: "
               "1 No preemption victims found for incoming pod.")
# Leftover Completed pods: navify-anywhere-operator gets DemoVM.leftovers of them, these services 1 per N of those
LEFTOVER_SHARE = {"navify-anywhere-operator": 1, "prometheus-adapter": 6, "notification-controller": 10,
                  "external-secrets-operator-cert-controller": 10, "postgresql-cluster-operator-cloudnative-pg": 7}

_ALPHABET = "bcdfghjklmnpqrstvwxz2456789"


def _h(seed: str, n: int) -> str:
    digest = hashlib.sha1(seed.encode()).digest()
    return "".join(_ALPHABET[b % len(_ALPHABET)] for b in digest[:n])


def _n(seed: str, lo: int, hi: int) -> int:
    """A stable number in [lo, hi) for the seed."""
    return lo + int(hashlib.sha1(seed.encode()).hexdigest()[:8], 16) % (hi - lo)


DEMO_LOG_STEP = 7  # seconds between two made-up log lines
DEMO_MAX_LINES = 50_000

_LOG_LINES = [
    "INFO  [http-nio-8080-exec-{n}] c.r.n.web.HealthController - GET /actuator/health 200 ({ms} ms)",
    "INFO  [scheduler-1] c.r.n.jobs.ResultSync - synced {k} results with the LIS in {ms} ms",
    "DEBUG [pool-2-thread-{n}] c.z.hikari.pool.HikariPool - HikariPool-1 - stats (total={k}, active={n}, idle={i})",
    "INFO  [http-nio-8080-exec-{n}] c.r.n.web.OrderController - POST /api/v1/orders 201 ({ms} ms)",
    "INFO  [kafka-consumer-{n}] c.r.n.events.Listener - handled event instrument.status ({ms} ms)",
    "WARN  [http-nio-8080-exec-{n}] c.r.n.web.OrderController - slow request: GET /api/v1/orders took {slow} ms",
]


def _demo_log(seed: str, container: str, start: datetime, end: datetime, crashed: bool) -> list[str]:
    """A container's made-up log between start and end, one line every DEMO_LOG_STEP seconds, the same on every call;
    a crashed run ends with an error and its stack trace."""
    n = max(1, int((end - start).total_seconds() // DEMO_LOG_STEP) + 1)
    first = max(0, n - DEMO_MAX_LINES - 1)
    stamp = lambda t, i: t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{random.Random(f'{seed}{i}ns').randrange(10**9):09d}Z"  # noqa: E731
    out = []
    if first == 0:
        out.append(f"{stamp(start, -1)} INFO  [main] c.r.n.Application - Starting {container} using Java 17.0.9")
    for i in range(first, n):
        t = start + timedelta(seconds=i * DEMO_LOG_STEP)
        rng = random.Random(f"{seed}{i}")
        text = rng.choice(_LOG_LINES).format(n=rng.randint(1, 9), ms=rng.randint(2, 180), k=rng.randint(1, 40),
                                             i=rng.randint(0, 9), slow=rng.randint(1200, 6000))
        out.append(f"{stamp(t, i)} {text}")
    if crashed:
        t = stamp(end, n)
        out += [f"{t} ERROR [main] c.r.n.Application - Application run failed",
                f"{t} org.springframework.beans.factory.BeanCreationException: Error creating bean with name 'dataSource'",
                f"{t} 	at org.springframework.beans.factory.support.AbstractBeanFactory.doGetBean(AbstractBeanFactory.java:332)",
                f"{t} Caused by: java.net.ConnectException: Connection refused (autocu-pgsql-db-rw:5432)"]
    return out


def _parse_time(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _minute(t: datetime) -> int:
    return int(t.timestamp() // 60)


def _at_minute(m: int) -> datetime:
    return datetime.fromtimestamp(m * 60, timezone.utc)


def services_of(vm: DemoVM) -> list[Svc]:
    return [s for s in SERVICES if s.on in vm.has]


def version_of(vm: DemoVM, s: Svc) -> str:
    return OLD_VERSIONS.get(s.name, s.version) if "old" in vm.has and s.ns == NAMESPACE else s.version


def demo_refs() -> list[ClusterRef]:
    return [ClusterRef(id=vm.id, name=vm.name, kubeconfig="(demo)", context=f"admin@{vm.name}",
                       server=f"https://{vm.ip}:6443") for vm in VMS]


class _Builder:
    """Builds the raw state of one VM at one moment."""

    def __init__(self, vm: DemoVM, at: datetime, t0: datetime):
        self.vm, self.at, self.t0 = vm, at, t0
        self.idx = VMS.index(vm)
        self.raw = RawState(server_version=K8S_VERSION)
        # every namespace, as the API lists them: some have no workloads (and no events) at all
        self.raw.namespaces = sorted({s.ns for s in services_of(vm)} | {"default", "kube-public", "kube-node-lease",
                                                                       "kube-system"})
        self.raw.workloads = {D: [], SS: [], DS: [], CJ: []}
        self.raw.metrics_available = True
        self.rng = random.Random(f"{vm.name}-{int(at.timestamp()) // 60}")
        self.raw.latency_ms = self.rng.randint(220, 420)
        self.booted = t0 - timedelta(days=3 + self.idx % 6, hours=self.idx * 5 % 24, minutes=self.idx * 7)
        self.installed = self.booted - timedelta(days=30 + self.idx * 9)
        self.by_workload: dict[tuple[str, str], list[dict]] = {}
        self.stuck: dict[tuple[str, str], dict] = {}  # Deployment -> its Progressing condition when a rollout is stuck
        self.failure: dict[tuple[str, str], dict] = {}  # Deployment -> its ReplicaFailure condition
        self.disk = DISK.get(vm.name)
        self.full_for: Optional[float] = None  # minutes the disk was (or is) full
        self.disk_now = False
        if self.disk and self.active(self.disk.start):
            self.disk_now = self.disk.end is None or not self.active(self.disk.end)
            self.full_for = self.since(self.disk.start) if self.disk_now else self.disk.start - self.disk.end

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

    def node(self) -> None:
        vm = self.vm
        cordoned = vm.name == MAINTENANCE and self.active(90)
        conds = [
            {"type": "MemoryPressure", "status": "False", "reason": "KubeletHasSufficientMemory",
             "message": "kubelet has sufficient memory available"},
            {"type": "DiskPressure", "status": "True", "reason": "KubeletHasDiskPressure", "message": "kubelet has disk pressure"}
            if self.disk_now else
            {"type": "DiskPressure", "status": "False", "reason": "KubeletHasNoDiskPressure", "message": "kubelet has no disk pressure"},
            {"type": "PIDPressure", "status": "False", "reason": "KubeletHasSufficientPID",
             "message": "kubelet has sufficient PID available"},
            {"type": "Ready", "status": "True", "reason": "KubeletReady", "message": "kubelet is posting ready status"},
        ]
        taints = ([{"key": "node.kubernetes.io/disk-pressure", "effect": "NoSchedule"}] if self.disk_now else []) + (
            [{"key": "node.kubernetes.io/unschedulable", "effect": "NoSchedule"}] if cordoned else [])
        mem_ki = int(vm.mem_gi * 2**20)
        self.raw.nodes.append({
            "metadata": {"name": vm.node, "creationTimestamp": _iso(self.installed),
                         "labels": {"node-role.kubernetes.io/control-plane": "", "kubernetes.io/hostname": vm.node,
                                    "kubernetes.io/os": "linux"}},
            "spec": {"unschedulable": cordoned, "taints": taints},
            "status": {
                "conditions": conds,
                "capacity": {"cpu": "8", "memory": f"{mem_ki + 2**19}Ki", "ephemeral-storage": f"{vm.disk_gi * 2**20}Ki",
                             "pods": "110"},
                "allocatable": {"cpu": "7950m", "memory": f"{mem_ki}Ki", "pods": "110"},
                "addresses": [{"type": "InternalIP", "address": vm.ip}, {"type": "Hostname", "address": vm.node}],
                "nodeInfo": {"kubeletVersion": K8S_VERSION, "osImage": OS_IMAGE, "kernelVersion": "6.12.48-talos",
                             "containerRuntimeVersion": "containerd://2.0.6"},
            },
        })
        cpu = vm.cpu_base + self.wobble(self.idx, 2.5)
        mem = vm.mem_base + self.wobble(self.idx + 1, 1.5)
        self.raw.node_usage[vm.node] = {"usage": {"cpu": f"{int(79.5 * cpu)}m", "memory": f"{int(mem_ki * mem / 100)}Ki"}}

    def image(self, s: Svc, version: str, container: Optional[str] = None) -> str:
        if container in OTHER_IMAGES and container != s.main[0]:  # a sidecar, not the service's own container
            repo, tag = OTHER_IMAGES[container]
            return f"{repo}:{tag}"
        return f"{s.image}:{version}"

    @staticmethod
    def image_id(image: str, repushed: bool = False) -> str:
        """The digest the VM pulled. A re-pushed tag: same tag, other build."""
        repo = image.rsplit(":", 1)[0]
        return f"{repo}@sha256:{hashlib.sha256((image + ('#repushed' if repushed else '')).encode()).hexdigest()}"

    def labels(self, s: Svc, version: str) -> dict:
        lab = {"app.kubernetes.io/name": s.name, "app.kubernetes.io/instance": s.name}
        if s.ns == NAMESPACE:
            lab |= {"app.kubernetes.io/part-of": PROJECT, "app.kubernetes.io/version": version}
        return lab

    def spec(self, s: Svc, version: str) -> dict:
        policy = "Always" if s.image.startswith(TEAM) else "IfNotPresent"

        def container(name: str) -> dict:
            c = {"name": name, "image": self.image(s, version, name), "imagePullPolicy": policy}
            if s.mem_limit and name == s.main[0]:
                c["resources"] = {"requests": {"memory": s.mem_limit}, "limits": {"memory": s.mem_limit}}
            return c

        out = {"containers": [container(c) for c in s.main]}
        if s.inits:
            out["initContainers"] = [container(c) for c in s.inits]
        return out

    def workload(self, s: Svc, version: str) -> dict:
        tmpl = {"metadata": {"labels": self.labels(s, version)}, "spec": self.spec(s, version)}
        obj = {"metadata": {"name": s.name, "namespace": s.ns, "labels": self.labels(s, version),
                            "creationTimestamp": _iso(self.installed)}, "spec": {}, "status": {}}
        if s.kind == CJ:
            obj["spec"] = {"schedule": s.schedule, "jobTemplate": {"spec": {"template": tmpl}}}
        else:
            obj["spec"] = {"template": tmpl}
            if s.kind != DS:
                obj["spec"]["replicas"] = s.replicas
        self.raw.workloads[s.kind].append(obj)
        return obj

    def pod(self, s: Svc, name: str, owner: tuple[str, str], version: str, created: datetime, *, phase: str = "Running",
            ready: bool = True, reason: Optional[str] = None, message: Optional[str] = None,
            pending: Optional[str] = None, over: Optional[dict[str, dict]] = None, repushed: bool = False) -> dict:
        """over: container -> what differs for it: waiting=(reason, message), terminated=(reason, exit code),
        ready, restarts, last=(reason, exit code) of its previous run. pending: why the scheduler cannot place the pod."""
        over = over or {}
        evicted = reason == "Evicted"
        if pending:
            phase, ready = "Pending", False
        statuses: list[dict] = []
        inits: list[dict] = []
        if not evicted and not pending:
            done = {"terminated": {"reason": "Completed", "exitCode": 0, "finishedAt": _iso(created + timedelta(seconds=20))}}
            for c in s.inits:
                img = self.image(s, version, c)
                inits.append({"name": c, "image": img, "imageID": self.image_id(img), "ready": True, "restartCount": 0,
                              "state": done})
            for c in s.main:
                o, img = over.get(c, {}), self.image(s, version, c)
                if phase in ("Succeeded", "Failed"):
                    term = o.get("terminated") or (("Completed", 0) if phase == "Succeeded" else ("Error", 1))
                    state = {"terminated": {"reason": term[0], "exitCode": term[1],
                                            "finishedAt": _iso(created + timedelta(minutes=1))}}
                elif "waiting" in o:
                    state = {"waiting": {"reason": o["waiting"][0], "message": o["waiting"][1]}}
                else:
                    state = {"running": {"startedAt": _iso(created + timedelta(seconds=30))}}
                cs = {"name": c, "image": img, "ready": phase == "Running" and "running" in state and o.get("ready", ready),
                      "restartCount": o.get("restarts", 0), "started": "running" in state, "state": state}
                if o.get("waiting", ("",))[0] not in ("ImagePullBackOff", "ErrImagePull", "ContainerCreating"):
                    cs["imageID"] = self.image_id(img, repushed)  # pulled; a pod that cannot pull has no imageID
                if o.get("last"):
                    cs["lastState"] = {"terminated": {"reason": o["last"][0], "exitCode": o["last"][1]}}
                statuses.append(cs)
        status: dict = {"phase": phase, "containerStatuses": statuses, "startTime": _iso(created),
                        "qosClass": "BestEffort" if s.ns == "kube-system" else "Burstable"}
        if inits:
            status["initContainerStatuses"] = inits
        if reason:
            status["reason"] = reason
        if message:
            status["message"] = message
        if pending:
            status["conditions"] = [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable", "message": pending}]
        elif not evicted:  # what the kubelet reports for a scheduled pod
            ok = phase == "Running" and all(c["ready"] for c in statuses)
            status["conditions"] = [{"type": t, "status": "True" if good else "False"} for t, good in (
                ("Initialized", True), ("Ready", ok), ("ContainersReady", ok), ("PodScheduled", True))]
        labels = self.labels(s, version)
        if owner[0] == "ReplicaSet":
            labels = labels | {"pod-template-hash": owner[1].rsplit("-", 1)[-1]}
        p = {
            "metadata": {"name": name, "namespace": s.ns, "creationTimestamp": _iso(created), "labels": labels,
                         "ownerReferences": [{"kind": owner[0], "name": owner[1], "controller": True}]},
            "spec": {"nodeName": None if pending else self.vm.node, **self.spec(s, version)},
            "status": status,
        }
        self.raw.pods.append(p)
        self.by_workload.setdefault((s.ns, s.name), []).append(p)
        if phase == "Running":
            f = (1 + self.rng.uniform(-0.15, 0.15)) * (1 if all(c["started"] for c in statuses) else 0.2)
            self.raw.pod_usage[(s.ns, name)] = (s.cpu_m * f, s.mem_mi * 2**20 * f)
        return p

    def replicaset(self, s: Svc, version: str) -> str:
        rs = f"{s.name}-{_h(f'{s.name}:{version}', 10)}"
        self.raw.replicasets.append({"metadata": {"name": rs, "namespace": s.ns,
                                                  "ownerReferences": [{"kind": D, "name": s.name, "controller": True}]}})
        return rs

    def event(self, reason: str, kind: str, name: str, ns: Optional[str], message: str, count: int = 1,
              minutes_ago: float = 2, type: str = "Warning") -> None:
        if minutes_ago > 60:  # Kubernetes drops events after about an hour
            return
        self.raw.events.append({
            "type": type, "reason": reason, "message": message, "count": max(1, int(count)),
            "lastTimestamp": _iso(self.at - timedelta(minutes=minutes_ago)),
            "involvedObject": {"kind": kind, "name": name, "namespace": ns},
            "metadata": {"namespace": ns or "default", "name": f"{name}.{_h(reason + name, 8)}"},
        })

    def backoff(self, container: str, pod: str, ns: str) -> str:
        uid = uuid.uuid5(uuid.NAMESPACE_URL, f"{self.vm.name}/{ns}/{pod}")
        return f"back-off 5m0s restarting failed container={container} pod={pod}_{ns}({uid})"

    # ---- how one pod of a service looks on this VM now

    def tweak(self, s: Svc, i: int) -> dict:
        """Keyword arguments for pod(), including when the pod was created. By default it runs since the VM booted."""
        v, n = self.vm.name, s.name
        kw: dict = {"created": self.booted + timedelta(minutes=1 + _n(n, 0, 9))}
        d = self.disk
        if d and self.full_for is not None and n in d.waiting:  # its pod was evicted when the disk filled up
            if self.disk_now:
                kw.update(created=self.started_at(d.start) + timedelta(minutes=1), pending=DISK_TAINTED)
            else:
                kw["created"] = self.started_at(d.end) + timedelta(minutes=1)
        if v == REPUSHED and n == "management-ui":
            kw["repushed"] = True
        if v == IDP_CRASH and n == "iam-idp" and self.active(840):
            kw["over"] = {"iam-idp-keycloak": {"waiting": ("CrashLoopBackOff", self.backoff("iam-idp-keycloak", f"{n}-0", s.ns)),
                                               "restarts": int(self.since(840) / 6) + 1, "last": ("Error", 1)}}
        if v == REINSTALL and s.ns == NAMESPACE and self.active(50):
            kw["created"] = self.started_at(50) + timedelta(minutes=1 + i)
            if n == "backend-for-frontend":
                kw.update(phase="Pending", over={n: {"waiting": (
                    "CreateContainerConfigError", 'secret "autocu-pgsql-db-app" not found')}})
            elif n == "automation-system-management" and i == 1:
                kw["over"] = {n: {"waiting": ("CrashLoopBackOff", self.backoff(n, f"{n}-1", s.ns)),
                                  "restarts": int(self.since(50) / 5) + 1, "last": ("Error", 1)}}
            elif (n == "automation-system-management" and i == 0) or n in ("configuration-management", "lifecycle-management"):
                kw["ready"] = False
        if v == ROLLOUT and n == "ultracu-prometheus-server":
            kw["over"] = {"prometheus-server": {"restarts": 3 if self.active(10) else 2, "last": ("OOMKilled", 137)}}
        if v == NO_CPU and n == "rhapsody":
            kw["pending"] = NO_CPU_LEFT
        if n == "prometheus-kube-prometheus-stack-prometheus":  # restart-thanos-sidecar restarts it every hour
            restarts = _minute(self.at) // 60 - _minute(kw["created"]) // 60
            if restarts > 0:
                kw["over"] = {"thanos-sidecar": {"restarts": restarts, "last": ("Completed", 0)}}
        return kw

    # ---- services

    def deployment(self, s: Svc, version: str) -> None:
        v, key = self.vm.name, (s.ns, s.name)
        rollout = v == ROLLOUT and s.name == "simulator" and self.active(20)
        self.workload(s, NEW_SIMULATOR if rollout else version)
        rs = self.replicaset(s, version)
        if s.name == "test-nginx":  # an admission policy refuses its pod: the ReplicaSet cannot create it
            msg = (f'Error creating: pods "{rs}-{_h(rs, 5)}" is forbidden: ValidatingAdmissionPolicy '
                   "'prevent-non-allowed-repositories' with binding 'prevent-non-allowed-repositories' denied request: "
                   f"Container is using an invalid image repository. Allowed repositories are: {REGISTRY}")
            self.failure[key] = {"type": "ReplicaFailure", "status": "True", "reason": "FailedCreate", "message": msg}
            self.event("FailedCreate", "ReplicaSet", rs, s.ns, f"(combined from similar events): {msg}",
                       count=(self.at - self.installed).total_seconds() / 900, minutes_ago=4)
            return
        for i in range(s.replicas):
            kw = self.tweak(s, i)
            created = kw.pop("created")
            self.pod(s, f"{rs}-{_h(f'{v}{rs}{i}{_minute(created)}', 5)}", ("ReplicaSet", rs), version, created, **kw)
        self.leftovers(s, rs, version)
        self.evictions(s, rs, version)
        if rollout:
            new_rs = self.replicaset(s, NEW_SIMULATOR)
            if self.since(20) >= 10:  # progressDeadlineSeconds: 600 s
                self.stuck[key] = {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded",
                                   "message": f'ReplicaSet "{new_rs}" has timed out progressing.'}
            self.event("ScalingReplicaSet", D, s.name, s.ns, f"Scaled up replica set {new_rs} from 0 to 1",
                       minutes_ago=self.since(20), type="Normal")
            img = self.image(s, NEW_SIMULATOR)
            pod = f"{new_rs}-{_h(v + new_rs, 5)}"
            self.pod(s, pod, ("ReplicaSet", new_rs), NEW_SIMULATOR, self.started_at(20), phase="Pending", ready=False,
                     over={s.name: {"waiting": ("ImagePullBackOff", f'Back-off pulling image "{img}"')}})
            self.event("Failed", "Pod", pod, s.ns,
                       f'Failed to pull image "{img}": rpc error: code = NotFound desc = failed to pull and unpack image '
                       f'"{img}": failed to resolve reference "{img}": {img}: not found', count=self.since(20) / 2 + 1)

    def leftovers(self, s: Svc, rs: str, version: str) -> None:
        share = LEFTOVER_SHARE.get(s.name)
        for k in range(self.vm.leftovers // share if share else 0):
            created = self.booted - timedelta(minutes=97 * (k + 1))
            self.pod(s, f"{rs}-{_h(f'done{self.vm.name}{s.name}{k}', 5)}", ("ReplicaSet", rs), version, created,
                     phase="Succeeded", ready=False)

    def evictions(self, s: Svc, rs: str, version: str) -> None:
        d = self.disk
        if not d or self.full_for is None:
            return
        v, n = self.vm.name, s.name
        for k in range(d.evicted.get(n, 0)):  # running when the disk filled up
            self.pod(s, f"{rs}-{_h(f'ev{v}{n}{k}', 5)}", ("ReplicaSet", rs), version, self.booted + timedelta(minutes=2),
                     phase="Failed", reason="Evicted", message=(
                         "The node was low on resource: ephemeral-storage. Threshold quantity: 15803571623, available: "
                         f"{_n(f'{v}{n}{k}', 14_700_000, 15_400_000)}Ki. Container {s.main[0]} was using "
                         f"{_n(f'{n}{k}', 20_000, 52_000)}Ki, request is 0, has larger consumption of ephemeral-storage. "))
        every = REJECT_EVERY.get(n)
        if not every:
            return
        count = min(d.rejected[n], 1 + int(self.full_for / every))
        last = ""
        for k in range(count):  # the ReplicaSet keeps making new pods; the kubelet turns each one away
            last = f"{rs}-{_h(f'rj{v}{n}{k}', 5)}"
            self.pod(s, last, ("ReplicaSet", rs), version, self.started_at(d.start) + timedelta(minutes=every * k + 1),
                     phase="Failed", reason="Evicted", message=REJECTED)
        if self.disk_now and count < d.rejected[n]:
            self.event("Evicted", "Pod", last, s.ns, REJECTED.strip(), minutes_ago=self.full_for % every + 0.5)

    def stateful(self, s: Svc, version: str) -> None:
        """StatefulSets, and CloudNativePG databases (Cluster), whose pods are named <name>-1."""
        if s.kind == SS:
            self.workload(s, version)
        for i in range(s.replicas):
            kw = self.tweak(s, i)
            created = kw.pop("created")
            self.pod(s, f"{s.name}-{i if s.kind == SS else i + 1}", (s.kind, s.name), version, created, **kw)

    def daemonset(self, s: Svc, version: str) -> None:
        self.workload(s, version)
        kw = self.tweak(s, 0)
        self.pod(s, f"{s.name}-{_h(self.vm.node + s.name, 5)}", (DS, s.name), version, kw.pop("created"), **kw)

    def job(self, s: Svc, version: str) -> None:
        """A Job of its own (no CronJob), long finished."""
        self.raw.jobs.append({"metadata": {"name": s.name, "namespace": s.ns}})
        self.pod(s, f"{s.name}-{_h(self.vm.name + s.name, 5)}", (JOB, s.name), version,
                 self.installed + timedelta(minutes=12), phase="Succeeded", ready=False)

    def cronjob(self, s: Svc, version: str) -> None:
        v = self.vm.name
        cron = self.workload(s, version)
        suspend_from = 90 if v == MAINTENANCE and s.name == "regenerate-management-token" else None
        fail_from = 400 if v == NO_CPU and s.name == "regenerate-management-token" else None
        suspended = suspend_from is not None and self.active(suspend_from)
        cron["spec"]["suspend"] = suspended
        runs: list[int] = []  # minutes (since 1970) it ran at, newest first
        if s.every:
            last = (_minute(self.at) - s.offset) // s.every * s.every + s.offset
            if suspended:
                while last >= _minute(self.started_at(suspend_from)):
                    last -= s.every
            runs = [last - k * s.every for k in range(max(s.keep, 1))]
        cron["status"] = {"lastScheduleTime": _iso(_at_minute(runs[0]) if runs else self.installed), "active": []}
        for k, m in enumerate(runs):
            run, job = _at_minute(m), f"{s.name}-{m}"
            ago = (self.at - run).total_seconds() / 60
            failed = fail_from is not None and k == 0 and run >= self.started_at(fail_from)
            self.event("SuccessfulCreate", CJ, s.name, s.ns, f"Created job {job}", minutes_ago=ago, type="Normal")
            if failed:
                self.event("BackoffLimitExceeded", JOB, job, s.ns, "Job has reached the specified backoff limit",
                           minutes_ago=max(0.5, ago - 2))
                self.event("SawCompletedJob", CJ, s.name, s.ns, f"Saw completed job: {job}, condition: Failed",
                           minutes_ago=max(0.5, ago - 2), type="Normal")
            else:
                self.event("Completed", JOB, job, s.ns, "Job completed", minutes_ago=max(0.5, ago - 1), type="Normal")
                self.event("SawCompletedJob", CJ, s.name, s.ns, f"Saw completed job: {job}, condition: Complete",
                           minutes_ago=max(0.5, ago - 1), type="Normal")
            if not failed and k >= s.keep:  # removed once it finished (ttlSecondsAfterFinished)
                continue
            self.raw.jobs.append({"metadata": {"name": job, "namespace": s.ns,
                                               "ownerReferences": [{"kind": CJ, "name": s.name, "controller": True}]}})
            self.pod(s, f"{job}-{_h(job + v, 5)}", (JOB, job), version, run, phase="Failed" if failed else "Succeeded",
                     ready=False, message="Job has reached the specified backoff limit" if failed else None)

    def static_pods(self) -> None:
        """kube-apiserver, kube-controller-manager and kube-scheduler: run by the kubelet itself, one image each.
        The last two lose their leader lease while the VM boots and restart a few times."""
        node = self.vm.node
        for comp, cpu, mem, restarts in (("kube-apiserver", 95, 1650, 0),
                                         ("kube-controller-manager", 20, 420, 2 + self.idx % 6),
                                         ("kube-scheduler", 10, 258, 2 + self.idx * 3 % 6)):
            s = Svc("kube-system", comp, "StaticPod", f"{PLATFORM}/{comp}", K8S_VERSION, cpu, mem)
            self.pod(s, f"{comp}-{node}", ("Node", node), K8S_VERSION, self.booted,
                     over={comp: {"restarts": restarts, "last": ("Error", 1)}} if restarts else None)

    def finish(self) -> RawState:
        def is_ready(p: dict) -> bool:
            cs = p["status"].get("containerStatuses") or []
            return p["status"]["phase"] == "Running" and bool(cs) and all(c.get("ready") for c in cs)

        for kind, objs in self.raw.workloads.items():
            for obj in objs:
                key = (obj["metadata"]["namespace"], obj["metadata"]["name"])
                pods = [p for p in self.by_workload.get(key, []) if p["status"]["phase"] in ("Running", "Pending")]
                ready = sum(is_ready(p) for p in pods)
                if kind in (D, SS):
                    obj["status"] = {"readyReplicas": ready, "replicas": len(pods), "availableReplicas": ready}
                if kind == D:
                    want = obj["spec"].get("replicas", 1)
                    obj["status"]["conditions"] = [
                        {"type": "Available", "status": "True" if ready >= want else "False",
                         "reason": "MinimumReplicasAvailable" if ready >= want else "MinimumReplicasUnavailable"},
                        self.stuck.get(key) or {"type": "Progressing", "status": "True", "reason": "NewReplicaSetAvailable",
                                                "message": f'ReplicaSet "{obj["metadata"]["name"]}" has successfully progressed.'},
                    ] + ([self.failure[key]] if key in self.failure else [])
                elif kind == DS:
                    obj["status"] = {"desiredNumberScheduled": 1, "numberReady": ready}
        return self.raw


def _first_pod(b: _Builder, ns: str, name: str) -> Optional[str]:
    pods = b.by_workload.get((ns, name))
    return pods[0]["metadata"]["name"] if pods else None


def build_raw(vm: DemoVM, at: datetime, t0: datetime) -> RawState:
    b = _Builder(vm, at, t0)
    v = vm.name
    if v == FORBIDDEN and b.active(35):  # the login this kubeconfig uses was taken away
        raise Unreachable("API server unreachable", "HTTP 403 Forbidden")

    b.node()
    for s in services_of(vm):
        version = version_of(vm, s)
        if s.kind == D:
            b.deployment(s, version)
        elif s.kind in (SS, PG):
            b.stateful(s, version)
        elif s.kind == DS:
            b.daemonset(s, version)
        elif s.kind == CJ:
            b.cronjob(s, version)
        elif s.kind == JOB:
            b.job(s, version)
    b.static_pods()

    # ---- what every VM reports now and then
    up = (at - b.booted).total_seconds() / 60
    for ks in ("flux-system", "na-platform", "na-stage-products"):
        b.event("ReconciliationSucceeded", "Kustomization", ks, "flux-system",
                f"Reconciliation finished in {_n(ks + v, 8, 40) / 10}s, next run in 10m0s", count=up / 10,
                minutes_ago=(_minute(at) + _n(ks, 0, 10)) % 10 + 0.3, type="Normal")
    prom = "prometheus-kube-prometheus-stack-prometheus-0"
    ago = _minute(at) % 60 + 0.2  # thanos-sidecar was restarted at the full hour
    for reason, msg in (("Pulled", f'Container image "{OTHER_IMAGES["thanos-sidecar"][0]}:v0.35.1" already present on machine'),
                        ("Created", "Created container: thanos-sidecar"), ("Started", "Started container thanos-sidecar")):
        b.event(reason, "Pod", prom, MON, msg, count=up / 60, minutes_ago=ago, type="Normal")
    for ns, svc in ((KERNEL, "kernel-edge-agent"), (RADID, "radid-modular-runtime")):
        if pod := _first_pod(b, ns, svc):  # a pull secret the deployment names does not exist (the image pulls anyway)
            b.event("FailedToRetrieveImagePullSecret", "Pod", pod, ns,
                    f"Unable to retrieve some image pull secrets ({PULL_SECRET}); attempting to pull the image may not succeed.",
                    count=up / 2, minutes_ago=0.5 + _n(v + svc, 0, 30) / 10)

    # ---- incidents
    if b.disk_now:
        b.event("EvictionThresholdMet", "Node", vm.node, None, "Attempting to reclaim ephemeral-storage",
                count=b.full_for / 8 + 1, minutes_ago=1)
        b.event("FreeDiskSpaceFailed", "Node", vm.node, None,
                "(combined from similar events): Failed to garbage collect required amount of images. "
                "Attempted to free 5225826713 bytes, but only found 0 bytes eligible to free.",
                count=b.full_for / 5 + 1, minutes_ago=2.5)
        for s in services_of(vm):
            for p in b.by_workload.get((s.ns, s.name), []):
                if p["spec"]["nodeName"] is None:
                    b.event("FailedScheduling", "Pod", p["metadata"]["name"], s.ns, DISK_TAINTED,
                            count=b.full_for / 5 + 1, minutes_ago=_n(p["metadata"]["name"], 1, 40) / 10)
    if v == IDP_CRASH and b.active(840):
        b.event("BackOff", "Pod", "iam-idp-0", IAM,
                f"Back-off restarting failed container iam-idp-keycloak in pod iam-idp-0_{IAM}"
                f"({uuid.uuid5(uuid.NAMESPACE_URL, f'{v}/{IAM}/iam-idp-0')})", count=b.since(840) * 2, minutes_ago=0.5)
        b.event("Unhealthy", "Pod", "iam-idp-0", IAM, "Liveness probe failed: HTTP probe failed with statuscode: 503",
                count=b.since(840) / 7, minutes_ago=3)
    if v == REINSTALL and b.active(50):
        n = b.since(50)
        b.event("Unhealthy", "Pod", "automation-system-management-0", NAMESPACE,
                "Readiness probe failed: HTTP probe failed with statuscode: 503", count=n * 6, minutes_ago=0.2)
        b.event("BackOff", "Pod", "automation-system-management-1", NAMESPACE,
                "Back-off restarting failed container automation-system-management in pod "
                f"automation-system-management-1_{NAMESPACE}", count=n * 2, minutes_ago=0.5)
        if pod := _first_pod(b, NAMESPACE, "backend-for-frontend"):
            b.event("Failed", "Pod", pod, NAMESPACE, 'Error: secret "autocu-pgsql-db-app" not found', count=n * 3,
                    minutes_ago=0.4)
        for svc in ("configuration-management", "lifecycle-management"):
            if pod := _first_pod(b, NAMESPACE, svc):
                b.event("Unhealthy", "Pod", pod, NAMESPACE, "Readiness probe failed: HTTP probe failed with statuscode: 503",
                        count=n * 6, minutes_ago=0.3)
    if v == ROLLOUT:  # the same admission policy also stops telepresence from cleaning up
        b.event("FailedCreate", JOB, "uninstall-agents", "team-autocu-telepresence",
                f'(combined from similar events): Error creating: pods "uninstall-agents-{_h(v, 5)}" is forbidden: '
                "ValidatingAdmissionPolicy 'prevent-non-allowed-repositories' with binding 'prevent-non-allowed-repositories' "
                "denied request: Container is using an invalid image repository.", count=up * 7, minutes_ago=1.5)
    if v == NO_CPU:
        b.event("FailedScheduling", "Pod", "rhapsody-0", LNIENV, NO_CPU_LEFT, count=up / 30, minutes_ago=2)
        b.event("HealthCheckFailed", "Kustomization", "na-stage-products", "flux-system",
                "(combined from similar events): health check failed after 35.43836ms: failed early due to stalled "
                "resources: [HelmRelease/flux-system/rhapsody status: 'Failed']", count=up / 10, minutes_ago=4)
    if v == MAINTENANCE and b.active(90):
        b.event("NodeNotSchedulable", "Node", vm.node, None, f"Node {vm.node} status is now: NodeNotSchedulable",
                minutes_ago=b.since(90), type="Normal")
    return b.finish()


class DemoFleet:
    """Owns the demo timeline (anchored at app start) and produces snapshots."""

    def __init__(self, t0: Optional[datetime] = None):
        self.t0 = t0 or utcnow()
        self._vms = {vm.id: vm for vm in VMS}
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

    def delete_pods(self, ref: ClusterRef, settings: Settings, pods: list[tuple[str, str]],
                    kinds: Optional[Collection[FinishedKind]] = ("evicted",)) -> list[PodDeleteResult]:
        """The demo's stand-in for podactions.delete_pods: same checks, but it only hides the pods (a running pod
        is not started again either)."""
        raw = self._raw(ref.id, utcnow())  # raises Unreachable for a VM that is down, like a real cluster
        live = {(p["metadata"]["namespace"], p["metadata"]["name"]): p for p in raw.pods}
        excluded = set(settings.exclude_namespaces)
        out = []
        for ns, name in pods:
            reason = why_not(live.get((ns, name)), ns, excluded, kinds)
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
            snap.duration_ms = rng.randint(4000, 20000)
        except Unreachable as e:
            snap.reason, snap.error = e.reason, e.error
            snap.duration_ms = rng.randint(250, 600)
        return snap

    delete_evicted = delete_pods  # its first name, when only evicted pods could be deleted

    def read_logs(self, ref: ClusterRef, settings: Settings, namespace: str, pod: str, container: Optional[str],
                  tail_lines: Optional[int] = TAIL_LINES, previous: bool = False, after: Optional[str] = None) -> LogLines:
        """The demo's stand-in for podlogs.read_logs: made-up lines, one every few seconds while a container runs,
        and the errors a real cluster gives (a container that has not started, no previous run)."""
        now = utcnow()
        raw = self._raw(ref.id, now)  # raises Unreachable for a VM that is down
        p = next((x for x in raw.pods if (x["metadata"]["namespace"], x["metadata"]["name"]) == (namespace, pod)), None)
        if p is None:
            raise LogsError(404, f'pods "{pod}" not found')
        st = p["status"]
        mains = st.get("containerStatuses") or []
        statuses = (st.get("initContainerStatuses") or []) + mains
        if not statuses:
            why = "the pod was evicted" if st.get("reason") == "Evicted" else "PodInitializing"
            raise LogsError(400, f'container in pod "{pod}" is not available: {why}')
        cs = next((c for c in statuses if c["name"] == container), None) if container else (mains or statuses)[0]
        if cs is None:
            raise LogsError(400, f"container {container} is not valid for pod {pod}")
        name, state = cs["name"], cs["state"]
        started = _parse_time(p["metadata"]["creationTimestamp"]) + timedelta(seconds=30)
        crashed = False
        if previous:
            if not cs.get("restartCount"):
                raise LogsError(400, f'previous terminated container "{name}" in pod "{pod}" not found')
            start, end, crashed = started, started + timedelta(minutes=3), True
        elif "waiting" in state:
            reason = state["waiting"].get("reason", "")
            if not cs.get("restartCount") or reason in ("ContainerCreating", "ImagePullBackOff", "ErrImagePull"):
                raise LogsError(400, f'container "{name}" in pod "{pod}" is waiting to start: {reason}')
            # crashing: the kubelet gives the last run's lines
            start, end, crashed = now - timedelta(minutes=2), now - timedelta(minutes=1), True
        elif "terminated" in state:
            term = state["terminated"]
            end = _parse_time(term["finishedAt"]) if term.get("finishedAt") else started + timedelta(minutes=1)
            start, crashed = min(started, end - timedelta(seconds=20)), term.get("exitCode", 0) != 0
        else:
            start, end = _parse_time(state["running"]["startedAt"]), now
        lines = _demo_log(f"{namespace}/{pod}/{name}/{previous}", name, start, end, crashed)
        if after:
            last = line_time(after)
            return LogLines(lines=[ln for ln in lines if last is None or (line_time(ln) or now) > last])
        if tail_lines is None:
            return LogLines(lines=lines[-DEMO_MAX_LINES:], truncated=len(lines) > DEMO_MAX_LINES)
        return LogLines(lines=lines[-tail_lines:], more=len(lines) > tail_lines)

    def seed_history(self, store: Store, settings: Settings, hours: float = 24) -> None:
        """Fills the store with checks every interval over the past `hours`, as if the app had been running.
        Only the newest is stored whole: the older ones feed the history strip and the change log."""
        step = timedelta(minutes=settings.interval_minutes)
        n = int(hours * 60 / settings.interval_minutes)
        for ref in self.refs():
            prev = None
            for k in range(n, 0, -1):
                snap = self.collect(ref, settings, prev, at=self.t0 - k * step)
                store.save(snap, prev=prev, slim=k > 1)
                prev = snap
