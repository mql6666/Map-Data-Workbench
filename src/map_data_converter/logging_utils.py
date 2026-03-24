from __future__ import annotations

import logging
from collections import deque
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .settings import resolve_log_root

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s - %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
MAX_LOG_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 5


def configure_backend_logging(log_root: str | Path | None = None) -> Path:
    resolved_root = resolve_log_root(log_root)
    log_file = resolved_root / "api" / "server.log"
    _configure_logger("map_data_converter", log_file, console=True)
    _configure_logger("uvicorn", log_file, console=True)
    _configure_logger("uvicorn.error", log_file, console=True)
    _configure_logger("uvicorn.access", log_file, console=True)
    return log_file


def configure_desktop_logging(log_root: str | Path | None = None) -> Path:
    resolved_root = resolve_log_root(log_root)
    log_file = resolved_root / "desktop" / "client.log"
    _configure_logger("map_data_converter.desktop", log_file, console=True)
    return log_file


def list_log_files(log_root: str | Path | None = None) -> list[dict[str, Any]]:
    resolved_root = resolve_log_root(log_root)
    resolved_root.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for path in sorted(resolved_root.rglob("*")):
        if not path.is_file():
            continue
        stat = path.stat()
        relative_path = path.relative_to(resolved_root).as_posix()
        component = relative_path.split("/", 1)[0] if "/" in relative_path else "root"
        items.append(
            {
                "path": relative_path,
                "component": component,
                "size_bytes": int(stat.st_size),
                "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    return sorted(items, key=lambda item: item["modified_at"], reverse=True)


def read_log_file(
    log_root: str | Path | None,
    relative_path: str,
    *,
    lines: int = 300,
) -> dict[str, Any]:
    if lines <= 0:
        raise ValueError("lines must be greater than zero.")
    log_path = resolve_log_file_path(log_root, relative_path)
    if not log_path.exists():
        raise FileNotFoundError(f"Log file not found: {relative_path}")

    tail = deque(maxlen=lines)
    with log_path.open("r", encoding="utf-8", errors="replace") as source:
        for line in source:
            tail.append(line.rstrip("\n"))

    return {
        "path": log_path.relative_to(resolve_log_root(log_root)).as_posix(),
        "lines": lines,
        "content": "\n".join(tail),
        "size_bytes": int(log_path.stat().st_size),
    }


def delete_log_file(log_root: str | Path | None, relative_path: str) -> dict[str, Any]:
    log_path = resolve_log_file_path(log_root, relative_path)
    if not log_path.exists():
        raise FileNotFoundError(f"Log file not found: {relative_path}")
    log_path.unlink()
    return {
        "path": relative_path.replace("\\", "/"),
        "deleted": True,
    }


def resolve_log_file_path(log_root: str | Path | None, relative_path: str) -> Path:
    resolved_root = resolve_log_root(log_root)
    candidate = (resolved_root / relative_path).resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        raise ValueError("Invalid log file path.")
    return candidate


def _configure_logger(logger_name: str, log_file: Path, *, console: bool) -> None:
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    log_file.parent.mkdir(parents=True, exist_ok=True)

    for handler in list(logger.handlers):
        if getattr(handler, "_map_data_managed", False):
            logger.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=MAX_LOG_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)
    file_handler._map_data_managed = True  # type: ignore[attr-defined]
    logger.addHandler(file_handler)

    if console:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler.setLevel(logging.INFO)
        stream_handler._map_data_managed = True  # type: ignore[attr-defined]
        logger.addHandler(stream_handler)
