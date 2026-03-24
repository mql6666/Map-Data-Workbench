import json
import zipfile
from pathlib import Path

from PIL import Image
import shapefile

from map_data_converter.data_store import LocalDataStore


def test_import_vector_dataset_and_query_metadata(tmp_path: Path) -> None:
    store = LocalDataStore(tmp_path / "store")
    source_file = tmp_path / "sample.geojson"
    source_file.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
                        "properties": {"name": "hangzhou"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    record = store.import_dataset(source_file)

    assert record["asset_type"] == "vector"
    assert record["format"] == "geojson"

    items = store.list_assets(query="sample")
    assert len(items) == 1
    assert items[0]["asset_id"] == record["asset_id"]

    metadata = store.get_asset_metadata(record["asset_id"])
    assert metadata["metadata"]["feature_count"] == 1
    assert metadata["metadata"]["geometry_types"] == ["Point"]

    preview = store.get_asset_preview(record["asset_id"])
    assert preview["kind"] == "vector"
    assert preview["sample_feature_collection"]["features"][0]["properties"]["name"] == "hangzhou"

    export_path, filename, media_type = store.get_export_file(record["asset_id"])
    assert export_path.exists()
    assert filename == "sample.geojson"
    assert media_type.startswith("application/")


def test_import_raster_dataset_and_get_preview(tmp_path: Path) -> None:
    store = LocalDataStore(tmp_path / "store")
    source_file = tmp_path / "sample.tif"
    Image.new("RGB", (16, 12), (0, 128, 255)).save(source_file)

    record = store.import_dataset(source_file)

    assert record["asset_type"] == "raster"
    assert record["format"] == "tif"

    preview = store.get_asset_preview(record["asset_id"])
    assert preview["kind"] == "raster"
    assert preview["summary"]["width"] == 16
    assert preview["summary"]["height"] == 12

    deleted = store.delete_asset(record["asset_id"])
    assert deleted["deleted"] is True
    assert store.list_assets() == []


def test_import_zipped_shapefile_bundle(tmp_path: Path) -> None:
    store = LocalDataStore(tmp_path / "store")
    dataset_root = tmp_path / "roads"
    dataset_root.mkdir()
    shapefile_path = dataset_root / "roads.shp"
    with shapefile.Writer(str(shapefile_path)) as writer:
        writer.field("name", "C")
        writer.point(120.0, 30.0)
        writer.record("sample")
    shapefile_path.with_suffix(".prj").write_text(
        'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
        'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]',
        encoding="utf-8",
    )

    archive_path = tmp_path / "roads.zip"
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in dataset_root.iterdir():
            archive.write(path, arcname=path.name)

    record = store.import_dataset(archive_path)

    assert record["format"] == "shp"
    assert record["asset_type"] == "vector"

    export_entries = store.get_export_entries([record["asset_id"]])
    assert len(export_entries) == 1
    assert export_entries[0]["filename"] == "roads.zip"
