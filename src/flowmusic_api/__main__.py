"""``python -m flowmusic_api`` entry point."""

from __future__ import annotations

import argparse
import os

from . import __version__


def main() -> None:
    parser = argparse.ArgumentParser(prog="flowmusic-api", description="Run the FlowMusic API server.")
    parser.add_argument("--host", default=os.environ.get("FLOWMUSIC_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("FLOWMUSIC_PORT", "8000")))
    parser.add_argument("--reload", action="store_true", help="Auto-reload on code changes (development).")
    parser.add_argument("--workers", type=int, default=1, help="Uvicorn worker processes (keep 1: SQLite + session).")
    parser.add_argument("--version", action="version", version=f"flowmusic-api {__version__}")
    args = parser.parse_args()

    import uvicorn

    uvicorn.run(
        "flowmusic_api.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        workers=args.workers if not args.reload else 1,
        log_level=os.environ.get("FLOWMUSIC_LOG_LEVEL", "info").lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
