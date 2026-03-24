import importlib.util
import os
from pathlib import Path


def _configure_rasterio_paths() -> None:
    spec = importlib.util.find_spec("rasterio")
    if spec is None or spec.origin is None:
        return

    rasterio_root = Path(spec.origin).resolve().parent
    proj_data = rasterio_root / "proj_data"
    gdal_data = rasterio_root / "gdal_data"

    if proj_data.exists():
        os.environ["PROJ_DATA"] = str(proj_data)
        os.environ["PROJ_LIB"] = str(proj_data)
    if gdal_data.exists():
        os.environ["GDAL_DATA"] = str(gdal_data)


_configure_rasterio_paths()
