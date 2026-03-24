import json
from pathlib import Path

from map_data_converter.vector import convert_vector_dataset, load_vector_dataset


def test_crs_transform_geojson_to_geojson(tmp_path: Path) -> None:
    source = tmp_path / "source.geojson"
    target = tmp_path / "target.geojson"
    source.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [1.0, 1.0]},
                        "properties": {"name": "sample"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = convert_vector_dataset(
        input_path=source,
        output_path=target,
        source_crs="EPSG:4326",
        target_crs="EPSG:3857",
    )

    assert result.crs == "EPSG:3857"
    reloaded = load_vector_dataset(target)
    x, y = reloaded.features[0].geometry.coords[0]
    assert round(x, 2) == 111319.49
    assert round(y, 2) == 111325.14


def test_geojson_to_kml_defaults_to_wgs84(tmp_path: Path) -> None:
    source = tmp_path / "source.geojson"
    target = tmp_path / "target.kml"
    source.write_text(
        json.dumps(
            {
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
        ),
        encoding="utf-8",
    )

    result = convert_vector_dataset(input_path=source, output_path=target)

    assert result.crs == "EPSG:4326"
    text = target.read_text(encoding="utf-8")
    assert "<name>beijing</name>" in text
    assert "116.391,39.907" in text


def test_geojson_to_shapefile_roundtrip(tmp_path: Path) -> None:
    source = tmp_path / "points.geojson"
    target = tmp_path / "points.shp"
    source.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
                        "properties": {"name": "hangzhou", "level": 3},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    convert_vector_dataset(input_path=source, output_path=target)

    dataset = load_vector_dataset(target)
    assert dataset.crs == "EPSG:4326"
    assert dataset.features[0].properties["name"] == "hangzhou"
    assert dataset.features[0].properties["level"] == 3
