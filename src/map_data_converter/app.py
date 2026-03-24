from __future__ import annotations

import json
import logging
import shutil
import zipfile
from mimetypes import guess_type
from pathlib import Path
from typing import Any
from uuid import uuid4

import shapefile
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .data_store import LocalDataStore
from .logging_utils import (
    configure_backend_logging,
    delete_log_file,
    list_log_files,
    read_log_file,
    resolve_log_file_path,
)
from .merging import (
    SUPPORTED_RASTER_INPUT_SUFFIXES,
    SUPPORTED_RASTER_MERGE_MODES,
    SUPPORTED_RASTER_OUTPUT_FORMATS,
    find_raster_inputs,
    merge_raster_images,
    merge_tile_sources,
)
from .publishing import TileServiceRegistry
from .settings import resolve_data_store_root, resolve_log_root
from .tiles import (
    SUPPORTED_TILE_COMPRESSION_MODES,
    SUPPORTED_TILE_FORMATS,
    compress_tile_directory,
    convert_tile_directory,
)
from .tiling import SUPPORTED_TILE_OUTPUT_MODES, SUPPORTED_TILE_SCHEMES, slice_raster_to_tile_directory, slice_raster_to_tiles
from .vector import SUPPORTED_VECTOR_FORMATS, convert_vector_dataset

SHAPEFILE_PART_SUFFIXES = (".shp", ".shx", ".dbf", ".prj", ".cpg")
logger = logging.getLogger(__name__)


class AssetBatchRequest(BaseModel):
    asset_ids: list[str] = Field(min_length=1)


def create_app(
    data_store: LocalDataStore | None = None,
    data_root: str | Path | None = None,
    log_root: str | Path | None = None,
) -> FastAPI:
    resolved_log_root = resolve_log_root(log_root)
    configure_backend_logging(resolved_log_root)
    store = data_store or LocalDataStore(resolve_data_store_root(data_root))
    service_registry = TileServiceRegistry(store.root)
    app = FastAPI(
        title="Map Data Converter API",
        version="0.1.0",
        description=(
            "FastAPI service for geospatial data management, map tiling, map merging, "
            "tile publishing, tile compression, vector conversion, and CRS transformation."
        ),
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "data_store_root": str(store.root),
            "published_services_root": str(service_registry.root),
            "log_root": str(resolved_log_root),
        }

    @app.get("/api/v1/logs")
    async def logs_list() -> dict[str, Any]:
        items = list_log_files(resolved_log_root)
        return {
            "items": items,
            "total": len(items),
            "log_root": str(resolved_log_root),
        }

    @app.get("/api/v1/logs/content")
    async def logs_content(path: str, lines: int = 300) -> dict[str, Any]:
        try:
            return read_log_file(resolved_log_root, path, lines=lines)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/logs/download")
    async def logs_download(path: str) -> FileResponse:
        try:
            log_path = resolve_log_file_path(resolved_log_root, path)
            if not log_path.exists():
                raise FileNotFoundError(f"Log file not found: {path}")
            return FileResponse(log_path, filename=log_path.name, media_type="text/plain; charset=utf-8")
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/logs")
    async def logs_delete(path: str) -> dict[str, Any]:
        try:
            return delete_log_file(resolved_log_root, path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/data/import")
    async def data_import(input_file: UploadFile = File(...)) -> dict[str, Any]:
        temp_root = _runtime_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        workspace = _create_workspace("map-data-converter-data")
        try:
            upload_name = Path(input_file.filename or "dataset.bin").name
            upload_path = workspace / upload_name
            _save_upload_file(input_file, upload_path)
            return store.import_dataset(upload_path, original_filename=upload_name)
        except (ValueError, zipfile.BadZipFile, shapefile.ShapefileException) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover
            logger.exception("Data import failed.")
            raise HTTPException(status_code=500, detail=f"Data import failed: {exc}") from exc
        finally:
            _cleanup_workspace(workspace)

    @app.get("/api/v1/data/assets")
    async def data_assets(
        q: str | None = None,
        asset_type: str | None = None,
        data_format: str | None = None,
    ) -> dict[str, Any]:
        try:
            normalized_asset_type = _normalize_asset_type(asset_type)
            normalized_format = data_format.lower().lstrip(".") if data_format else None
            items = store.list_assets(query=q, asset_type=normalized_asset_type, data_format=normalized_format)
            return {"items": items, "total": len(items)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/data/assets/{asset_id}")
    async def data_asset_detail(asset_id: str) -> dict[str, Any]:
        try:
            return store.get_asset(asset_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/data/assets/{asset_id}/metadata")
    async def data_asset_metadata(asset_id: str) -> dict[str, Any]:
        try:
            return store.get_asset_metadata(asset_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/data/assets/{asset_id}/preview")
    async def data_asset_preview(asset_id: str) -> dict[str, Any]:
        try:
            return store.get_asset_preview(asset_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/data/assets/{asset_id}/download")
    async def data_asset_download(asset_id: str) -> FileResponse:
        try:
            export_path, filename, media_type = store.get_export_file(asset_id)
            return FileResponse(export_path, filename=filename, media_type=media_type)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/data/assets/export-batch")
    async def data_asset_batch_export(payload: AssetBatchRequest) -> FileResponse:
        temp_root = _runtime_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        workspace = _create_workspace("map-data-converter-batch-export")
        try:
            entries = store.get_export_entries(payload.asset_ids)
            archive_path = workspace / "managed-assets-export.zip"
            _archive_batch_exports(entries, archive_path)
            return FileResponse(
                archive_path,
                filename=archive_path.name,
                media_type="application/zip",
                background=BackgroundTask(_cleanup_workspace, workspace),
            )
        except ValueError as exc:
            _cleanup_workspace(workspace)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            _cleanup_workspace(workspace)
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover
            _cleanup_workspace(workspace)
            logger.exception("Batch asset export failed.")
            raise HTTPException(status_code=500, detail=f"Batch asset export failed: {exc}") from exc

    @app.delete("/api/v1/data/assets/{asset_id}")
    async def data_asset_delete(asset_id: str) -> dict[str, Any]:
        try:
            return store.delete_asset(asset_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/vector/convert")
    async def vector_convert(
        input_file: UploadFile = File(...),
        output_format: str = Form(...),
        source_crs: str | None = Form(default=None),
        target_crs: str | None = Form(default=None),
    ) -> FileResponse:
        return _handle_vector_request(
            input_file=input_file,
            output_format=output_format,
            source_crs=source_crs,
            target_crs=target_crs,
        )

    @app.post("/api/v1/vector/transform")
    async def vector_transform(
        input_file: UploadFile = File(...),
        output_format: str = Form(...),
        source_crs: str = Form(...),
        target_crs: str = Form(...),
    ) -> FileResponse:
        return _handle_vector_request(
            input_file=input_file,
            output_format=output_format,
            source_crs=source_crs,
            target_crs=target_crs,
        )

    @app.post("/api/v1/tiles/convert")
    async def tile_convert(
        archive: UploadFile = File(...),
        target_format: str = Form(...),
        source_format: str | None = Form(default=None),
        quality: int = Form(default=90),
    ) -> FileResponse:
        temp_root = _runtime_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        workspace = _create_workspace("map-data-converter-tiles")
        try:
            normalized_target = _normalize_tile_format(target_format)
            normalized_source = _normalize_tile_format(source_format) if source_format else None
            if archive.filename is None or Path(archive.filename).suffix.lower() != ".zip":
                raise HTTPException(status_code=400, detail="Tile input must be a .zip archive.")

            archive_path = workspace / "tiles.zip"
            _save_upload_file(archive, archive_path)

            input_root = workspace / "input"
            output_root = workspace / "output"
            _extract_archive(archive_path, input_root)

            converted_files = convert_tile_directory(
                input_dir=input_root,
                output_dir=output_root,
                target_format=normalized_target,
                source_format=normalized_source,
                quality=quality,
            )
            if not converted_files:
                raise HTTPException(status_code=400, detail="No matching tile files were found in the uploaded archive.")

            result_archive = workspace / f"tiles-{normalized_target}.zip"
            _archive_directory(output_root, result_archive)
            return FileResponse(
                result_archive,
                filename=result_archive.name,
                media_type="application/zip",
                background=BackgroundTask(_cleanup_workspace, workspace),
            )
        except HTTPException:
            _cleanup_workspace(workspace)
            raise
        except (ValueError, zipfile.BadZipFile) as exc:
            _cleanup_workspace(workspace)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover
            _cleanup_workspace(workspace)
            logger.exception("Tile conversion failed.")
            raise HTTPException(status_code=500, detail=f"Tile conversion failed: {exc}") from exc

    @app.post("/api/v1/tiles/compress")
    async def tile_compress(
        archive: UploadFile = File(...),
        mode: str = Form(...),
        source_format: str | None = Form(default=None),
        target_format: str | None = Form(default=None),
        quality: int = Form(default=80),
    ) -> FileResponse:
        temp_root = _runtime_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        workspace = _create_workspace("map-data-converter-tile-compress")
        try:
            normalized_mode = _normalize_tile_compression_mode(mode)
            normalized_source = _normalize_tile_format(source_format) if source_format else None
            normalized_target = _normalize_tile_format(target_format) if target_format else None
            if normalized_mode == "lossy" and normalized_target is None:
                normalized_target = "webp"
            if archive.filename is None or Path(archive.filename).suffix.lower() != ".zip":
                raise HTTPException(status_code=400, detail="Tile input must be a .zip archive.")

            archive_path = workspace / "tiles.zip"
            _save_upload_file(archive, archive_path)

            input_root = workspace / "input"
            _extract_archive(archive_path, input_root)

            result_archive = workspace / _tile_compression_filename(normalized_mode, normalized_target)
            compress_tile_directory(
                input_dir=input_root,
                output_archive=result_archive,
                mode=normalized_mode,
                source_format=normalized_source,
                target_format=normalized_target,
                quality=quality,
            )
            return FileResponse(
                result_archive,
                filename=result_archive.name,
                media_type="application/zip",
                background=BackgroundTask(_cleanup_workspace, workspace),
            )
        except HTTPException:
            _cleanup_workspace(workspace)
            raise
        except (ValueError, zipfile.BadZipFile) as exc:
            _cleanup_workspace(workspace)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover
            _cleanup_workspace(workspace)
            logger.exception("Tile compression failed.")
            raise HTTPException(status_code=500, detail=f"Tile compression failed: {exc}") from exc

    @app.post("/api/v1/tiles/slice")
    async def tile_slice(
        input_file: UploadFile = File(...),
        min_zoom: int = Form(...),
        max_zoom: int = Form(...),
        tile_format: str = Form(default="png"),
        tile_scheme: str = Form(default="xyz"),
        output_mode: str = Form(default="sqlite"),
        tile_size: int = Form(default=256),
        quality: int = Form(default=90),
        threads: int = Form(default=4),
    ) -> FileResponse:
        temp_root = _runtime_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        workspace = _create_workspace("map-data-converter-tile-slice")
        try:
            normalized_format = _normalize_tile_format(tile_format)
            normalized_scheme = _normalize_tile_scheme(tile_scheme)
            normalized_output_mode = _normalize_tile_slice_output_mode(output_mode)
            upload_name = Path(input_file.filename or "source.tif").name
            upload_path = workspace / upload_name
            _save_upload_file(input_file, upload_path)

            if normalized_output_mode == "directory":
                result_root = workspace / "tiles-output"
                slice_raster_to_tile_directory(
                    input_path=upload_path,
                    output_dir=result_root,
                    min_zoom=min_zoom,
                    max_zoom=max_zoom,
                    tile_format=normalized_format,
                    tile_scheme=normalized_scheme,
                    tile_size=tile_size,
                    quality=quality,
                    threads=threads,
                )
                result_archive = workspace / f"{upload_path.stem}-tiles-{normalized_format}.zip"
                _archive_directory(result_root, result_archive)
                return FileResponse(
                    result_archive,
                    filename=result_archive.name,
                    media_type="application/zip",
                    background=BackgroundTask(_cleanup_workspace, workspace),
                )

            result_database = workspace / f"{upload_path.stem}-tiles-{normalized_format}.sqlite"
            slice_raster_to_tiles(
                input_path=upload_path,
                output_archive=result_database,
                min_zoom=min_zoom,
                max_zoom=max_zoom,
                tile_format=normalized_format,
                tile_scheme=normalized_scheme,
                tile_size=tile_size,
                quality=quality,
                threads=threads,
            )
            return FileResponse(
                result_database,
                filename=result_database.name,
                media_type="application/vnd.sqlite3",
                background=BackgroundTask(_cleanup_workspace, workspace),
            )
        except HTTPException:
            _cleanup_workspace(workspace)
            raise
        except ValueError as exc:
            _cleanup_workspace(workspace)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover
            _cleanup_workspace(workspace)
            logger.exception("Tile slicing failed.")
            raise HTTPException(status_code=500, detail=f"Tile slicing failed: {exc}") from exc

    @app.post("/api/v1/raster/merge")
    async def raster_merge(
        archive: UploadFile = File(...),
        mode: str = Form(default="horizontal"),
        output_format: str = Form(default="png"),
        columns: int | None = Form(default=None),
        quality: int = Form(default=90),
    ) -> FileResponse:
        temp_root = _runtime_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        workspace = _create_workspace("map-data-converter-raster-merge")
        try:
            normalized_mode = _normalize_raster_merge_mode(mode)
            normalized_output = _normalize_raster_output_format(output_format)
            upload_name = Path(archive.filename or "rasters.zip").name
            upload_path = workspace / upload_name
            _save_upload_file(archive, upload_path)

            raster_inputs = _resolve_raster_merge_inputs(upload_path)
            result_path = workspace / f"merged-raster.{normalized_output}"
            merge_raster_images(
                raster_inputs,
                result_path,
                mode=normalized_mode,
                output_format=normalized_output,
                columns=columns,
                quality=quality,
            )
            return FileResponse(
                result_path,
                filename=result_path.name,
                media_type=_media_type_for_path(result_path),
                background=BackgroundTask(_cleanup_workspace, workspace),
            )
        except HTTPException:
            _cleanup_workspace(workspace)
            raise
        except (ValueError, zipfile.BadZipFile) as exc:
            _cleanup_workspace(workspace)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover
            _cleanup_workspace(workspace)
            logger.exception("Raster merge failed.")
            raise HTTPException(status_code=500, detail=f"Raster merge failed: {exc}") from exc

    @app.post("/api/v1/tiles/merge")
    async def tile_merge(archive: UploadFile = File(...)) -> FileResponse:
        temp_root = _runtime_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        workspace = _create_workspace("map-data-converter-tile-merge")
        try:
            if archive.filename is None or Path(archive.filename).suffix.lower() != ".zip":
                raise HTTPException(status_code=400, detail="Tile merge input must be a .zip archive.")

            upload_path = workspace / "tile-merge.zip"
            _save_upload_file(archive, upload_path)
            source_roots = _resolve_tile_merge_sources(upload_path, workspace)

            result_archive = workspace / "tiles-merged.zip"
            merge_tile_sources(source_roots, result_archive)
            return FileResponse(
                result_archive,
                filename=result_archive.name,
                media_type="application/zip",
                background=BackgroundTask(_cleanup_workspace, workspace),
            )
        except HTTPException:
            _cleanup_workspace(workspace)
            raise
        except (ValueError, zipfile.BadZipFile) as exc:
            _cleanup_workspace(workspace)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover
            _cleanup_workspace(workspace)
            logger.exception("Tile merge failed.")
            raise HTTPException(status_code=500, detail=f"Tile merge failed: {exc}") from exc

    @app.post("/api/v1/services/publish")
    async def publish_tile_service(
        request: Request,
        archive: UploadFile = File(...),
        service_name: str | None = Form(default=None),
    ) -> dict[str, Any]:
        temp_root = _runtime_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        workspace = _create_workspace("map-data-converter-service-publish")
        try:
            if archive.filename is None:
                raise HTTPException(status_code=400, detail="Published tile service input is required.")
            source_suffix = Path(archive.filename).suffix.lower()
            if source_suffix not in {".zip", ".sqlite"}:
                raise HTTPException(status_code=400, detail="Published tile service input must be a .zip archive or a .sqlite database.")

            upload_path = workspace / Path(archive.filename).name
            _save_upload_file(archive, upload_path)
            return service_registry.publish_source(
                upload_path,
                service_name=service_name,
                base_url=_service_base_url(request),
            )
        except HTTPException:
            raise
        except (ValueError, zipfile.BadZipFile) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover
            logger.exception("Tile service publish failed.")
            raise HTTPException(status_code=500, detail=f"Tile service publish failed: {exc}") from exc
        finally:
            _cleanup_workspace(workspace)

    @app.get("/api/v1/services")
    async def list_tile_services(request: Request) -> dict[str, Any]:
        items = service_registry.list_services(base_url=_service_base_url(request))
        return {"items": items, "total": len(items)}

    @app.get("/api/v1/services/{service_id}")
    async def tile_service_detail(request: Request, service_id: str) -> dict[str, Any]:
        try:
            return service_registry.get_service(service_id, base_url=_service_base_url(request))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/v1/services/{service_id}")
    async def delete_tile_service(service_id: str) -> dict[str, Any]:
        try:
            return service_registry.delete_service(service_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/services/xyz/{service_id}/{z}/{x}/{y}")
    async def serve_xyz_tile(service_id: str, z: int, x: int, y: int) -> FileResponse:
        try:
            tile_path = service_registry.resolve_tile_path(service_id, z=z, x=x, y=y)
            return FileResponse(tile_path, media_type=_media_type_for_path(tile_path))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/services/xyz/{service_id}/{z}/{x}/{y}.{extension}")
    async def serve_xyz_tile_with_extension(
        service_id: str,
        z: int,
        x: int,
        y: int,
        extension: str,
    ) -> FileResponse:
        try:
            tile_path = service_registry.resolve_tile_path(service_id, z=z, x=x, y=y, extension=extension)
            return FileResponse(tile_path, media_type=_media_type_for_path(tile_path))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return app


app = create_app()


def _handle_vector_request(
    input_file: UploadFile,
    output_format: str,
    source_crs: str | None,
    target_crs: str | None,
) -> FileResponse:
    temp_root = _runtime_temp_root()
    temp_root.mkdir(parents=True, exist_ok=True)
    workspace = _create_workspace("map-data-converter-vector")
    try:
        normalized_output = _normalize_vector_format(output_format)
        upload_name = input_file.filename or f"upload.{normalized_output}"
        upload_path = workspace / upload_name
        _save_upload_file(input_file, upload_path)

        resolved_input = _resolve_vector_input(upload_path)
        output_path = workspace / "output" / f"{resolved_input.stem}.{normalized_output}"
        output_path.parent.mkdir(parents=True, exist_ok=True)

        convert_vector_dataset(
            input_path=resolved_input,
            output_path=output_path,
            source_crs=source_crs,
            target_crs=target_crs,
        )

        if normalized_output == "shp":
            archived_path = workspace / "output" / f"{resolved_input.stem}-shapefile.zip"
            _archive_shapefile_bundle(output_path, archived_path)
            return FileResponse(
                archived_path,
                filename=archived_path.name,
                media_type="application/zip",
                background=BackgroundTask(_cleanup_workspace, workspace),
            )

        return FileResponse(
            output_path,
            filename=output_path.name,
            media_type=_vector_media_type(normalized_output),
            background=BackgroundTask(_cleanup_workspace, workspace),
        )
    except HTTPException:
        _cleanup_workspace(workspace)
        raise
    except (ValueError, zipfile.BadZipFile, shapefile.ShapefileException) as exc:
        _cleanup_workspace(workspace)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover
        _cleanup_workspace(workspace)
        logger.exception("Vector conversion failed.")
        raise HTTPException(status_code=500, detail=f"Vector conversion failed: {exc}") from exc


def _normalize_vector_format(output_format: str) -> str:
    normalized = output_format.lower().lstrip(".")
    if normalized not in SUPPORTED_VECTOR_FORMATS:
        raise HTTPException(status_code=400, detail=f"Unsupported vector output format: {output_format}")
    return normalized


def _normalize_tile_format(output_format: str | None) -> str:
    if output_format is None:
        raise HTTPException(status_code=400, detail="A tile format is required.")
    normalized = output_format.lower().lstrip(".")
    if normalized not in SUPPORTED_TILE_FORMATS:
        raise HTTPException(status_code=400, detail=f"Unsupported tile format: {output_format}")
    return normalized


def _normalize_tile_compression_mode(mode: str) -> str:
    normalized = mode.lower().strip()
    if normalized not in SUPPORTED_TILE_COMPRESSION_MODES:
        raise HTTPException(status_code=400, detail=f"Unsupported tile compression mode: {mode}")
    return normalized


def _normalize_tile_scheme(tile_scheme: str) -> str:
    normalized = tile_scheme.lower().strip()
    if normalized not in SUPPORTED_TILE_SCHEMES:
        raise HTTPException(status_code=400, detail=f"Unsupported tile scheme: {tile_scheme}")
    return normalized


def _normalize_tile_slice_output_mode(output_mode: str) -> str:
    normalized = output_mode.lower().strip()
    if normalized not in SUPPORTED_TILE_OUTPUT_MODES:
        raise HTTPException(status_code=400, detail=f"Unsupported tile slice output mode: {output_mode}")
    return normalized


def _normalize_raster_merge_mode(mode: str) -> str:
    normalized = mode.lower().strip()
    if normalized not in SUPPORTED_RASTER_MERGE_MODES:
        raise HTTPException(status_code=400, detail=f"Unsupported raster merge mode: {mode}")
    return normalized


def _normalize_raster_output_format(output_format: str) -> str:
    normalized = output_format.lower().lstrip(".")
    if normalized not in SUPPORTED_RASTER_OUTPUT_FORMATS:
        raise HTTPException(status_code=400, detail=f"Unsupported raster output format: {output_format}")
    return normalized


def _normalize_asset_type(asset_type: str | None) -> str | None:
    if asset_type is None or not asset_type.strip():
        return None
    normalized = asset_type.strip().lower()
    if normalized not in {"vector", "raster"}:
        raise ValueError("asset_type 仅支持 vector 或 raster。")
    return normalized


def _save_upload_file(upload: UploadFile, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    upload.file.seek(0)
    with destination.open("wb") as target_file:
        shutil.copyfileobj(upload.file, target_file)


def _resolve_vector_input(upload_path: Path) -> Path:
    suffix = upload_path.suffix.lower()
    if suffix != ".zip":
        if suffix.lstrip(".") not in SUPPORTED_VECTOR_FORMATS:
            raise ValueError(f"Unsupported input vector format: {upload_path.suffix}")
        if suffix == ".shp":
            _validate_shapefile_bundle(upload_path)
        return upload_path

    extract_root = upload_path.parent / "input-extracted"
    _extract_archive(upload_path, extract_root)
    candidates = [
        path
        for path in extract_root.rglob("*")
        if path.is_file() and path.suffix.lower().lstrip(".") in SUPPORTED_VECTOR_FORMATS
    ]
    if not candidates:
        raise ValueError("No supported vector file was found in the uploaded archive.")
    if len(candidates) > 1:
        shp_candidates = [candidate for candidate in candidates if candidate.suffix.lower() == ".shp"]
        if len(shp_candidates) == 1:
            return shp_candidates[0]
        raise ValueError("Uploaded archive must contain exactly one vector dataset.")
    return candidates[0]


def _extract_archive(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path) as archive:
        archive.extractall(destination)


def _resolve_raster_merge_inputs(upload_path: Path) -> list[Path]:
    normalized_suffix = upload_path.suffix.lower()
    if normalized_suffix != ".zip":
        if normalized_suffix not in SUPPORTED_RASTER_INPUT_SUFFIXES:
            raise ValueError(f"Unsupported raster input format: {upload_path.suffix}")
        return [upload_path]

    extract_root = upload_path.parent / "raster-merge-input"
    _extract_archive(upload_path, extract_root)
    raster_inputs = find_raster_inputs(extract_root)
    if not raster_inputs:
        raise ValueError("No raster files were found in the uploaded archive.")
    return raster_inputs


def _resolve_tile_merge_sources(upload_path: Path, workspace: Path) -> list[Path]:
    extract_root = upload_path.parent / "tile-merge-input"
    _extract_archive(upload_path, extract_root)

    source_roots: list[Path] = []
    if _contains_tile_files(extract_root):
        source_roots.append(extract_root)

    nested_archives = sorted(path for path in extract_root.rglob("*.zip") if path.is_file())
    for index, nested_archive in enumerate(nested_archives, start=1):
        nested_root = workspace / f"tile-source-{index}"
        _extract_archive(nested_archive, nested_root)
        if _contains_tile_files(nested_root):
            source_roots.append(nested_root)

    unique_roots: list[Path] = []
    seen: set[Path] = set()
    for root in source_roots:
        resolved = root.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique_roots.append(root)

    if not unique_roots:
        raise ValueError("No tile datasets were found in the uploaded archive.")
    return unique_roots


def _archive_shapefile_bundle(shapefile_path: Path, archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for suffix in SHAPEFILE_PART_SUFFIXES:
            part_path = shapefile_path.with_suffix(suffix)
            if part_path.exists():
                archive.write(part_path, arcname=part_path.name)


def _validate_shapefile_bundle(shapefile_path: Path) -> None:
    if not shapefile_path.exists():
        raise ValueError("上传的 .shp 文件不存在。")
    if not shapefile_path.with_suffix(".dbf").exists():
        raise ValueError("SHP 上传不完整，缺少同名 .dbf 文件。请上传包含整套 SHP 文件的 zip，或在桌面端直接选择 .shp 文件。")


def _archive_directory(source_root: Path, archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source_root.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=path.relative_to(source_root).as_posix())


def _contains_tile_files(root: Path) -> bool:
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        suffix = path.suffix.lower().lstrip(".")
        if suffix not in SUPPORTED_TILE_FORMATS:
            continue
        parts = path.parts
        if len(parts) < 3:
            continue
        zoom_part, x_part, filename = parts[-3], parts[-2], parts[-1]
        if zoom_part.isdigit() and x_part.isdigit() and Path(filename).stem.isdigit():
            return True
    return False


def _vector_media_type(output_format: str) -> str:
    if output_format in {"geojson", "json"}:
        return "application/geo+json"
    if output_format == "kml":
        return "application/vnd.google-earth.kml+xml"
    return "application/octet-stream"


def _cleanup_workspace(workspace: Path) -> None:
    shutil.rmtree(workspace, ignore_errors=True)


def _runtime_temp_root() -> Path:
    return Path.cwd() / ".runtime-tmp"


def _create_workspace(prefix: str) -> Path:
    workspace = _runtime_temp_root() / f"{prefix}-{uuid4().hex}"
    workspace.mkdir(parents=True, exist_ok=False)
    return workspace


def _tile_compression_filename(mode: str, target_format: str | None) -> str:
    if mode == "lossy" and target_format:
        return f"tiles-{mode}-{target_format}.zip"
    return f"tiles-{mode}.zip"


def _archive_batch_exports(entries: list[dict[str, Any]], archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "asset_count": len(entries),
        "assets": [
            {
                "asset_id": str(entry["asset_id"]),
                "name": str(entry["name"]),
                "filename": str(entry["filename"]),
                "asset_type": str(entry["asset_type"]),
                "format": str(entry["format"]),
            }
            for entry in entries
        ],
    }
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for entry in entries:
            export_path = Path(entry["path"])
            safe_name = _sanitize_archive_component(str(entry["name"]))
            prefix = f"{safe_name}-{str(entry['asset_id'])[:8]}"
            archive.write(export_path, arcname=f"{prefix}/{str(entry['filename'])}")


def _sanitize_archive_component(value: str) -> str:
    sanitized = "".join(character if character.isalnum() or character in {"-", "_"} else "_" for character in value)
    return sanitized or "asset"


def _service_base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _media_type_for_path(path: Path) -> str:
    return guess_type(path.name)[0] or "application/octet-stream"
