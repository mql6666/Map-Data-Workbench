from pathlib import Path
import shutil

import httpx

from map_data_converter.desktop_api import (
    extract_download_filename,
    normalize_base_url,
    prepare_vector_upload,
    suggested_tile_filename,
    suggested_vector_filename,
)


def test_normalize_base_url_adds_scheme_and_removes_trailing_slash() -> None:
    assert normalize_base_url("127.0.0.1:8000/") == "http://127.0.0.1:8000"


def test_normalize_base_url_maps_wildcard_host_to_loopback() -> None:
    assert normalize_base_url("http://0.0.0.0:8088") == "http://127.0.0.1:8088"


def test_extract_download_filename_prefers_header_name() -> None:
    headers = httpx.Headers({"content-disposition": 'attachment; filename="result.kml"'})
    assert extract_download_filename(headers, "fallback.txt") == "result.kml"


def test_suggested_vector_filename_handles_shapefile_zip() -> None:
    assert suggested_vector_filename("D:/data/input.geojson", "shp") == "input-shapefile.zip"


def test_suggested_tile_filename_returns_zip_name() -> None:
    assert suggested_tile_filename("webp") == "tiles-webp.zip"


def test_prepare_vector_upload_packages_shapefile_bundle(tmp_path: Path) -> None:
    source_root = tmp_path / "shp"
    source_root.mkdir()
    for suffix in (".shp", ".shx", ".dbf", ".prj"):
        (source_root / f"sample{suffix}").write_text("x", encoding="utf-8")

    prepared = prepare_vector_upload(source_root / "sample.shp")
    try:
        assert prepared.path.suffix.lower() == ".zip"
        assert prepared.path.exists()
    finally:
        if prepared.cleanup_dir:
            shutil.rmtree(prepared.cleanup_dir, ignore_errors=True)


def test_prepare_vector_upload_accepts_directory_with_single_shapefile(tmp_path: Path) -> None:
    source_root = tmp_path / "dataset"
    source_root.mkdir()
    for suffix in (".shp", ".dbf"):
        (source_root / f"conflict{suffix}").write_text("x", encoding="utf-8")

    prepared = prepare_vector_upload(source_root)
    try:
        assert prepared.path.suffix.lower() == ".zip"
    finally:
        if prepared.cleanup_dir:
            shutil.rmtree(prepared.cleanup_dir, ignore_errors=True)
