from __future__ import annotations

import argparse
import logging
import os

import uvicorn

from .logging_utils import configure_backend_logging

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="map-data-converter",
        description="Run the FastAPI server for map data conversion.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host.")
    parser.add_argument("--port", default=8000, type=int, help="Bind port.")
    parser.add_argument("--data-root", help="Managed data repository directory.")
    parser.add_argument("--log-root", help="Log output directory.")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.data_root:
        os.environ["MAP_DATA_STORE_ROOT"] = args.data_root
    if args.log_root:
        os.environ["MAP_DATA_LOG_ROOT"] = args.log_root
    log_file = configure_backend_logging(args.log_root)
    logger.info("Backend logging initialized: %s", log_file)
    uvicorn.run(
        "map_data_converter.app:create_app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        factory=True,
        log_config=None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
