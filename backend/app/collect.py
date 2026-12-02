"""One-off check from the command line (handy for scripting or a quick look):

    python -m app.collect            # summary of every cluster
    python -m app.collect --problems # also list every non-healthy VM, service and pod
    python -m app.collect --json     # full snapshot JSON
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from .clusters import discover_clusters
from .collector import collect_cluster
from .config import load_settings

ICON = {"healthy": "OK  ", "warning": "WARN", "unhealthy": "FAIL", "evicted": "EVIC", "unreachable": "DOWN", "pending": "... "}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one health check and print it")
    parser.add_argument("--config")
    parser.add_argument("--cluster", help="only this cluster id")
    parser.add_argument("--problems", action="store_true", help="list non-healthy items")
    parser.add_argument("--json", action="store_true", help="print full JSON")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    settings = load_settings(args.config)
    refs = [r for r in discover_clusters(settings) if not args.cluster or r.id == args.cluster]
    if not refs:
        print(f"No clusters found in: {settings.kubeconfigs}", file=sys.stderr)
        return 1

    for ref in refs:
        snap = collect_cluster(ref, settings)
        if args.json:
            print(snap.model_dump_json(indent=2))
            continue
        c = snap.counts
        print(f"[{ICON[snap.status]}] {snap.name}  (id={snap.id}, context={snap.context})")
        print(f"       {snap.reason}" + (f": {snap.error}" if snap.error else ""))
        if snap.reachable:
            print(
                f"       API {snap.server_version}, {snap.latency_ms}ms | VMs {c.nodes} | services {c.services} | "
                f"pods {c.pods} (unhealthy {c.pods_unhealthy}, warning {c.pods_warning}, evicted {c.pods_evicted}) | "
                f"warning events {c.warning_events} | metrics {'yes' if snap.metrics_available else 'no'}"
            )
        for err in snap.partial_errors:
            print(f"       note: {err}")
        if args.problems:
            for n in snap.nodes:
                print(f"         VM   [{ICON[n.status]}] {n.name} {n.reason or ''} cpu={n.cpu_percent}% mem={n.memory_percent}%")
            for s in snap.services:
                if s.status != "healthy" or s.evicted_count:
                    print(f"         SVC  [{ICON[s.status]}] {s.namespace}/{s.name} ({s.kind}) {s.reason or ''}"
                          + (f" evicted={s.evicted_count}" if s.evicted_count else ""))
                    for p in s.pods:
                        if p.status != "healthy":
                            print(f"              [{ICON[p.status]}] {p.name} on {p.node}: {p.reason} {p.message or ''}"[:220])
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
