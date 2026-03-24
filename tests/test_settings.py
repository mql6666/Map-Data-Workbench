from pathlib import Path

from map_data_converter.settings import AppSettings, load_settings, resolve_data_store_root, resolve_log_root, save_settings


def test_save_and_load_settings_roundtrip(tmp_path: Path) -> None:
    settings = AppSettings(
        data_store_root=str(tmp_path / "managed-assets"),
        log_root=str(tmp_path / "managed-logs"),
    )
    save_settings(settings, tmp_path)

    loaded = load_settings(tmp_path)

    assert loaded.data_store_root == str(tmp_path / "managed-assets")
    assert loaded.log_root == str(tmp_path / "managed-logs")


def test_resolve_data_store_root_prefers_explicit_value(tmp_path: Path) -> None:
    resolved = resolve_data_store_root(tmp_path / "custom-store")

    assert resolved == (tmp_path / "custom-store").resolve()


def test_resolve_log_root_prefers_explicit_value(tmp_path: Path) -> None:
    resolved = resolve_log_root(tmp_path / "custom-logs")

    assert resolved == (tmp_path / "custom-logs").resolve()
