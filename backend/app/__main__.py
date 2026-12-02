"""Start the dashboard:  python -m app  [--config path] [--port 8000]"""

from __future__ import annotations

import argparse
import logging

import uvicorn

from .config import load_settings
from .main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="VM / cluster health dashboard")
    parser.add_argument("--config", help="path to config.yaml (default: repo root config.yaml)")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1, this machine only)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--demo", action="store_true",
                        help="show a simulated fleet instead of real clusters (no Kubernetes access needed)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("kubernetes").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    local_only = args.host in ("127.0.0.1", "localhost", "::1")
    app = create_app(load_settings(args.config), demo=args.demo, local_only=local_only, config_path=args.config)
    print(f"\n  VM Dashboard{' (DEMO DATA)' if args.demo else ''}: http://{args.host}:{args.port}\n")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
