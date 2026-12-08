"""Run the engine as an HTTP service.

    python -m edith_engine.serve --db data/edith.db --port 8100

Binds to loopback by default. The Flowsint stack reaches it over the compose
network; nothing about it should be exposed to the internet directly.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import uvicorn

from .api import create_app
from .cli import default_sources
from .net import SafeClient
from .store.sqlite import SqliteStore


def main() -> int:
    parser = argparse.ArgumentParser(prog="edith-engine", description="Serve the EDITH engine.")
    parser.add_argument("--db", default="data/edith.db")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    args = parser.parse_args()

    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    store = SqliteStore(args.db)
    http = SafeClient(proxy=os.environ.get("EDITH_PROXY") or None)
    app = create_app(store, default_sources(), http=http)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
