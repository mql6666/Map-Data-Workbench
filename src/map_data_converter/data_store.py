from __future__ import annotations

import json
import mimetypes
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image
from shapely.geometry.geo import mapping

from .vector import SUPPORTED_VECTOR_FORMATS, load_vector_dataset

SUPPORTED_RASTER_FORMATS = {"tif", "tiff", "img"}
SUPPORTED_MANAGED_FILE_FORMATS = SUPPORTED_VECTOR_FORMATS | SUPPORTED_RASTER_FORMATS | {"zip"}
SHAPEFILE_PART_SUFFIXES = (".shp", ".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx", ".qix")


class LocalDataStore:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else Path.cwd() / ".data-store"
        self.assets_root = self.root / "assets"

    def import_dataset(self, input_path: str | Path, original_filename: str | None = None) -> dict[str, Any]:
        source_path = Path(input_path)
        if not source_path.exists():
            raise FileNotFoundError(f"文件不存在：{source_path}")

        asset_id = uuid4().hex
        asset_dir = self.assets_root / asset_id
        source_dir = asset_dir / "source"
        source_dir.mkdir(parents=True, exist_ok=False)

        stored_source = self._copy_import_source(source_path, source_dir, original_filename)
        asset_type, data_format, dataset_path, export_path, name = self._resolve_stored_dataset(stored_source, asset_dir)
        metadata = self._build_metadata(asset_type, dataset_path)

        record = {
            "asset_id": asset_id,
            "name": name,
            "asset_type": asset_type,
            "format": data_format,
            "original_filename": stored_source.name,
            "export_filename": export_path.name,
            "imported_at": datetime.now(timezone.utc).isoformat(),
            "size_bytes": int(export_path.stat().st_size),
            "storage_path": str(asset_dir.resolve()),
            "metadata": metadata,
            "dataset_relpath": dataset_path.relative_to(asset_dir).as_posix(),
            "export_relpath": export_path.relative_to(asset_dir).as_posix(),
        }
        self._write_record(asset_dir, record)
        return record

    def list_assets(
        self,
        *,
        query: str | None = None,
        asset_type: str | None = None,
        data_format: str | None = None,
    ) -> list[dict[str, Any]]:
        records = [self._public_record(record) for record in self._load_all_records()]
        filtered = [
            record
            for record in records
            if self._matches_filters(record, query=query, asset_type=asset_type, data_format=data_format)
        ]
        return sorted(filtered, key=lambda item: item["imported_at"], reverse=True)

    def get_asset(self, asset_id: str) -> dict[str, Any]:
        return self._public_record(self._load_record(asset_id))

    def get_asset_metadata(self, asset_id: str) -> dict[str, Any]:
        record = self._load_record(asset_id)
        return {
            "asset_id": asset_id,
            "name": record["name"],
            "asset_type": record["asset_type"],
            "format": record["format"],
            "metadata": record["metadata"],
        }

    def get_asset_preview(self, asset_id: str, sample_size: int = 10) -> dict[str, Any]:
        record = self._load_record(asset_id)
        dataset_path = self._asset_dir(asset_id) / record["dataset_relpath"]

        if record["asset_type"] == "vector":
            dataset = load_vector_dataset(dataset_path)
            sample_features = []
            for feature in dataset.features[:sample_size]:
                sample_features.append(
                    {
                        "type": "Feature",
                        "geometry": mapping(feature.geometry) if feature.geometry else None,
                        "properties": feature.properties,
                    }
                )
            return {
                "asset_id": asset_id,
                "kind": "vector",
                "name": record["name"],
                "feature_count": len(dataset.features),
                "truncated": len(dataset.features) > sample_size,
                "sample_feature_collection": {
                    "type": "FeatureCollection",
                    "features": sample_features,
                },
            }

        preview: dict[str, Any] = {
            "asset_id": asset_id,
            "kind": "raster",
            "name": record["name"],
            "metadata": record["metadata"],
        }
        try:
            with Image.open(dataset_path) as image:
                preview["summary"] = {
                    "width": int(image.width),
                    "height": int(image.height),
                    "mode": str(image.mode),
                    "bands": list(image.getbands()),
                    "frames": int(getattr(image, "n_frames", 1)),
                }
        except Exception as exc:  # noqa: BLE001
            preview["summary"] = {"read_error": str(exc)}
        return preview

    def get_export_file(self, asset_id: str) -> tuple[Path, str, str]:
        record = self._load_record(asset_id)
        export_path = self._asset_dir(asset_id) / record["export_relpath"]
        if not export_path.exists():
            raise FileNotFoundError(f"导出文件不存在：{export_path}")
        media_type = mimetypes.guess_type(export_path.name)[0] or "application/octet-stream"
        return export_path, record["export_filename"], media_type

    def get_export_entries(self, asset_ids: list[str]) -> list[dict[str, Any]]:
        if not asset_ids:
            raise ValueError("至少需要选择一个数据资产。")

        entries: list[dict[str, Any]] = []
        for asset_id in asset_ids:
            record = self._load_record(asset_id)
            export_path = self._asset_dir(asset_id) / record["export_relpath"]
            if not export_path.exists():
                raise FileNotFoundError(f"导出文件不存在：{export_path}")
            entries.append(
                {
                    "asset_id": asset_id,
                    "name": record["name"],
                    "filename": record["export_filename"],
                    "path": export_path,
                    "asset_type": record["asset_type"],
                    "format": record["format"],
                }
            )
        return entries

    def delete_asset(self, asset_id: str) -> dict[str, Any]:
        record = self._load_record(asset_id)
        asset_dir = self._asset_dir(asset_id)
        shutil.rmtree(asset_dir, ignore_errors=True)
        return {
            "asset_id": asset_id,
            "name": record["name"],
            "asset_type": record["asset_type"],
            "format": record["format"],
            "deleted": True,
        }

    def _copy_import_source(self, source_path: Path, source_dir: Path, original_filename: str | None) -> Path:
        normalized_name = Path(original_filename).name if original_filename else source_path.name
        stored_source = source_dir / normalized_name
        if source_path.suffix.lower() == ".shp":
            for suffix in SHAPEFILE_PART_SUFFIXES:
                part_path = source_path.with_suffix(suffix)
                if part_path.exists():
                    shutil.copy2(part_path, source_dir / part_path.name)
            return source_dir / source_path.name

        shutil.copy2(source_path, stored_source)
        return stored_source

    def _resolve_stored_dataset(
        self,
        stored_source: Path,
        asset_dir: Path,
    ) -> tuple[str, str, Path, Path, str]:
        suffix = stored_source.suffix.lower().lstrip(".")
        if suffix not in SUPPORTED_MANAGED_FILE_FORMATS:
            raise ValueError(f"不支持的数据格式：{stored_source.suffix}")

        if suffix == "zip":
            extract_root = asset_dir / "dataset"
            extract_root.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(stored_source) as archive:
                archive.extractall(extract_root)
            candidates = [
                path
                for path in extract_root.rglob("*")
                if path.is_file() and path.suffix.lower().lstrip(".") in SUPPORTED_VECTOR_FORMATS
            ]
            if not candidates:
                raise ValueError("上传的压缩包中没有找到可管理的矢量数据。")
            if len(candidates) > 1:
                shp_candidates = [candidate for candidate in candidates if candidate.suffix.lower() == ".shp"]
                if len(shp_candidates) == 1:
                    dataset_path = shp_candidates[0]
                else:
                    raise ValueError("压缩包中必须只包含一个可识别的数据集。")
            else:
                dataset_path = candidates[0]
            data_format = dataset_path.suffix.lower().lstrip(".")
            return "vector", data_format, dataset_path, stored_source, dataset_path.stem

        if suffix in SUPPORTED_VECTOR_FORMATS:
            export_path = stored_source
            if suffix == "shp":
                export_dir = asset_dir / "export"
                export_dir.mkdir(parents=True, exist_ok=True)
                export_path = export_dir / f"{stored_source.stem}-shapefile.zip"
                self._archive_shapefile_bundle(stored_source, export_path)
            return "vector", suffix, stored_source, export_path, stored_source.stem

        return "raster", suffix, stored_source, stored_source, stored_source.stem

    def _build_metadata(self, asset_type: str, dataset_path: Path) -> dict[str, Any]:
        if asset_type == "vector":
            return self._build_vector_metadata(dataset_path)
        return self._build_raster_metadata(dataset_path)

    def _build_vector_metadata(self, dataset_path: Path) -> dict[str, Any]:
        dataset = load_vector_dataset(dataset_path)
        geometry_types = sorted({feature.geometry.geom_type for feature in dataset.features if feature.geometry is not None})
        property_fields = sorted({str(key) for feature in dataset.features for key in feature.properties})
        bounds = self._calculate_bounds(dataset.features)
        return {
            "crs": dataset.crs,
            "feature_count": len(dataset.features),
            "geometry_types": geometry_types,
            "property_fields": property_fields,
            "bounds": bounds,
        }

    def _build_raster_metadata(self, dataset_path: Path) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "driver": "Pillow",
            "preview_available": False,
        }
        try:
            with Image.open(dataset_path) as image:
                metadata.update(
                    {
                        "format": image.format or dataset_path.suffix.lstrip(".").upper(),
                        "width": int(image.width),
                        "height": int(image.height),
                        "mode": str(image.mode),
                        "bands": list(image.getbands()),
                        "frames": int(getattr(image, "n_frames", 1)),
                        "preview_available": True,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            metadata["read_error"] = str(exc)
        return metadata

    def _write_record(self, asset_dir: Path, record: dict[str, Any]) -> None:
        asset_dir.mkdir(parents=True, exist_ok=True)
        (asset_dir / "record.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _load_all_records(self) -> list[dict[str, Any]]:
        if not self.assets_root.exists():
            return []
        records = []
        for record_path in self.assets_root.glob("*/record.json"):
            records.append(json.loads(record_path.read_text(encoding="utf-8")))
        return records

    def _load_record(self, asset_id: str) -> dict[str, Any]:
        record_path = self._asset_dir(asset_id) / "record.json"
        if not record_path.exists():
            raise FileNotFoundError(f"未找到数据资产：{asset_id}")
        return json.loads(record_path.read_text(encoding="utf-8"))

    def _asset_dir(self, asset_id: str) -> Path:
        return self.assets_root / asset_id

    def _public_record(self, record: dict[str, Any]) -> dict[str, Any]:
        result = dict(record)
        result.pop("dataset_relpath", None)
        result.pop("export_relpath", None)
        return result

    def _matches_filters(
        self,
        record: dict[str, Any],
        *,
        query: str | None,
        asset_type: str | None,
        data_format: str | None,
    ) -> bool:
        if asset_type and record["asset_type"] != asset_type:
            return False
        if data_format and record["format"] != data_format:
            return False
        if not query:
            return True
        normalized_query = query.casefold()
        haystacks = (
            str(record.get("name", "")),
            str(record.get("format", "")),
            str(record.get("original_filename", "")),
        )
        return any(normalized_query in haystack.casefold() for haystack in haystacks)

    def _calculate_bounds(self, features: list[Any]) -> list[float] | None:
        bounds = [float("inf"), float("inf"), float("-inf"), float("-inf")]
        has_geometry = False
        for feature in features:
            geometry = feature.geometry
            if geometry is None:
                continue
            min_x, min_y, max_x, max_y = geometry.bounds
            bounds[0] = min(bounds[0], float(min_x))
            bounds[1] = min(bounds[1], float(min_y))
            bounds[2] = max(bounds[2], float(max_x))
            bounds[3] = max(bounds[3], float(max_y))
            has_geometry = True
        return bounds if has_geometry else None

    def _archive_shapefile_bundle(self, shapefile_path: Path, archive_path: Path) -> None:
        with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            for suffix in SHAPEFILE_PART_SUFFIXES:
                part_path = shapefile_path.with_suffix(suffix)
                if part_path.exists():
                    archive.write(part_path, arcname=part_path.name)
