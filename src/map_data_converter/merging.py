from __future__ import annotations

import json
import math
import shutil
import zipfile
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image

from .tiles import FORMAT_MAP, SUPPORTED_TILE_FORMATS

SUPPORTED_RASTER_MERGE_MODES = {"horizontal", "vertical", "grid", "auto"}
SUPPORTED_RASTER_OUTPUT_FORMATS = {"png", "jpg", "jpeg", "tif", "tiff", "webp"}
SUPPORTED_RASTER_INPUT_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
    ".webp",
    ".bmp",
    ".img",
}


def merge_raster_images(
    input_paths: list[str | Path],
    output_path: str | Path,
    *,
    mode: str = "horizontal",
    output_format: str = "png",
    columns: int | None = None,
    quality: int = 90,
    background_color: tuple[int, int, int] = (255, 255, 255),
) -> dict[str, Any]:
    normalized_mode = mode.lower().strip()
    normalized_format = output_format.lower().lstrip(".")

    if normalized_mode not in SUPPORTED_RASTER_MERGE_MODES:
        raise ValueError(f"Unsupported raster merge mode: {mode}")
    if normalized_format not in SUPPORTED_RASTER_OUTPUT_FORMATS:
        raise ValueError(f"Unsupported raster output format: {output_format}")

    sources = [Path(path) for path in input_paths]
    if not sources:
        raise ValueError("At least one raster input is required.")

    images = []
    try:
        for source in sources:
            with Image.open(source) as image:
                images.append((source, image.copy()))

        if normalized_mode == "auto":
            normalized_mode = "horizontal" if len(images) <= 2 else "grid"

        width, height, placements = _calculate_raster_layout(images, normalized_mode, columns)
        merged = _create_raster_canvas(width, height, normalized_format, background_color)

        for index, (source, image) in enumerate(images):
            position = placements[index]
            _paste_raster_image(merged, image, position)

        destination = Path(output_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _save_raster_image(merged, destination, normalized_format, quality)

        return {
            "mode": normalized_mode,
            "output_format": normalized_format,
            "image_count": len(images),
            "width": width,
            "height": height,
            "sources": [source.name for source, _ in images],
            "output_bytes": destination.stat().st_size,
        }
    finally:
        for _, image in images:
            image.close()


def merge_tile_sources(
    source_roots: list[str | Path],
    output_archive: str | Path,
) -> dict[str, Any]:
    roots = [Path(root) for root in source_roots]
    if not roots:
        raise ValueError("At least one tile source is required.")

    archive_path = Path(output_archive)
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    staging_root = archive_path.parent / f".tile-merge-{uuid4().hex}"
    staging_root.mkdir(parents=True, exist_ok=False)

    try:
        copied_tiles: set[Path] = set()
        overridden_count = 0
        zoom_levels: set[int] = set()
        formats: set[str] = set()

        for root in roots:
            for source_path in sorted(root.rglob("*")):
                if not source_path.is_file():
                    continue
                normalized_suffix = source_path.suffix.lower().lstrip(".")
                if normalized_suffix not in SUPPORTED_TILE_FORMATS:
                    continue

                relative_tile_path = _canonical_tile_relative_path(source_path)
                if relative_tile_path is None:
                    continue

                zoom_levels.add(int(relative_tile_path.parts[0]))
                formats.add(normalized_suffix)

                target_path = staging_root / relative_tile_path
                if target_path.exists():
                    overridden_count += 1
                target_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_path, target_path)
                copied_tiles.add(relative_tile_path)

        if not copied_tiles:
            raise ValueError("No tile files were found in the provided sources.")

        summary = {
            "source_count": len(roots),
            "tile_count": len(copied_tiles),
            "overridden_count": overridden_count,
            "zoom_levels": sorted(zoom_levels),
            "formats": sorted(formats),
        }
        (staging_root / "manifest.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _archive_directory(staging_root, archive_path)
        summary["output_bytes"] = archive_path.stat().st_size
        return summary
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


def find_raster_inputs(root: str | Path) -> list[Path]:
    search_root = Path(root)
    return sorted(
        path
        for path in search_root.rglob("*")
        if path.is_file() and path.suffix.lower() in SUPPORTED_RASTER_INPUT_SUFFIXES
    )


def _calculate_raster_layout(
    images: list[tuple[Path, Image.Image]],
    mode: str,
    columns: int | None,
) -> tuple[int, int, list[tuple[int, int]]]:
    if mode == "horizontal":
        width = sum(image.width for _, image in images)
        height = max(image.height for _, image in images)
        placements: list[tuple[int, int]] = []
        cursor_x = 0
        for _, image in images:
            placements.append((cursor_x, (height - image.height) // 2))
            cursor_x += image.width
        return width, height, placements

    if mode == "vertical":
        width = max(image.width for _, image in images)
        height = sum(image.height for _, image in images)
        placements = []
        cursor_y = 0
        for _, image in images:
            placements.append(((width - image.width) // 2, cursor_y))
            cursor_y += image.height
        return width, height, placements

    grid_columns = columns if columns and columns > 0 else math.ceil(math.sqrt(len(images)))
    grid_rows = math.ceil(len(images) / grid_columns)
    cell_width = max(image.width for _, image in images)
    cell_height = max(image.height for _, image in images)
    width = cell_width * grid_columns
    height = cell_height * grid_rows
    placements = []
    for index, (_, image) in enumerate(images):
        row = index // grid_columns
        column = index % grid_columns
        x_offset = column * cell_width + (cell_width - image.width) // 2
        y_offset = row * cell_height + (cell_height - image.height) // 2
        placements.append((x_offset, y_offset))
    return width, height, placements


def _create_raster_canvas(
    width: int,
    height: int,
    output_format: str,
    background_color: tuple[int, int, int],
) -> Image.Image:
    if output_format in {"jpg", "jpeg", "tif", "tiff"}:
        return Image.new("RGB", (width, height), background_color)
    return Image.new("RGBA", (width, height), (255, 255, 255, 0))


def _paste_raster_image(
    canvas: Image.Image,
    image: Image.Image,
    position: tuple[int, int],
) -> None:
    prepared = image
    if canvas.mode == "RGBA" and image.mode != "RGBA":
        prepared = image.convert("RGBA")
    elif canvas.mode == "RGB" and image.mode != "RGB":
        prepared = image.convert("RGB")

    if canvas.mode == "RGBA" and prepared.mode == "RGBA":
        canvas.alpha_composite(prepared, position)
        return
    canvas.paste(prepared, position)


def _save_raster_image(
    image: Image.Image,
    output_path: Path,
    output_format: str,
    quality: int,
) -> None:
    save_kwargs: dict[str, int | bool] = {}
    if output_format in {"jpg", "jpeg"}:
        save_kwargs["quality"] = quality
        save_kwargs["optimize"] = True
    elif output_format == "png":
        save_kwargs["compress_level"] = 6
    elif output_format == "webp":
        save_kwargs["quality"] = quality

    image.save(output_path, FORMAT_MAP.get(output_format, "TIFF"), **save_kwargs)


def _canonical_tile_relative_path(source_path: Path) -> Path | None:
    parts = source_path.relative_to(source_path.anchor).parts if source_path.is_absolute() else source_path.parts
    if len(parts) < 3:
        return None

    zoom_part, x_part, filename = parts[-3], parts[-2], parts[-1]
    stem = Path(filename).stem
    if not zoom_part.isdigit() or not x_part.isdigit() or not stem.isdigit():
        return None
    return Path(zoom_part) / x_part / filename


def _archive_directory(source_root: Path, archive_path: Path) -> None:
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(source_root.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=path.relative_to(source_root).as_posix())
