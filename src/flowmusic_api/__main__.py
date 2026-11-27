"""``python -m flowmusic_api`` entry point."""

from __future__ import annotations

import argparse

from . import __version__
from .config import Settings


def main() -> None:
    settings = Settings()
    parser = argparse.ArgumentParser(prog="flowmusic-api", description="Run the FlowMusic API server.")
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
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
        log_level=settings.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
