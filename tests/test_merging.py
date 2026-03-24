import io
import json
import zipfile
from pathlib import Path

from PIL import Image

from map_data_converter.merging import merge_raster_images, merge_tile_sources


def test_merge_raster_images_outputs_expected_canvas(tmp_path: Path) -> None:
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    Image.new("RGB", (16, 8), (255, 0, 0)).save(first)
    Image.new("RGB", (8, 8), (0, 255, 0)).save(second)

    output_path = tmp_path / "merged.png"
    summary = merge_raster_images([first, second], output_path, mode="horizontal", output_format="png")

    assert summary["width"] == 24
    assert summary["height"] == 8
    with Image.open(output_path) as image:
        assert image.size == (24, 8)


def test_merge_tile_sources_keeps_latest_tile_and_manifest(tmp_path: Path) -> None:
    first_root = tmp_path / "first" / "1" / "2"
    second_root = tmp_path / "second" / "1" / "2"
    first_root.mkdir(parents=True)
    second_root.mkdir(parents=True)

    Image.new("RGB", (8, 8), (255, 0, 0)).save(first_root / "3.png")
    Image.new("RGB", (8, 8), (0, 0, 255)).save(second_root / "3.png")
    Image.new("RGB", (8, 8), (0, 255, 0)).save(second_root / "4.png")

    archive_path = tmp_path / "tiles-merged.zip"
    summary = merge_tile_sources([tmp_path / "first", tmp_path / "second"], archive_path)

    assert summary["tile_count"] == 2
    assert summary["overridden_count"] == 1

    with zipfile.ZipFile(archive_path) as archive:
        assert "1/2/3.png" in archive.namelist()
        assert "1/2/4.png" in archive.namelist()
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        assert manifest["overridden_count"] == 1
        with Image.open(io.BytesIO(archive.read("1/2/3.png"))) as image:
            assert image.getpixel((0, 0)) == (0, 0, 255)
