from __future__ import annotations

import io
import importlib.util
import os
import sqlite3
from math import floor
from pathlib import Path
from threading import local
from typing import Any

import numpy as np
from PIL import Image


def _configure_rasterio_environment() -> None:
    spec = importlib.util.find_spec("rasterio")
    if spec is None or spec.origin is None:
        return
    rasterio_root = Path(spec.origin).resolve().parent
    proj_data = rasterio_root / "proj_data"
    gdal_data = rasterio_root / "gdal_data"

    if proj_data.exists():
        os.environ["PROJ_DATA"] = str(proj_data)
        os.environ["PROJ_LIB"] = str(proj_data)
    if gdal_data.exists():
        os.environ["GDAL_DATA"] = str(gdal_data)


_configure_rasterio_environment()

import rasterio
from rasterio.crs import CRS
from rasterio.enums import ColorInterp, Resampling
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds

SUPPORTED_TILE_SCHEMES = {"xyz", "tms"}
SUPPORTED_TILE_FORMATS = {"png", "jpg", "jpeg", "webp"}
SUPPORTED_TILE_OUTPUT_MODES = {"sqlite", "directory"}
WEB_MERCATOR_CRS = CRS.from_epsg(3857)
WGS84_CRS = CRS.from_epsg(4326)
WEB_MERCATOR_HALF_WORLD = 20037508.342789244

_thread_local = local()


def slice_raster_to_tiles(
    input_path: str | Path,
    output_archive: str | Path,
    *,
    min_zoom: int,
    max_zoom: int,
    tile_format: str = "png",
    tile_scheme: str = "xyz",
    tile_size: int = 256,
    quality: int = 90,
    threads: int = 4,
    background_color: tuple[int, int, int] = (255, 255, 255),
) -> dict[str, Any]:
    source_path, normalized_format, normalized_scheme = _validate_slice_inputs(
        input_path=input_path,
        tile_format=tile_format,
        tile_scheme=tile_scheme,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        tile_size=tile_size,
    )
    sqlite_path = Path(output_archive)

    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    if sqlite_path.suffix.lower() != ".sqlite":
        sqlite_path = sqlite_path.with_suffix(".sqlite")
    if sqlite_path.exists():
        sqlite_path.unlink()

    source_bounds_4326, tile_jobs, levels = _prepare_tile_jobs(source_path, min_zoom=min_zoom, max_zoom=max_zoom)

    summary = _build_sqlite_tile_store(
        sqlite_path=sqlite_path,
        source_path=source_path,
        source_bounds_4326=source_bounds_4326,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        tile_format=normalized_format,
        tile_scheme=normalized_scheme,
        tile_size=tile_size,
        quality=quality,
        background_color=background_color,
        threads=threads,
        tile_jobs=tile_jobs,
        levels=levels,
    )
    summary["output_path"] = str(sqlite_path)
    summary["output_bytes"] = sqlite_path.stat().st_size
    return summary


def slice_raster_to_tile_directory(
    input_path: str | Path,
    output_dir: str | Path,
    *,
    min_zoom: int,
    max_zoom: int,
    tile_format: str = "png",
    tile_scheme: str = "xyz",
    tile_size: int = 256,
    quality: int = 90,
    threads: int = 4,
    background_color: tuple[int, int, int] = (255, 255, 255),
) -> dict[str, Any]:
    source_path, normalized_format, normalized_scheme = _validate_slice_inputs(
        input_path=input_path,
        tile_format=tile_format,
        tile_scheme=tile_scheme,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        tile_size=tile_size,
    )
    output_root = Path(output_dir)
    if output_root.exists():
        if output_root.is_file():
            raise ValueError(f"输出路径已存在且不是目录：{output_root}")
        if any(output_root.iterdir()):
            raise ValueError(f"输出目录必须为空或不存在：{output_root}")
    output_root.mkdir(parents=True, exist_ok=True)

    source_bounds_4326, tile_jobs, levels = _prepare_tile_jobs(source_path, min_zoom=min_zoom, max_zoom=max_zoom)
    summary = _build_tile_directory(
        output_root=output_root,
        source_path=source_path,
        source_bounds_4326=source_bounds_4326,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        tile_format=normalized_format,
        tile_scheme=normalized_scheme,
        tile_size=tile_size,
        quality=quality,
        background_color=background_color,
        threads=threads,
        tile_jobs=tile_jobs,
        levels=levels,
    )
    summary["output_path"] = str(output_root)
    return summary


def get_tile_table_name(z: int, x: int, y: int) -> str:
    if 1 <= z <= 9:
        return "blocks"
    table_x = x // 512
    table_y = y // 512
    return f"blocks_{z}_{table_x}_{table_y}"


def tile_range_for_bounds(bounds_3857: tuple[float, float, float, float], zoom: int) -> tuple[int, int, int, int]:
    minx, miny, maxx, maxy = bounds_3857
    max_index = (2**zoom) - 1
    tile_span = (2 * WEB_MERCATOR_HALF_WORLD) / (2**zoom)
    epsilon = tile_span * 1e-9

    x_min = floor((minx + WEB_MERCATOR_HALF_WORLD) / tile_span)
    x_max = floor(((maxx - epsilon) + WEB_MERCATOR_HALF_WORLD) / tile_span)
    y_min_xyz = floor((WEB_MERCATOR_HALF_WORLD - maxy) / tile_span)
    y_max_xyz = floor((WEB_MERCATOR_HALF_WORLD - (miny + epsilon)) / tile_span)

    return (
        max(0, min(max_index, x_min)),
        max(0, min(max_index, x_max)),
        max(0, min(max_index, y_min_xyz)),
        max(0, min(max_index, y_max_xyz)),
    )


def tile_bounds_3857(z: int, x: int, y_xyz: int) -> tuple[float, float, float, float]:
    tile_span = (2 * WEB_MERCATOR_HALF_WORLD) / (2**z)
    left = -WEB_MERCATOR_HALF_WORLD + (x * tile_span)
    right = left + tile_span
    top = WEB_MERCATOR_HALF_WORLD - (y_xyz * tile_span)
    bottom = top - tile_span
    return (left, bottom, right, top)


def _validate_slice_inputs(
    *,
    input_path: str | Path,
    tile_format: str,
    tile_scheme: str,
    min_zoom: int,
    max_zoom: int,
    tile_size: int,
) -> tuple[Path, str, str]:
    source_path = Path(input_path)
    normalized_format = tile_format.lower().lstrip(".")
    normalized_scheme = tile_scheme.lower().strip()

    if normalized_format not in SUPPORTED_TILE_FORMATS:
        raise ValueError(f"Unsupported tile format: {tile_format}")
    if normalized_scheme not in SUPPORTED_TILE_SCHEMES:
        raise ValueError(f"Unsupported tile scheme: {tile_scheme}")
    if min_zoom < 0 or max_zoom < 0:
        raise ValueError("Zoom levels must be non-negative.")
    if max_zoom < min_zoom:
        raise ValueError("max_zoom must be greater than or equal to min_zoom.")
    if tile_size <= 0:
        raise ValueError("tile_size must be greater than zero.")
    if not source_path.exists():
        raise FileNotFoundError(f"Raster file not found: {source_path}")

    return source_path, normalized_format, normalized_scheme


def _prepare_tile_jobs(
    source_path: Path,
    *,
    min_zoom: int,
    max_zoom: int,
) -> tuple[tuple[float, float, float, float], list[tuple[int, int, int]], list[dict[str, int]]]:
    with rasterio.open(source_path) as dataset:
        if dataset.crs is None:
            raise ValueError("The raster dataset has no CRS information and cannot be sliced geospatially.")
        source_bounds_4326 = _normalize_lonlat_bounds(transform_bounds(dataset.crs, WGS84_CRS, *dataset.bounds, densify_pts=21))
        source_bounds_3857 = _normalize_mercator_bounds(
            transform_bounds(dataset.crs, WEB_MERCATOR_CRS, *dataset.bounds, densify_pts=21)
        )

    tile_jobs: list[tuple[int, int, int]] = []
    levels: list[dict[str, int]] = []
    for zoom in range(min_zoom, max_zoom + 1):
        x_min, x_max, y_min_xyz, y_max_xyz = tile_range_for_bounds(source_bounds_3857, zoom)
        x_count = x_max - x_min + 1
        y_count = y_max_xyz - y_min_xyz + 1
        levels.append(
            {
                "zoom": zoom,
                "x_min": x_min,
                "x_max": x_max,
                "y_min_xyz": y_min_xyz,
                "y_max_xyz": y_max_xyz,
                "tile_count": x_count * y_count,
            }
        )
        for x_index in range(x_min, x_max + 1):
            for y_index in range(y_min_xyz, y_max_xyz + 1):
                tile_jobs.append((zoom, x_index, y_index))

    if not tile_jobs:
        raise ValueError("No tiles intersect the raster bounds for the selected zoom levels.")

    return source_bounds_4326, tile_jobs, levels


def _build_sqlite_tile_store(
    *,
    sqlite_path: Path,
    source_path: Path,
    source_bounds_4326: tuple[float, float, float, float],
    min_zoom: int,
    max_zoom: int,
    tile_format: str,
    tile_scheme: str,
    tile_size: int,
    quality: int,
    background_color: tuple[int, int, int],
    threads: int,
    tile_jobs: list[tuple[int, int, int]],
    levels: list[dict[str, int]],
) -> dict[str, Any]:
    connection = sqlite3.connect(sqlite_path)
    try:
        # Keep the output as a single SQLite file without WAL sidecars.
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA temp_store=MEMORY")
        connection.execute("PRAGMA foreign_keys=OFF")
        _create_infos_table(connection)

        created_tables: set[str] = set()
        written_tile_count = 0

        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=max(1, threads)) as executor:
            futures = [
                executor.submit(
                    _render_tile,
                    source_path,
                    zoom,
                    x_index,
                    y_xyz,
                    tile_format,
                    tile_scheme,
                    tile_size,
                    quality,
                    background_color,
                )
                for zoom, x_index, y_xyz in tile_jobs
            ]
            for future in futures:
                rendered = future.result()
                if rendered is None:
                    continue

                zoom, x_index, y_store, tile_payload = rendered
                table_name = get_tile_table_name(zoom, x_index, y_store)
                if table_name not in created_tables:
                    _create_block_table(connection, table_name)
                    created_tables.add(table_name)
                connection.execute(
                    f'INSERT OR REPLACE INTO "{table_name}" (z, x, y, tile) VALUES (?, ?, ?, ?)',
                    (zoom, x_index, y_store, tile_payload),
                )
                written_tile_count += 1

        if written_tile_count == 0:
            raise ValueError("No non-empty tiles were generated for the provided raster bounds.")

        _write_infos_row(
            connection,
            source_path=source_path,
            bounds_4326=source_bounds_4326,
            min_zoom=min_zoom,
            max_zoom=max_zoom,
            tile_scheme=tile_scheme,
            tile_format=tile_format,
            tile_size=tile_size,
        )
        connection.commit()

        return {
            "db_type": "sqlite",
            "tile_format": tile_format,
            "tile_scheme": tile_scheme,
            "tile_size": tile_size,
            "threads": max(1, threads),
            "min_zoom": min_zoom,
            "max_zoom": max_zoom,
            "tile_count": written_tile_count,
            "table_count": len(created_tables),
            "levels": levels,
        }
    finally:
        connection.close()


def _build_tile_directory(
    *,
    output_root: Path,
    source_path: Path,
    source_bounds_4326: tuple[float, float, float, float],
    min_zoom: int,
    max_zoom: int,
    tile_format: str,
    tile_scheme: str,
    tile_size: int,
    quality: int,
    background_color: tuple[int, int, int],
    threads: int,
    tile_jobs: list[tuple[int, int, int]],
    levels: list[dict[str, int]],
) -> dict[str, Any]:
    written_tile_count = 0
    total_bytes = 0

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=max(1, threads)) as executor:
        futures = [
            executor.submit(
                _render_tile,
                source_path,
                zoom,
                x_index,
                y_xyz,
                tile_format,
                tile_scheme,
                tile_size,
                quality,
                background_color,
            )
            for zoom, x_index, y_xyz in tile_jobs
        ]
        for future in futures:
            rendered = future.result()
            if rendered is None:
                continue

            zoom, x_index, y_store, tile_payload = rendered
            tile_path = output_root / str(zoom) / str(x_index) / f"{y_store}.{tile_format}"
            tile_path.parent.mkdir(parents=True, exist_ok=True)
            tile_path.write_bytes(tile_payload)
            written_tile_count += 1
            total_bytes += len(tile_payload)

    if written_tile_count == 0:
        raise ValueError("No non-empty tiles were generated for the provided raster bounds.")

    return {
        "db_type": "directory",
        "tile_format": tile_format,
        "tile_scheme": tile_scheme,
        "tile_size": tile_size,
        "threads": max(1, threads),
        "min_zoom": min_zoom,
        "max_zoom": max_zoom,
        "tile_count": written_tile_count,
        "total_bytes": total_bytes,
        "bounds_4326": {
            "minx": source_bounds_4326[0],
            "miny": source_bounds_4326[1],
            "maxx": source_bounds_4326[2],
            "maxy": source_bounds_4326[3],
        },
        "levels": levels,
    }


def _render_tile(
    source_path: Path,
    zoom: int,
    x_index: int,
    y_xyz: int,
    tile_format: str,
    tile_scheme: str,
    tile_size: int,
    quality: int,
    background_color: tuple[int, int, int],
) -> tuple[int, int, int, bytes] | None:
    dataset = _get_thread_local_dataset(source_path)
    left, bottom, right, top = tile_bounds_3857(zoom, x_index, y_xyz)
    transform = from_bounds(left, bottom, right, top, tile_size, tile_size)
    add_alpha = not _dataset_has_alpha(dataset)

    with WarpedVRT(
        dataset,
        crs=WEB_MERCATOR_CRS,
        transform=transform,
        width=tile_size,
        height=tile_size,
        resampling=Resampling.bilinear,
        add_alpha=add_alpha,
    ) as vrt:
        tile_array = vrt.read()

    rendered = _encode_tile(tile_array, tile_format, quality, background_color)
    if rendered is None:
        return None

    y_store = y_xyz if tile_scheme == "xyz" else ((2**zoom) - 1 - y_xyz)
    return (zoom, x_index, y_store, rendered)


def _dataset_has_alpha(dataset: rasterio.io.DatasetReader) -> bool:
    return any(color_interp == ColorInterp.alpha for color_interp in dataset.colorinterp)


def _encode_tile(
    tile_array: np.ndarray,
    tile_format: str,
    quality: int,
    background_color: tuple[int, int, int],
) -> bytes | None:
    if tile_array.ndim != 3 or tile_array.shape[1] == 0 or tile_array.shape[2] == 0:
        return None

    prepared = _prepare_image_array(tile_array)
    alpha = prepared[:, :, 3]
    if int(alpha.max()) == 0:
        return None

    image = Image.fromarray(prepared, mode="RGBA")
    output = io.BytesIO()

    if tile_format in {"jpg", "jpeg"}:
        background = Image.new("RGBA", image.size, background_color + (255,))
        composed = Image.alpha_composite(background, image).convert("RGB")
        composed.save(output, format="JPEG", quality=quality, optimize=True)
        return output.getvalue()

    if tile_format == "webp":
        image.save(output, format="WEBP", quality=quality)
        return output.getvalue()

    image.save(output, format="PNG", compress_level=6)
    return output.getvalue()


def _prepare_image_array(tile_array: np.ndarray) -> np.ndarray:
    bands, height, width = tile_array.shape
    converted = np.zeros((bands, height, width), dtype=np.uint8)
    for index in range(bands):
        converted[index] = _to_uint8(tile_array[index])

    if bands == 1:
        grayscale = converted[0]
        alpha = np.where(grayscale > 0, 255, 0).astype(np.uint8)
        return np.stack([grayscale, grayscale, grayscale, alpha], axis=-1)

    if bands == 2:
        grayscale = converted[0]
        alpha = converted[1]
        return np.stack([grayscale, grayscale, grayscale, alpha], axis=-1)

    if bands == 3:
        alpha = np.where(np.max(converted[:3], axis=0) > 0, 255, 0).astype(np.uint8)
        return np.stack([converted[0], converted[1], converted[2], alpha], axis=-1)

    return np.stack([converted[0], converted[1], converted[2], converted[-1]], axis=-1)


def _to_uint8(array: np.ndarray) -> np.ndarray:
    if array.dtype == np.uint8:
        return array

    finite = array[np.isfinite(array)]
    if finite.size == 0:
        return np.zeros(array.shape, dtype=np.uint8)

    min_value = float(finite.min())
    max_value = float(finite.max())
    if max_value <= min_value:
        clipped = np.clip(array, 0, 255)
        return np.nan_to_num(clipped, nan=0.0).astype(np.uint8)

    if np.issubdtype(array.dtype, np.floating) and max_value <= 1.0 and min_value >= 0.0:
        scaled = np.clip(array, 0.0, 1.0) * 255.0
        return np.nan_to_num(scaled, nan=0.0).astype(np.uint8)

    scaled = (array.astype(np.float32) - min_value) / (max_value - min_value)
    scaled = np.clip(scaled, 0.0, 1.0) * 255.0
    return np.nan_to_num(scaled, nan=0.0).astype(np.uint8)


def _get_thread_local_dataset(source_path: Path) -> rasterio.io.DatasetReader:
    current = getattr(_thread_local, "dataset", None)
    current_path = getattr(_thread_local, "dataset_path", None)
    if current is None or current.closed or current_path != str(source_path):
        if current is not None and not current.closed:
            current.close()
        _thread_local.dataset = rasterio.open(source_path)
        _thread_local.dataset_path = str(source_path)
    return _thread_local.dataset


def _create_infos_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS infos ("
        "minx REAL,"
        "miny REAL,"
        "maxx REAL,"
        "maxy REAL,"
        "minlevel INTEGER,"
        "maxlevel INTEGER,"
        "source VARCHAR(255),"
        "type VARCHAR(20),"
        "tiletrans VARCHAR(20),"
        "zip INTEGER,"
        "cur_level INTEGER,"
        "cur_x INTEGER,"
        "cur_y INTEGER,"
        "layerjson BLOB,"
        "contenttype VARCHAR(20),"
        "proj INTEGER,"
        "tmsxml BLOB,"
        "tilesize INTEGER"
        ")"
    )


def _create_block_table(connection: sqlite3.Connection, table_name: str) -> None:
    connection.execute(
        f'CREATE TABLE IF NOT EXISTS "{table_name}" ('
        "z INTEGER,"
        "x INTEGER,"
        "y INTEGER,"
        "tile BLOB,"
        "PRIMARY KEY (z, x, y)"
        ")"
    )


def _write_infos_row(
    connection: sqlite3.Connection,
    *,
    source_path: Path,
    bounds_4326: tuple[float, float, float, float],
    min_zoom: int,
    max_zoom: int,
    tile_scheme: str,
    tile_format: str,
    tile_size: int,
) -> None:
    content_type = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
    }[tile_format]
    connection.execute("DELETE FROM infos")
    connection.execute(
        "INSERT INTO infos ("
        "minx, miny, maxx, maxy, minlevel, maxlevel, source, type, tiletrans, zip, "
        "cur_level, cur_x, cur_y, layerjson, contenttype, proj, tmsxml, tilesize"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            bounds_4326[0],
            bounds_4326[1],
            bounds_4326[2],
            bounds_4326[3],
            min_zoom,
            max_zoom,
            source_path.name,
            "image",
            tile_scheme,
            0,
            max_zoom,
            0,
            0,
            None,
            content_type,
            3857,
            None,
            tile_size,
        ),
    )


def _normalize_mercator_bounds(bounds: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = bounds
    return (
        max(-WEB_MERCATOR_HALF_WORLD, min(WEB_MERCATOR_HALF_WORLD, minx)),
        max(-WEB_MERCATOR_HALF_WORLD, min(WEB_MERCATOR_HALF_WORLD, miny)),
        max(-WEB_MERCATOR_HALF_WORLD, min(WEB_MERCATOR_HALF_WORLD, maxx)),
        max(-WEB_MERCATOR_HALF_WORLD, min(WEB_MERCATOR_HALF_WORLD, maxy)),
    )


def _normalize_lonlat_bounds(bounds: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = bounds
    return (
        max(-180.0, min(180.0, minx)),
        max(-90.0, min(90.0, miny)),
        max(-180.0, min(180.0, maxx)),
        max(-90.0, min(90.0, maxy)),
    )
