from __future__ import annotations

import json
import shutil
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .tiles import SUPPORTED_TILE_FORMATS


class TileServiceRegistry:
    def __init__(self, root: str | Path | None = None) -> None:
        base_root = Path(root) if root is not None else Path.cwd() / ".data-store"
        self.root = base_root / "published-services"

    def publish_archive(
        self,
        archive_path: str | Path,
        *,
        service_name: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        return self.publish_source(archive_path, service_name=service_name, base_url=base_url)

    def publish_source(
        self,
        source_path: str | Path,
        *,
        service_name: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        source_file = Path(source_path)
        if not source_file.exists():
            raise FileNotFoundError(f"File not found: {source_file}")

        service_id = uuid4().hex
        service_dir = self.root / service_id
        source_dir = service_dir / "source"
        extract_dir = service_dir / "extracted"
        tiles_dir = service_dir / "tiles"
        source_dir.mkdir(parents=True, exist_ok=False)
        extract_dir.mkdir(parents=True, exist_ok=True)
        tiles_dir.mkdir(parents=True, exist_ok=True)

        stored_archive = source_dir / source_file.name
        shutil.copy2(source_file, stored_archive)

        try:
            publish_result = self._ingest_published_source(stored_archive, extract_dir=extract_dir, tiles_dir=tiles_dir)
        except Exception:
            shutil.rmtree(service_dir, ignore_errors=True)
            raise

        record = {
            "service_id": service_id,
            "name": service_name.strip() if service_name and service_name.strip() else stored_archive.stem,
            "service_type": "xyz",
            "source_type": publish_result["source_type"],
            "source_filename": stored_archive.name,
            "tile_count": publish_result["tile_count"],
            "zoom_levels": sorted(publish_result["zoom_levels"]),
            "min_zoom": min(publish_result["zoom_levels"]),
            "max_zoom": max(publish_result["zoom_levels"]),
            "formats": sorted(publish_result["formats"]),
            "source_tile_scheme": publish_result["tile_scheme"],
            "preview_tile": publish_result["preview_tile"],
            "zoom_bounds": publish_result["zoom_bounds"],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        (service_dir / "record.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return self._decorate_record(record, base_url)

    def list_services(self, *, base_url: str | None = None) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        records = [
            self._decorate_record(self._load_record(record_path.parent.name), base_url)
            for record_path in self.root.glob("*/record.json")
        ]
        return sorted(records, key=lambda item: item["created_at"], reverse=True)

    def get_service(self, service_id: str, *, base_url: str | None = None) -> dict[str, Any]:
        record = self._load_record(service_id)
        return self._decorate_record(record, base_url)

    def delete_service(self, service_id: str) -> dict[str, Any]:
        record = self._load_record(service_id)
        shutil.rmtree(self.root / service_id, ignore_errors=True)
        return {
            "service_id": service_id,
            "name": record["name"],
            "deleted": True,
        }

    def resolve_tile_path(
        self,
        service_id: str,
        *,
        z: int,
        x: int,
        y: int,
        extension: str | None = None,
    ) -> Path:
        service_dir = self.root / service_id
        if not service_dir.exists():
            raise FileNotFoundError(f"Service not found: {service_id}")

        tile_dir = service_dir / "tiles" / str(z) / str(x)
        if not tile_dir.exists():
            raise FileNotFoundError(f"Tile not found: {service_id}/{z}/{x}/{y}")

        if extension:
            normalized_extension = extension.lower().lstrip(".")
            candidate = tile_dir / f"{y}.{normalized_extension}"
            if candidate.exists():
                return candidate
            raise FileNotFoundError(f"Tile not found: {service_id}/{z}/{x}/{y}.{normalized_extension}")

        for candidate_extension in sorted(SUPPORTED_TILE_FORMATS):
            candidate = tile_dir / f"{y}.{candidate_extension}"
            if candidate.exists():
                return candidate
        raise FileNotFoundError(f"Tile not found: {service_id}/{z}/{x}/{y}")

    def _load_record(self, service_id: str) -> dict[str, Any]:
        record_path = self.root / service_id / "record.json"
        if not record_path.exists():
            raise FileNotFoundError(f"Service not found: {service_id}")
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record = _upgrade_record_preview_metadata(record, tiles_dir=record_path.parent / "tiles", record_path=record_path)
        return record

    def _decorate_record(self, record: dict[str, Any], base_url: str | None) -> dict[str, Any]:
        result = dict(record)
        if base_url:
            root = base_url.rstrip("/")
            service_id = str(record["service_id"])
            result["url_template"] = f"{root}/services/xyz/{service_id}" + "/{z}/{x}/{y}"
            result["explicit_url_template"] = f"{root}/services/xyz/{service_id}" + "/{z}/{x}/{y}.{ext}"
            preview_tile = record.get("preview_tile")
            if isinstance(preview_tile, dict):
                z = preview_tile.get("z")
                x = preview_tile.get("x")
                y = preview_tile.get("y")
                ext = preview_tile.get("ext")
                if z is not None and x is not None and y is not None and ext:
                    result["preview_url"] = f"{root}/services/xyz/{service_id}/{z}/{x}/{y}.{ext}"
        return result

    def _ingest_published_source(self, source_path: Path, *, extract_dir: Path, tiles_dir: Path) -> dict[str, Any]:
        suffix = source_path.suffix.lower()
        if suffix == ".zip":
            with zipfile.ZipFile(source_path) as archive:
                archive.extractall(extract_dir)
            return _copy_tile_directory_to_service(extract_dir, tiles_dir, source_type="zip")

        if suffix == ".sqlite":
            return _extract_sqlite_tiles_to_service(source_path, tiles_dir)

        raise ValueError("Published service source must be a .zip tile archive or a .sqlite tile database.")


def _canonical_tile_relative_path(source_path: Path) -> Path | None:
    parts = source_path.relative_to(source_path.anchor).parts if source_path.is_absolute() else source_path.parts
    if len(parts) < 3:
        return None

    zoom_part, x_part, filename = parts[-3], parts[-2], parts[-1]
    stem = Path(filename).stem
    if not zoom_part.isdigit() or not x_part.isdigit() or not stem.isdigit():
        return None
    return Path(zoom_part) / x_part / filename


def _copy_tile_directory_to_service(source_root: Path, tiles_dir: Path, *, source_type: str) -> dict[str, Any]:
    tile_count = 0
    zoom_levels: set[int] = set()
    formats: set[str] = set()
    zoom_bounds: dict[int, dict[str, int]] = {}
    preview_tiles: dict[int, tuple[int, int, int, str]] = {}

    for candidate in sorted(source_root.rglob("*")):
        if not candidate.is_file():
            continue
        normalized_suffix = candidate.suffix.lower().lstrip(".")
        if normalized_suffix not in SUPPORTED_TILE_FORMATS:
            continue

        relative_tile_path = _canonical_tile_relative_path(candidate)
        if relative_tile_path is None:
            continue

        z_value = int(relative_tile_path.parts[0])
        x_value = int(relative_tile_path.parts[1])
        y_value = int(relative_tile_path.stem)
        _update_zoom_bounds(zoom_bounds, z_value, x_value, y_value)
        preview_tiles[z_value] = _select_preview_tile(preview_tiles.get(z_value), z_value, x_value, y_value, normalized_suffix)
        zoom_levels.add(z_value)
        formats.add(normalized_suffix)
        target_path = tiles_dir / relative_tile_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(candidate, target_path)
        tile_count += 1

    if tile_count == 0:
        raise ValueError("No tile files were found in the published source.")

    return {
        "source_type": source_type,
        "tile_count": tile_count,
        "zoom_levels": zoom_levels,
        "formats": formats,
        "tile_scheme": "xyz",
        "preview_tile": _select_default_preview_tile(zoom_bounds, preview_tiles),
        "zoom_bounds": _serialize_zoom_bounds(zoom_bounds),
    }


def _extract_sqlite_tiles_to_service(sqlite_path: Path, tiles_dir: Path) -> dict[str, Any]:
    tile_count = 0
    zoom_levels: set[int] = set()
    formats: set[str] = set()
    zoom_bounds: dict[int, dict[str, int]] = {}
    preview_tiles: dict[int, tuple[int, int, int, str]] = {}

    with sqlite3.connect(sqlite_path) as connection:
        info_row = _read_infos_row(connection)
        tile_scheme = str(info_row.get("tiletrans") or "xyz").lower()
        if tile_scheme not in {"xyz", "tms"}:
            tile_scheme = "xyz"
        content_type = str(info_row.get("contenttype") or "")
        preferred_extension = _extension_from_content_type(content_type)

        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND (name = 'blocks' OR name LIKE 'blocks\\_%' ESCAPE '\\')"
            )
        ]
        for table_name in sorted(table_names):
            query = f'SELECT z, x, y, tile FROM "{table_name}"'
            for z_value, x_value, y_value, tile_blob in connection.execute(query):
                if tile_blob is None:
                    continue
                extension = preferred_extension or _detect_tile_extension(bytes(tile_blob))
                if extension not in SUPPORTED_TILE_FORMATS:
                    continue

                y_xyz = int(y_value)
                if tile_scheme == "tms":
                    y_xyz = (2 ** int(z_value)) - 1 - int(y_value)

                tile_path = tiles_dir / str(z_value) / str(x_value) / f"{y_xyz}.{extension}"
                tile_path.parent.mkdir(parents=True, exist_ok=True)
                tile_path.write_bytes(bytes(tile_blob))

                z_int = int(z_value)
                x_int = int(x_value)
                y_int = int(y_xyz)
                _update_zoom_bounds(zoom_bounds, z_int, x_int, y_int)
                preview_tiles[z_int] = _select_preview_tile(preview_tiles.get(z_int), z_int, x_int, y_int, extension)
                zoom_levels.add(z_int)
                formats.add(extension)
                tile_count += 1

    if tile_count == 0:
        raise ValueError("No tile rows were found in the uploaded sqlite database.")

    return {
        "source_type": "sqlite",
        "tile_count": tile_count,
        "zoom_levels": zoom_levels,
        "formats": formats,
        "tile_scheme": tile_scheme,
        "preview_tile": _select_default_preview_tile(zoom_bounds, preview_tiles),
        "zoom_bounds": _serialize_zoom_bounds(zoom_bounds),
    }


def _read_infos_row(connection: sqlite3.Connection) -> dict[str, Any]:
    cursor = connection.execute("SELECT * FROM infos LIMIT 1")
    row = cursor.fetchone()
    if row is None:
        return {}
    columns = [description[0] for description in cursor.description or ()]
    return {column: row[index] for index, column in enumerate(columns)}


def _extension_from_content_type(content_type: str) -> str | None:
    normalized = content_type.lower().strip()
    if normalized == "image/png":
        return "png"
    if normalized == "image/jpeg":
        return "jpg"
    if normalized == "image/webp":
        return "webp"
    return None


def _detect_tile_extension(tile_blob: bytes) -> str | None:
    if tile_blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if tile_blob.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(tile_blob) >= 12 and tile_blob[:4] == b"RIFF" and tile_blob[8:12] == b"WEBP":
        return "webp"
    return None


def _select_preview_tile(
    current: tuple[int, int, int, str] | None,
    z_value: int,
    x_value: int,
    y_value: int,
    extension: str,
) -> tuple[int, int, int, str]:
    candidate = (z_value, x_value, y_value, extension)
    if current is None:
        return candidate
    return candidate if candidate[:3] < current[:3] else current


def _preview_tile_dict(preview_tile: tuple[int, int, int, str] | None) -> dict[str, Any] | None:
    if preview_tile is None:
        return None
    return {
        "z": preview_tile[0],
        "x": preview_tile[1],
        "y": preview_tile[2],
        "ext": preview_tile[3],
    }


def _update_zoom_bounds(zoom_bounds: dict[int, dict[str, int]], z_value: int, x_value: int, y_value: int) -> None:
    bucket = zoom_bounds.setdefault(
        z_value,
        {
            "min_x": x_value,
            "max_x": x_value,
            "min_y": y_value,
            "max_y": y_value,
            "count": 0,
        },
    )
    bucket["min_x"] = min(bucket["min_x"], x_value)
    bucket["max_x"] = max(bucket["max_x"], x_value)
    bucket["min_y"] = min(bucket["min_y"], y_value)
    bucket["max_y"] = max(bucket["max_y"], y_value)
    bucket["count"] += 1


def _serialize_zoom_bounds(zoom_bounds: dict[int, dict[str, int]]) -> dict[str, dict[str, int]]:
    return {str(z_value): dict(bounds) for z_value, bounds in sorted(zoom_bounds.items())}


def _select_default_preview_tile(
    zoom_bounds: dict[int, dict[str, int]],
    preview_tiles: dict[int, tuple[int, int, int, str]],
) -> dict[str, Any] | None:
    if not zoom_bounds or not preview_tiles:
        return None

    best_zoom = max(
        zoom_bounds,
        key=lambda z_value: (
            zoom_bounds[z_value]["count"],
            zoom_bounds[z_value]["max_x"] - zoom_bounds[z_value]["min_x"],
            zoom_bounds[z_value]["max_y"] - zoom_bounds[z_value]["min_y"],
            z_value,
        ),
    )
    best_bounds = zoom_bounds[best_zoom]
    _, _, _, extension = preview_tiles[best_zoom]
    center_x = (best_bounds["min_x"] + best_bounds["max_x"]) // 2
    center_y = (best_bounds["min_y"] + best_bounds["max_y"]) // 2
    return _preview_tile_dict((best_zoom, center_x, center_y, extension))


def _upgrade_record_preview_metadata(record: dict[str, Any], *, tiles_dir: Path, record_path: Path) -> dict[str, Any]:
    if record.get("zoom_bounds") and record.get("preview_tile"):
        return record
    if not tiles_dir.exists():
        return record

    zoom_bounds: dict[int, dict[str, int]] = {}
    preview_tiles: dict[int, tuple[int, int, int, str]] = {}
    for tile_path in sorted(tiles_dir.rglob("*.*")):
        if not tile_path.is_file():
            continue
        try:
            z_value = int(tile_path.parent.parent.name)
            x_value = int(tile_path.parent.name)
            y_value = int(tile_path.stem)
        except ValueError:
            continue
        extension = tile_path.suffix.lower().lstrip(".")
        if extension not in SUPPORTED_TILE_FORMATS:
            continue
        _update_zoom_bounds(zoom_bounds, z_value, x_value, y_value)
        preview_tiles[z_value] = _select_preview_tile(preview_tiles.get(z_value), z_value, x_value, y_value, extension)

    if not zoom_bounds:
        return record

    upgraded = dict(record)
    upgraded["zoom_bounds"] = _serialize_zoom_bounds(zoom_bounds)
    upgraded["preview_tile"] = _select_default_preview_tile(zoom_bounds, preview_tiles)
    record_path.write_text(json.dumps(upgraded, ensure_ascii=False, indent=2), encoding="utf-8")
    return upgraded
