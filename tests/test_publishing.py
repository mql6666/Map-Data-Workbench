import io
import sqlite3
import zipfile
from pathlib import Path

from PIL import Image

from map_data_converter.publishing import TileServiceRegistry


def test_tile_service_registry_publish_list_and_resolve(tmp_path: Path) -> None:
    archive_path = tmp_path / "tiles.zip"
    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(image_buffer, format="PNG")
    image_buffer.seek(0)
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("0/0/0.png", image_buffer.getvalue())

    registry = TileServiceRegistry(tmp_path / "data-store")
    record = registry.publish_archive(archive_path, service_name="demo", base_url="http://127.0.0.1:8088")

    assert record["name"] == "demo"
    assert record["tile_count"] == 1
    assert "url_template" in record

    listed = registry.list_services(base_url="http://127.0.0.1:8088")
    assert len(listed) == 1
    resolved = registry.resolve_tile_path(str(record["service_id"]), z=0, x=0, y=0)
    assert resolved.exists()

    deleted = registry.delete_service(str(record["service_id"]))
    assert deleted["deleted"] is True


def test_tile_service_registry_publish_sqlite_source(tmp_path: Path) -> None:
    sqlite_path = tmp_path / "tiles.sqlite"
    image_buffer = io.BytesIO()
    Image.new("RGBA", (8, 8), (0, 128, 255, 255)).save(image_buffer, format="PNG")
    tile_blob = image_buffer.getvalue()

    with sqlite3.connect(sqlite_path) as connection:
        connection.execute(
            "CREATE TABLE infos ("
            "minx REAL, miny REAL, maxx REAL, maxy REAL, minlevel INTEGER, maxlevel INTEGER, "
            "source VARCHAR(255), type VARCHAR(20), tiletrans VARCHAR(20), zip INTEGER, "
            "cur_level INTEGER, cur_x INTEGER, cur_y INTEGER, layerjson BLOB, "
            "contenttype VARCHAR(20), proj INTEGER, tmsxml BLOB, tilesize INTEGER)"
        )
        connection.execute(
            "INSERT INTO infos VALUES (0, 0, 1, 1, 0, 0, 'demo', 'image', 'xyz', 0, 0, 0, 0, NULL, 'image/png', 3857, NULL, 256)"
        )
        connection.execute("CREATE TABLE blocks (z INTEGER, x INTEGER, y INTEGER, tile BLOB, PRIMARY KEY (z, x, y))")
        connection.execute("INSERT INTO blocks (z, x, y, tile) VALUES (1, 0, 0, ?)", (tile_blob,))
        connection.commit()

    registry = TileServiceRegistry(tmp_path / "data-store")
    record = registry.publish_source(sqlite_path, service_name="sqlite-demo", base_url="http://127.0.0.1:8088")

    assert record["name"] == "sqlite-demo"
    assert record["source_type"] == "sqlite"
    assert record["tile_count"] == 1
    assert "preview_url" in record
    resolved = registry.resolve_tile_path(str(record["service_id"]), z=1, x=0, y=0)
    assert resolved.exists()
