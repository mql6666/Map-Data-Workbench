import io
import json
import sqlite3
import zipfile
from pathlib import Path

import numpy as np
import rasterio
from fastapi.testclient import TestClient
from PIL import Image
from rasterio.transform import from_bounds

from map_data_converter.app import app, create_app
from map_data_converter.data_store import LocalDataStore

client = TestClient(app)


def _build_client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(data_store=LocalDataStore(tmp_path / "data-store"), log_root=tmp_path / "logs"))


def _build_geotiff_bytes() -> bytes:
    width = 64
    height = 64
    transform = from_bounds(100.0, 20.0, 110.0, 30.0, width, height)
    red = np.full((height, width), 255, dtype=np.uint8)
    green = np.zeros((height, width), dtype=np.uint8)
    blue = np.full((height, width), 64, dtype=np.uint8)

    with rasterio.MemoryFile() as memory_file:
        with memory_file.open(
            driver="GTiff",
            width=width,
            height=height,
            count=3,
            dtype="uint8",
            crs="EPSG:4326",
            transform=transform,
        ) as dataset:
            dataset.write(red, 1)
            dataset.write(green, 2)
            dataset.write(blue, 3)
        return memory_file.read()


def test_health_endpoint() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "data_store_root" in payload


def test_vector_convert_endpoint_returns_kml() -> None:
    payload = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.391, 39.907]},
                "properties": {"name": "beijing"},
            }
        ],
    }

    response = client.post(
        "/api/v1/vector/convert",
        data={"output_format": "kml", "source_crs": "EPSG:4326"},
        files={"input_file": ("source.geojson", json.dumps(payload), "application/geo+json")},
    )

    assert response.status_code == 200
    assert 'filename="source.kml"' in response.headers["content-disposition"]
    assert response.headers["content-type"].startswith("application/vnd.google-earth.kml+xml")
    assert "<name>beijing</name>" in response.text


def test_vector_transform_endpoint_returns_geojson() -> None:
    payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [1.0, 1.0]},
                "properties": {"name": "sample"},
            }
        ],
    }

    response = client.post(
        "/api/v1/vector/transform",
        data={
            "output_format": "geojson",
            "source_crs": "EPSG:4326",
            "target_crs": "EPSG:3857",
        },
        files={"input_file": ("source.geojson", json.dumps(payload), "application/geo+json")},
    )

    assert response.status_code == 200
    result = response.json()
    x, y = result["features"][0]["geometry"]["coordinates"]
    assert round(x, 2) == 111319.49
    assert round(y, 2) == 111325.14


def test_tile_convert_endpoint_returns_zip() -> None:
    image_buffer = io.BytesIO()
    Image.new("RGBA", (8, 8), (255, 0, 0, 128)).save(image_buffer, format="PNG")
    image_buffer.seek(0)

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("1/2/3.png", image_buffer.getvalue())
    archive_buffer.seek(0)

    response = client.post(
        "/api/v1/tiles/convert",
        data={"target_format": "jpg", "source_format": "png", "quality": "80"},
        files={"archive": ("tiles.zip", archive_buffer.getvalue(), "application/zip")},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert "1/2/3.jpg" in archive.namelist()


def test_data_management_import_query_preview_and_download(tmp_path: Path) -> None:
    temp_client = _build_client(tmp_path)
    payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
                "properties": {"name": "hangzhou"},
            }
        ],
    }

    import_response = temp_client.post(
        "/api/v1/data/import",
        files={"input_file": ("sample.geojson", json.dumps(payload), "application/geo+json")},
    )

    assert import_response.status_code == 200
    asset = import_response.json()
    asset_id = asset["asset_id"]

    list_response = temp_client.get("/api/v1/data/assets", params={"q": "sample"})
    assert list_response.status_code == 200
    assert list_response.json()["total"] == 1

    metadata_response = temp_client.get(f"/api/v1/data/assets/{asset_id}/metadata")
    assert metadata_response.status_code == 200
    assert metadata_response.json()["metadata"]["feature_count"] == 1

    preview_response = temp_client.get(f"/api/v1/data/assets/{asset_id}/preview")
    assert preview_response.status_code == 200
    assert preview_response.json()["kind"] == "vector"

    download_response = temp_client.get(f"/api/v1/data/assets/{asset_id}/download")
    assert download_response.status_code == 200
    assert download_response.headers["content-type"].startswith("application/")

    delete_response = temp_client.delete(f"/api/v1/data/assets/{asset_id}")
    assert delete_response.status_code == 200
    assert delete_response.json()["deleted"] is True
    assert temp_client.get("/api/v1/data/assets").json()["total"] == 0


def test_data_management_batch_export_returns_zip(tmp_path: Path) -> None:
    temp_client = _build_client(tmp_path)
    first_payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
                "properties": {"name": "first"},
            }
        ],
    }
    second_payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [121.0, 31.0]},
                "properties": {"name": "second"},
            }
        ],
    }

    first_asset = temp_client.post(
        "/api/v1/data/import",
        files={"input_file": ("first.geojson", json.dumps(first_payload), "application/geo+json")},
    ).json()
    second_asset = temp_client.post(
        "/api/v1/data/import",
        files={"input_file": ("second.geojson", json.dumps(second_payload), "application/geo+json")},
    ).json()

    response = temp_client.post(
        "/api/v1/data/assets/export-batch",
        json={"asset_ids": [first_asset["asset_id"], second_asset["asset_id"]]},
    )

    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert "manifest.json" in archive.namelist()
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        assert manifest["asset_count"] == 2


def test_tile_compress_endpoint_returns_lossy_archive(tmp_path: Path) -> None:
    temp_client = _build_client(tmp_path)
    image_buffer = io.BytesIO()
    Image.new("RGBA", (8, 8), (255, 0, 0, 128)).save(image_buffer, format="PNG")
    image_buffer.seek(0)

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("1/2/3.png", image_buffer.getvalue())
    archive_buffer.seek(0)

    response = temp_client.post(
        "/api/v1/tiles/compress",
        data={"mode": "lossy", "source_format": "png", "target_format": "webp", "quality": "70"},
        files={"archive": ("tiles.zip", archive_buffer.getvalue(), "application/zip")},
    )

    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert "1/2/3.webp" in archive.namelist()
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        assert manifest["mode"] == "lossy"


def test_tile_slice_endpoint_returns_sqlite_database(tmp_path: Path) -> None:
    temp_client = _build_client(tmp_path)
    raster_bytes = _build_geotiff_bytes()

    response = temp_client.post(
        "/api/v1/tiles/slice",
        data={
            "min_zoom": "0",
            "max_zoom": "1",
            "tile_format": "png",
            "tile_scheme": "xyz",
            "tile_size": "256",
            "threads": "2",
        },
        files={"input_file": ("source.tif", raster_bytes, "image/tiff")},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.sqlite3")

    sqlite_path = tmp_path / "tiles.sqlite"
    sqlite_path.write_bytes(response.content)
    with sqlite3.connect(sqlite_path) as connection:
        table_names = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert "infos" in table_names
        assert "blocks_0_0_0" in table_names
        info_row = connection.execute(
            "SELECT minlevel, maxlevel, type, tiletrans, contenttype, proj, tilesize FROM infos"
        ).fetchone()
        assert info_row == (0, 1, "image", "xyz", "image/png", 3857, 256)


def test_raster_merge_endpoint_returns_merged_image(tmp_path: Path) -> None:
    temp_client = _build_client(tmp_path)
    first = io.BytesIO()
    second = io.BytesIO()
    Image.new("RGB", (16, 8), (255, 0, 0)).save(first, format="PNG")
    Image.new("RGB", (8, 8), (0, 255, 0)).save(second, format="PNG")

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("first.png", first.getvalue())
        archive.writestr("second.png", second.getvalue())
    archive_buffer.seek(0)

    response = temp_client.post(
        "/api/v1/raster/merge",
        data={"mode": "horizontal", "output_format": "png", "quality": "90"},
        files={"archive": ("rasters.zip", archive_buffer.getvalue(), "application/zip")},
    )

    assert response.status_code == 200
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.size == (24, 8)


def test_tile_merge_publish_and_serve_endpoints(tmp_path: Path) -> None:
    temp_client = _build_client(tmp_path)
    first_tile = io.BytesIO()
    second_tile = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(first_tile, format="PNG")
    Image.new("RGB", (8, 8), (0, 0, 255)).save(second_tile, format="PNG")

    first_archive = io.BytesIO()
    with zipfile.ZipFile(first_archive, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("0/0/0.png", first_tile.getvalue())
    first_archive.seek(0)

    second_archive = io.BytesIO()
    with zipfile.ZipFile(second_archive, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("1/0/0.png", second_tile.getvalue())
    second_archive.seek(0)

    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("first.zip", first_archive.getvalue())
        archive.writestr("second.zip", second_archive.getvalue())
    bundle.seek(0)

    merge_response = temp_client.post(
        "/api/v1/tiles/merge",
        files={"archive": ("bundle.zip", bundle.getvalue(), "application/zip")},
    )

    assert merge_response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(merge_response.content)) as archive:
        assert "0/0/0.png" in archive.namelist()
        assert "1/0/0.png" in archive.namelist()

    publish_response = temp_client.post(
        "/api/v1/services/publish",
        data={"service_name": "demo-service"},
        files={"archive": ("tiles.zip", merge_response.content, "application/zip")},
    )
    assert publish_response.status_code == 200
    service = publish_response.json()
    service_id = service["service_id"]
    assert service["tile_count"] == 2

    list_response = temp_client.get("/api/v1/services")
    assert list_response.status_code == 200
    assert list_response.json()["total"] == 1

    detail_response = temp_client.get(f"/api/v1/services/{service_id}")
    assert detail_response.status_code == 200
    assert detail_response.json()["name"] == "demo-service"

    tile_response = temp_client.get(f"/services/xyz/{service_id}/0/0/0")
    assert tile_response.status_code == 200
    assert tile_response.headers["content-type"].startswith("image/")

    delete_response = temp_client.delete(f"/api/v1/services/{service_id}")
    assert delete_response.status_code == 200
    assert delete_response.json()["deleted"] is True


def test_log_endpoints_list_read_and_delete(tmp_path: Path) -> None:
    temp_client = _build_client(tmp_path)
    log_root = tmp_path / "logs"
    api_log = log_root / "api" / "server.log"
    api_log.parent.mkdir(parents=True, exist_ok=True)
    api_log.write_text("line-1\nline-2\nline-3\n", encoding="utf-8")

    list_response = temp_client.get("/api/v1/logs")
    assert list_response.status_code == 200
    assert list_response.json()["total"] >= 1

    content_response = temp_client.get("/api/v1/logs/content", params={"path": "api/server.log", "lines": "2"})
    assert content_response.status_code == 200
    assert content_response.json()["content"] == "line-2\nline-3"

    download_response = temp_client.get("/api/v1/logs/download", params={"path": "api/server.log"})
    assert download_response.status_code == 200
    assert download_response.text == "line-1\nline-2\nline-3\n"

    delete_response = temp_client.delete("/api/v1/logs", params={"path": "api/server.log"})
    assert delete_response.status_code == 200
    assert delete_response.json()["deleted"] is True
