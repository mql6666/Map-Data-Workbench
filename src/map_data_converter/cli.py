from __future__ import annotations

import argparse
from pathlib import Path

from .tiles import SUPPORTED_TILE_FORMATS, convert_tile_directory
from .vector import SUPPORTED_VECTOR_FORMATS, convert_vector_dataset


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="map-data-converter",
        description="Convert vector geospatial data, CRS coordinates, and tile image formats.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    vector_parser = subparsers.add_parser(
        "vector",
        help="Convert vector data formats such as GeoJSON, KML, and SHP.",
    )
    _add_common_vector_arguments(vector_parser)

    crs_parser = subparsers.add_parser(
        "crs",
        help="Transform vector dataset coordinates into a target CRS.",
    )
    _add_common_vector_arguments(crs_parser, require_target_crs=True)

    tile_parser = subparsers.add_parser(
        "tiles",
        help="Convert map tile image files between PNG, JPG, and WEBP.",
    )
    tile_parser.add_argument("--input-dir", required=True, type=Path, help="Tile root directory.")
    tile_parser.add_argument("--output-dir", required=True, type=Path, help="Output tile root directory.")
    tile_parser.add_argument(
        "--target-format",
        required=True,
        choices=sorted(SUPPORTED_TILE_FORMATS),
        help="Output tile image format.",
    )
    tile_parser.add_argument(
        "--source-format",
        choices=sorted(SUPPORTED_TILE_FORMATS),
        help="Optional source format filter.",
    )
    tile_parser.add_argument(
        "--quality",
        type=int,
        default=90,
        help="Compression quality for JPG and WEBP output.",
    )
    tile_parser.set_defaults(handler=_handle_tiles)

    return parser


def _add_common_vector_arguments(
    parser: argparse.ArgumentParser,
    require_target_crs: bool = False,
) -> None:
    parser.add_argument("--input", required=True, type=Path, help="Source vector file.")
    parser.add_argument("--output", required=True, type=Path, help="Target vector file.")
    parser.add_argument("--source-crs", help="Input CRS such as EPSG:4326.")
    parser.add_argument(
        "--target-crs",
        required=require_target_crs,
        help="Target CRS such as EPSG:3857.",
    )
    parser.set_defaults(handler=_handle_vector)


def _handle_vector(args: argparse.Namespace) -> int:
    convert_vector_dataset(
        input_path=args.input,
        output_path=args.output,
        source_crs=args.source_crs,
        target_crs=args.target_crs,
    )
    return 0


def _handle_tiles(args: argparse.Namespace) -> int:
    convert_tile_directory(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        target_format=args.target_format,
        source_format=args.source_format,
        quality=args.quality,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate_args(args, parser)
    return args.handler(args)


def _validate_args(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if getattr(args, "command", None) in {"vector", "crs"}:
        input_suffix = args.input.suffix.lower().lstrip(".")
        output_suffix = args.output.suffix.lower().lstrip(".")
        if input_suffix not in SUPPORTED_VECTOR_FORMATS:
            parser.error(f"Unsupported input vector format: {args.input.suffix}")
        if output_suffix not in SUPPORTED_VECTOR_FORMATS:
            parser.error(f"Unsupported output vector format: {args.output.suffix}")
