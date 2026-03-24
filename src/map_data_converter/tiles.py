from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import uuid4

from PIL import Image

SUPPORTED_TILE_FORMATS = {"png", "jpg", "jpeg", "webp"}
SUPPORTED_TILE_COMPRESSION_MODES = {"archive", "lossless", "lossy"}
SUPPORTED_LOSSY_TILE_FORMATS = {"jpg", "jpeg", "webp"}
FORMAT_MAP = {
    "png": "PNG",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "webp": "WEBP",
}


def convert_tile_directory(
    input_dir: str | Path,
    output_dir: str | Path,
    target_format: str,
    source_format: str | None = None,
    quality: int = 90,
    background_color: tuple[int, int, int] = (255, 255, 255),
) -> list[Path]:
    input_root = Path(input_dir)
    output_root = Path(output_dir)
    normalized_target = target_format.lower().lstrip(".")

    if normalized_target not in SUPPORTED_TILE_FORMATS:
        raise ValueError(f"Unsupported target tile format: {target_format}")
    if source_format:
        normalized_source = source_format.lower().lstrip(".")
        if normalized_source not in SUPPORTED_TILE_FORMATS:
            raise ValueError(f"Unsupported source tile format: {source_format}")
        patterns = [f"*.{normalized_source}"]
    else:
        patterns = [f"*.{extension}" for extension in SUPPORTED_TILE_FORMATS]

    converted_files: list[Path] = []
    for pattern in patterns:
        for source_path in input_root.rglob(pattern):
            relative_parent = source_path.relative_to(input_root).parent
            target_path = output_root / relative_parent / f"{source_path.stem}.{normalized_target}"
            target_path.parent.mkdir(parents=True, exist_ok=True)
            _convert_tile_image(source_path, target_path, normalized_target, quality, background_color)
            converted_files.append(target_path)

    return sorted(converted_files)


def compress_tile_directory(
    input_dir: str | Path,
    output_archive: str | Path,
    mode: str,
    source_format: str | None = None,
    target_format: str | None = None,
    quality: int = 80,
    background_color: tuple[int, int, int] = (255, 255, 255),
) -> dict[str, int | str | None]:
    input_root = Path(input_dir)
    archive_path = Path(output_archive)
    normalized_mode = mode.lower().strip()

    if normalized_mode not in SUPPORTED_TILE_COMPRESSION_MODES:
        raise ValueError(f"Unsupported tile compression mode: {mode}")

    normalized_source = source_format.lower().lstrip(".") if source_format else None
    if normalized_source and normalized_source not in SUPPORTED_TILE_FORMATS:
        raise ValueError(f"Unsupported source tile format: {source_format}")

    normalized_target = target_format.lower().lstrip(".") if target_format else None
    if normalized_mode == "lossy":
        normalized_target = normalized_target or "webp"
        if normalized_target not in SUPPORTED_LOSSY_TILE_FORMATS:
            raise ValueError("Lossy tile compression only supports jpg, jpeg, or webp output.")
    elif normalized_target is not None and normalized_target not in SUPPORTED_TILE_FORMATS:
        raise ValueError(f"Unsupported target tile format: {target_format}")

    candidate_files = _find_tile_files(input_root, normalized_source)
    if not candidate_files:
        raise ValueError("No matching tile files were found in the input directory.")

    staging_root = archive_path.parent / f".tile-compression-{uuid4().hex}"
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    staging_root.mkdir(parents=True, exist_ok=False)
    try:
        for source_path in candidate_files:
            relative_path = source_path.relative_to(input_root)
            if normalized_mode == "archive":
                target_path = staging_root / relative_path
                target_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_path, target_path)
                continue

            if normalized_mode == "lossless":
                target_path = staging_root / relative_path
                target_path.parent.mkdir(parents=True, exist_ok=True)
                _lossless_compress_tile(source_path, target_path)
                continue

            assert normalized_target is not None
            target_path = staging_root / relative_path.with_suffix(f".{normalized_target}")
            target_path.parent.mkdir(parents=True, exist_ok=True)
            _convert_tile_image(source_path, target_path, normalized_target, quality, background_color)

        summary = {
            "mode": normalized_mode,
            "source_format": normalized_source,
            "target_format": normalized_target,
            "tile_count": len(candidate_files),
            "input_bytes": sum(path.stat().st_size for path in candidate_files),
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


def _convert_tile_image(
    source_path: Path,
    target_path: Path,
    target_format: str,
    quality: int,
    background_color: tuple[int, int, int],
) -> None:
    with Image.open(source_path) as image:
        prepared_image = image
        if target_format in {"jpg", "jpeg"} and image.mode in {"RGBA", "LA", "P"}:
            alpha_safe = image.convert("RGBA")
            background = Image.new("RGBA", alpha_safe.size, background_color + (255,))
            prepared_image = Image.alpha_composite(background, alpha_safe).convert("RGB")
        elif target_format in {"jpg", "jpeg"} and image.mode != "RGB":
            prepared_image = image.convert("RGB")

        save_kwargs: dict[str, int | bool] = {}
        if target_format in {"jpg", "jpeg"}:
            save_kwargs["quality"] = quality
            save_kwargs["optimize"] = True
        elif target_format == "webp":
            save_kwargs["quality"] = quality
        elif target_format == "png":
            save_kwargs["compress_level"] = 6

        prepared_image.save(target_path, FORMAT_MAP[target_format], **save_kwargs)


def _lossless_compress_tile(
    source_path: Path,
    target_path: Path,
) -> None:
    normalized_format = source_path.suffix.lower().lstrip(".")
    if normalized_format not in SUPPORTED_TILE_FORMATS:
        raise ValueError(f"Unsupported source tile format: {source_path.suffix}")

    if normalized_format == "png":
        with Image.open(source_path) as image:
            image.save(target_path, FORMAT_MAP["png"], optimize=True, compress_level=9)
        return

    shutil.copy2(source_path, target_path)


def _find_tile_files(input_root: Path, source_format: str | None = None) -> list[Path]:
    if source_format:
        patterns = [f"*.{source_format}"]
    else:
        patterns = [f"*.{extension}" for extension in SUPPORTED_TILE_FORMATS]

    candidates: list[Path] = []
    for pattern in patterns:
        candidates.extend(path for path in input_root.rglob(pattern) if path.is_file())
    return sorted(set(candidates))


def _archive_directory(source_root: Path, archive_path: Path) -> None:
    import zipfile

    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(source_root.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=path.relative_to(source_root).as_posix())
