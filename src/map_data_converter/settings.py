from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

CONFIG_FILENAME = ".map-data-converter.json"
DEFAULT_DATA_STORE_DIRNAME = ".data-store"
DEFAULT_LOG_DIRNAME = ".logs"


@dataclass(slots=True)
class AppSettings:
    data_store_root: str = ""
    log_root: str = ""


def get_settings_path(base_dir: str | Path | None = None) -> Path:
    root = Path(base_dir) if base_dir is not None else Path.cwd()
    return root / CONFIG_FILENAME


def load_settings(base_dir: str | Path | None = None) -> AppSettings:
    settings_path = get_settings_path(base_dir)
    if not settings_path.exists():
        return AppSettings()

    payload = json.loads(settings_path.read_text(encoding="utf-8"))
    return AppSettings(
        data_store_root=str(payload.get("data_store_root", "") or ""),
        log_root=str(payload.get("log_root", "") or ""),
    )


def save_settings(settings: AppSettings, base_dir: str | Path | None = None) -> Path:
    settings_path = get_settings_path(base_dir)
    settings_path.write_text(
        json.dumps(
            {
                "data_store_root": settings.data_store_root,
                "log_root": settings.log_root,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return settings_path


def resolve_data_store_root(explicit_root: str | Path | None = None) -> Path:
    if explicit_root:
        return Path(explicit_root).expanduser().resolve()

    env_root = os.environ.get("MAP_DATA_STORE_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()

    settings = load_settings()
    if settings.data_store_root:
        return Path(settings.data_store_root).expanduser().resolve()

    return (Path.cwd() / DEFAULT_DATA_STORE_DIRNAME).resolve()


def resolve_log_root(explicit_root: str | Path | None = None) -> Path:
    if explicit_root:
        return Path(explicit_root).expanduser().resolve()

    env_root = os.environ.get("MAP_DATA_LOG_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()

    settings = load_settings()
    if settings.log_root:
        return Path(settings.log_root).expanduser().resolve()

    return (Path.cwd() / DEFAULT_LOG_DIRNAME).resolve()
