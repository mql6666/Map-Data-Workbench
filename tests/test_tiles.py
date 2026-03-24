import json
import zipfile
from pathlib import Path

from PIL import Image

from map_data_converter.tiles import compress_tile_directory, convert_tile_directory


def test_convert_tiles_preserves_xyz_structure(tmp_path: Path) -> None:
    input_tile = tmp_path / "input" / "1" / "2"
    input_tile.mkdir(parents=True)
    source_file = input_tile / "3.png"

    image = Image.new("RGBA", (8, 8), (255, 0, 0, 128))
    image.save(source_file)

    converted = convert_tile_directory(
        input_dir=tmp_path / "input",
        output_dir=tmp_path / "output",
        target_format="jpg",
        source_format="png",
    )

    assert converted == [tmp_path / "output" / "1" / "2" / "3.jpg"]
    assert converted[0].exists()
    with Image.open(converted[0]) as result:
        assert result.format == "JPEG"
        assert result.size == (8, 8)


def test_compress_tiles_lossy_outputs_single_archive(tmp_path: Path) -> None:
    input_tile = tmp_path / "input" / "1" / "2"
    input_tile.mkdir(parents=True)
    source_file = input_tile / "3.png"
    Image.new("RGBA", (8, 8), (255, 0, 0, 128)).save(source_file)

    archive_path = tmp_path / "tiles-lossy-webp.zip"
    summary = compress_tile_directory(
        input_dir=tmp_path / "input",
        output_archive=archive_path,
        mode="lossy",
        source_format="png",
        target_format="webp",
        quality=75,
    )

    assert summary["mode"] == "lossy"
    assert summary["tile_count"] == 1
    assert archive_path.exists()

    with zipfile.ZipFile(archive_path) as archive:
        assert "1/2/3.webp" in archive.namelist()
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        assert manifest["target_format"] == "webp"
