# -*- coding: utf-8 -*-
from __future__ import annotations

import mimetypes
import re
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import SplitResult, unquote, urlsplit, urlunsplit
from uuid import uuid4

import httpx

SHAPEFILE_PART_SUFFIXES = (".shp", ".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx", ".qix")


@dataclass(slots=True)
class DownloadPayload:
    filename: str
    content: bytes
    content_type: str


@dataclass(slots=True)
class PreparedUpload:
    path: Path
    filename: str
    cleanup_dir: Path | None = None


def normalize_base_url(raw_value: str) -> str:
    base_url = raw_value.strip()
    if not base_url:
        raise ValueError("服务地址不能为空。")
    if not base_url.startswith(("http://", "https://")):
        base_url = f"http://{base_url}"
    parts = urlsplit(base_url.rstrip("/"))
    if not parts.netloc:
        raise ValueError("服务地址格式不正确。")

    normalized_netloc = parts.netloc
    if parts.hostname in {"0.0.0.0", "::", "[::]"}:
        replacement_host = "127.0.0.1"
        if parts.port:
            normalized_netloc = f"{replacement_host}:{parts.port}"
        else:
            normalized_netloc = replacement_host

    normalized = SplitResult(
        scheme=parts.scheme,
        netloc=normalized_netloc,
        path=parts.path,
        query=parts.query,
        fragment=parts.fragment,
    )
    return urlunsplit(normalized).rstrip("/")


def check_health(base_url: str, timeout: float = 10.0) -> dict[str, str]:
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        response = client.get(f"{normalize_base_url(base_url)}/health")
    _raise_for_response(response)
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("服务健康检查返回格式不正确。")
    return {str(key): str(value) for key, value in payload.items()}


def upload_and_download(
    *,
    base_url: str,
    endpoint: str,
    upload_field: str,
    upload_path: str | Path,
    form_data: Mapping[str, str],
    fallback_filename: str,
    timeout: float = 120.0,
) -> DownloadPayload:
    normalized_url = normalize_base_url(base_url)
    file_path = Path(upload_path)
    if not file_path.exists():
        raise FileNotFoundError(f"文件不存在：{file_path}")

    content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    with file_path.open("rb") as file_object:
        files = {upload_field: (file_path.name, file_object, content_type)}
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            response = client.post(f"{normalized_url}{endpoint}", data=dict(form_data), files=files)

    _raise_for_response(response)
    return DownloadPayload(
        filename=extract_download_filename(response.headers, fallback_filename),
        content=response.content,
        content_type=response.headers.get("content-type", "application/octet-stream"),
    )


def upload_vector_and_download(
    *,
    base_url: str,
    endpoint: str,
    upload_path: str | Path,
    form_data: Mapping[str, str],
    fallback_filename: str,
    timeout: float = 120.0,
) -> DownloadPayload:
    prepared = prepare_vector_upload(upload_path)
    try:
        return upload_and_download(
            base_url=base_url,
            endpoint=endpoint,
            upload_field="input_file",
            upload_path=prepared.path,
            form_data=form_data,
            fallback_filename=fallback_filename,
            timeout=timeout,
        )
    finally:
        if prepared.cleanup_dir:
            shutil.rmtree(prepared.cleanup_dir, ignore_errors=True)


def upload_file_and_get_json(
    *,
    base_url: str,
    endpoint: str,
    upload_field: str,
    upload_path: str | Path,
    form_data: Mapping[str, str],
    timeout: float = 120.0,
) -> dict[str, Any]:
    normalized_url = normalize_base_url(base_url)
    file_path = Path(upload_path)
    if not file_path.exists():
        raise FileNotFoundError(f"文件不存在：{file_path}")

    content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    with file_path.open("rb") as file_object:
        files = {upload_field: (file_path.name, file_object, content_type)}
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            response = client.post(f"{normalized_url}{endpoint}", data=dict(form_data), files=files)

    _raise_for_response(response)
    return _parse_json_response(response)


def upload_dataset_and_get_json(
    *,
    base_url: str,
    endpoint: str,
    upload_path: str | Path,
    form_data: Mapping[str, str],
    timeout: float = 120.0,
) -> dict[str, Any]:
    prepared = prepare_dataset_upload(upload_path)
    try:
        return upload_file_and_get_json(
            base_url=base_url,
            endpoint=endpoint,
            upload_field="input_file",
            upload_path=prepared.path,
            form_data=form_data,
            timeout=timeout,
        )
    finally:
        if prepared.cleanup_dir:
            shutil.rmtree(prepared.cleanup_dir, ignore_errors=True)


def request_json(
    *,
    base_url: str,
    endpoint: str,
    params: Mapping[str, str] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    normalized_url = normalize_base_url(base_url)
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        response = client.get(f"{normalized_url}{endpoint}", params=dict(params or {}))
    _raise_for_response(response)
    return _parse_json_response(response)


def post_json(
    *,
    base_url: str,
    endpoint: str,
    payload: Mapping[str, Any],
    timeout: float = 30.0,
) -> dict[str, Any]:
    normalized_url = normalize_base_url(base_url)
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        response = client.post(f"{normalized_url}{endpoint}", json=dict(payload))
    _raise_for_response(response)
    return _parse_json_response(response)


def delete_json(
    *,
    base_url: str,
    endpoint: str,
    params: Mapping[str, str] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    normalized_url = normalize_base_url(base_url)
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        response = client.delete(f"{normalized_url}{endpoint}", params=dict(params or {}))
    _raise_for_response(response)
    return _parse_json_response(response)


def download_from_endpoint(
    *,
    base_url: str,
    endpoint: str,
    params: Mapping[str, str] | None,
    fallback_filename: str,
    timeout: float = 120.0,
) -> DownloadPayload:
    normalized_url = normalize_base_url(base_url)
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        response = client.get(f"{normalized_url}{endpoint}", params=dict(params or {}))
    _raise_for_response(response)
    return DownloadPayload(
        filename=extract_download_filename(response.headers, fallback_filename),
        content=response.content,
        content_type=response.headers.get("content-type", "application/octet-stream"),
    )


def post_json_and_download(
    *,
    base_url: str,
    endpoint: str,
    payload: Mapping[str, Any],
    fallback_filename: str,
    timeout: float = 120.0,
) -> DownloadPayload:
    normalized_url = normalize_base_url(base_url)
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        response = client.post(f"{normalized_url}{endpoint}", json=dict(payload))
    _raise_for_response(response)
    return DownloadPayload(
        filename=extract_download_filename(response.headers, fallback_filename),
        content=response.content,
        content_type=response.headers.get("content-type", "application/octet-stream"),
    )


def download_from_url(
    *,
    url: str,
    fallback_filename: str,
    timeout: float = 120.0,
) -> DownloadPayload:
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        response = client.get(url)
    _raise_for_response(response)
    return DownloadPayload(
        filename=extract_download_filename(response.headers, fallback_filename),
        content=response.content,
        content_type=response.headers.get("content-type", "application/octet-stream"),
    )


def prepare_dataset_upload(upload_path: str | Path) -> PreparedUpload:
    path = Path(upload_path)
    if not path.exists():
        raise FileNotFoundError(f"文件不存在：{path}")
    if path.is_dir():
        shapefile_path = _find_single_shapefile(path)
        return _package_shapefile_bundle(shapefile_path)
    if path.suffix.lower() == ".shp":
        return _package_shapefile_bundle(path)
    return PreparedUpload(path=path, filename=path.name)


def prepare_vector_upload(upload_path: str | Path) -> PreparedUpload:
    return prepare_dataset_upload(upload_path)


def prepare_bundle_upload(
    upload_paths: Sequence[str | Path],
    *,
    prefix: str,
    archive_name: str,
) -> PreparedUpload:
    normalized_paths = [Path(path) for path in upload_paths]
    if not normalized_paths:
        raise ValueError("至少需要选择一个文件。")

    missing = [str(path) for path in normalized_paths if not path.exists()]
    if missing:
        raise FileNotFoundError(f"文件不存在：{missing[0]}")

    temp_root = _runtime_temp_root()
    temp_root.mkdir(parents=True, exist_ok=True)
    temp_dir = _create_workspace(prefix)
    archive_path = temp_dir / archive_name
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for index, path in enumerate(normalized_paths, start=1):
            archive.write(path, arcname=f"{index:02d}_{path.name}")

    return PreparedUpload(path=archive_path, filename=archive_path.name, cleanup_dir=temp_dir)


def extract_download_filename(headers: Mapping[str, str], fallback_filename: str) -> str:
    content_disposition = headers.get("content-disposition", "")
    match = re.search(r"filename\*=UTF-8''([^;]+)|filename=\"([^\"]+)\"|filename=([^;]+)", content_disposition)
    if not match:
        return fallback_filename

    filename = next((group for group in match.groups() if group), fallback_filename)
    return unquote(filename.strip().strip('"'))


def suggested_vector_filename(source_path: str | Path, output_format: str) -> str:
    source = Path(source_path)
    normalized = output_format.lower().lstrip(".")
    if normalized == "shp":
        return f"{source.stem}-shapefile.zip"
    return f"{source.stem}.{normalized}"


def suggested_tile_filename(target_format: str) -> str:
    normalized = target_format.lower().lstrip(".")
    return f"tiles-{normalized}.zip"


def save_download(payload: DownloadPayload, target_path: str | Path) -> Path:
    destination = Path(target_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(payload.content)
    return destination


def _find_single_shapefile(directory: Path) -> Path:
    candidates = sorted(path for path in directory.rglob("*.shp") if path.is_file())
    if not candidates:
        raise ValueError("目录中没有找到可用的 .shp 文件。")
    if len(candidates) > 1:
        raise ValueError("目录中包含多个 .shp 文件，请直接选择目标 .shp 文件。")
    return candidates[0]


def _package_shapefile_bundle(shapefile_path: Path) -> PreparedUpload:
    if shapefile_path.suffix.lower() != ".shp":
        raise ValueError("仅支持对 .shp 文件执行自动打包。")

    dbf_path = shapefile_path.with_suffix(".dbf")
    if not dbf_path.exists():
        raise ValueError("SHP 数据缺少 .dbf 文件，无法读取属性信息。")

    temp_root = _runtime_temp_root()
    temp_root.mkdir(parents=True, exist_ok=True)
    temp_dir = _create_workspace("map-data-converter-shp")
    archive_path = temp_dir / f"{shapefile_path.stem}.zip"
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for suffix in SHAPEFILE_PART_SUFFIXES:
            part_path = shapefile_path.with_suffix(suffix)
            if part_path.exists():
                archive.write(part_path, arcname=part_path.name)

    return PreparedUpload(path=archive_path, filename=archive_path.name, cleanup_dir=temp_dir)


def _runtime_temp_root() -> Path:
    return Path.cwd() / ".runtime-tmp"


def _create_workspace(prefix: str) -> Path:
    workspace = _runtime_temp_root() / f"{prefix}-{uuid4().hex}"
    workspace.mkdir(parents=True, exist_ok=False)
    return workspace


def _raise_for_response(response: httpx.Response) -> None:
    if response.is_success:
        return

    detail = None
    try:
        payload = response.json()
        if isinstance(payload, dict):
            detail = payload.get("detail")
    except ValueError:
        detail = None

    if detail is None:
        detail = response.text.strip() or f"请求失败，HTTP 状态码：{response.status_code}"
    raise RuntimeError(str(detail))


def _parse_json_response(response: httpx.Response) -> dict[str, Any]:
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("服务返回的 JSON 格式不正确。")
    return payload
