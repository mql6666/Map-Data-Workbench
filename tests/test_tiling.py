import sqlite3
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_bounds

from map_data_converter.tiling import slice_raster_to_tiles


def _build_geotiff(path: Path) -> Path:
    width = 64
    height = 64
    transform = from_bounds(100.0, 20.0, 110.0, 30.0, width, height)
    red = np.full((height, width), 255, dtype=np.uint8)
    green = np.zeros((height, width), dtype=np.uint8)
    blue = np.full((height, width), 64, dtype=np.uint8)

    with rasterio.open(
        path,
        "w",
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

    return path


def test_slice_raster_to_tiles_outputs_sqlite_database(tmp_path: Path) -> None:
    source_path = _build_geotiff(tmp_path / "source.tif")
    sqlite_path = tmp_path / "tiles.sqlite"

    summary = slice_raster_to_tiles(
        source_path,
        sqlite_path,
        min_zoom=0,
        max_zoom=1,
        tile_format="png",
        tile_scheme="xyz",
        tile_size=256,
        threads=2,
    )

    assert summary["db_type"] == "sqlite"
    assert summary["tile_count"] >= 2
    assert sqlite_path.exists()
    assert not sqlite_path.with_suffix(".sqlite-wal").exists()
    assert not sqlite_path.with_suffix(".sqlite-shm").exists()

    with sqlite3.connect(sqlite_path) as connection:
        table_names = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert "infos" in table_names
        assert "blocks_0_0_0" in table_names
        assert "blocks" in table_names

        info_row = connection.execute(
            "SELECT minlevel, maxlevel, type, tiletrans, contenttype, proj, tilesize FROM infos"
        ).fetchone()
        assert info_row == (0, 1, "image", "xyz", "image/png", 3857, 256)

        block_rows = connection.execute("SELECT COUNT(*) FROM blocks").fetchone()
        assert block_rows is not None
        assert block_rows[0] >= 1
