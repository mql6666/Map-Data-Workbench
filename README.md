# map-data-converter

Python 3.12 + `uv` FastAPI + PyQt5 implementation for all six requirements in the document:

- local geospatial data management
- map tiling
- map merging
- lightweight map service publishing
- map tile compression
- vector data format conversion
- spatial coordinate reference system conversion
- map tile file type conversion

## Setup

```powershell
uv python install 3.12
uv sync
```

## Run API

```powershell
uv run map-data-converter --host 0.0.0.0 --port 8000
```

To override the managed data repository directory:

```powershell
uv run map-data-converter --host 0.0.0.0 --port 8000 --data-root D:\map-data-store
```

To override the log output directory:

```powershell
uv run map-data-converter --host 0.0.0.0 --port 8000 --log-root D:\map-logs
```

Swagger UI:

```text
http://127.0.0.1:8000/docs
```

## Run Desktop Client

```powershell
uv run map-data-converter-desktop
```

Desktop client features:

- local data import and management
- metadata inspection and data preview
- data export
- batch export and asset deletion
- configurable log output directory
- log list, log content viewing, log download, and log deletion
- geospatial raster-to-tile SQLite slicing
- raster merge and tile merge
- map tile service publishing, preview, and management
- tile compression
- configurable managed data repository directory
- configure API base URL
- health check for the FastAPI service
- optional local API startup from the desktop app
- vector format conversion
- coordinate transformation
- tile archive conversion

## API

`POST /api/v1/data/import`

- multipart upload `input_file`
- supports `GeoJSON/KML/SHP(zip)` vector files and `tif/tiff/img` raster files
- imports data into the local managed data library

`GET /health`

- returns service status, managed data repository directory, published service directory, and log output directory

`GET /api/v1/logs`

- returns all log files under the current log output directory

`GET /api/v1/logs/content`

- query params: `path`, `lines`
- reads the tail content of one log file

`GET /api/v1/logs/download`

- query param: `path`
- downloads one log file

`DELETE /api/v1/logs`

- query param: `path`
- deletes one log file

`GET /api/v1/data/assets`

- query params: `q`, `asset_type`, `data_format`
- returns imported asset summaries

`GET /api/v1/data/assets/{asset_id}/metadata`

- returns extracted metadata for the managed dataset

`GET /api/v1/data/assets/{asset_id}/preview`

- returns a vector sample feature collection or raster summary

`GET /api/v1/data/assets/{asset_id}/download`

- exports the managed dataset as the original file or shapefile zip bundle

`POST /api/v1/data/assets/export-batch`

- request body: `{"asset_ids": ["...", "..."]}`
- exports multiple managed datasets into a single zip archive

`DELETE /api/v1/data/assets/{asset_id}`

- deletes one managed dataset from the local data library

## Configuration

The project stores desktop-side settings in `.map-data-converter.json` when you set a custom data repository directory or log output directory in the client.

The backend resolves the managed data repository directory in this order:

1. `--data-root`
2. `MAP_DATA_STORE_ROOT`
3. `.map-data-converter.json`
4. default project directory `.data-store`

The backend resolves the log output directory in this order:

1. `--log-root`
2. `MAP_DATA_LOG_ROOT`
3. `.map-data-converter.json`
4. default project directory `.logs`

`POST /api/v1/vector/convert`

- multipart upload `input_file`
- form fields: `output_format`, `source_crs`, `target_crs`
- supports direct `GeoJSON/KML` files and zipped `SHP` bundles

`POST /api/v1/vector/transform`

- multipart upload `input_file`
- form fields: `output_format`, `source_crs`, `target_crs`
- used for coordinate transformation and optional format conversion

`POST /api/v1/tiles/convert`

- multipart upload `archive`
- form fields: `target_format`, `source_format`, `quality`
- input is a zip archive containing `z/x/y` tile directories
- output is a zip archive with converted tile images

`POST /api/v1/tiles/compress`

- multipart upload `archive`
- form fields: `mode`, `source_format`, `target_format`, `quality`
- supports `archive`, `lossless`, and `lossy` compression modes
- always outputs a single zip archive for tile storage

`POST /api/v1/tiles/slice`

- multipart upload `input_file`
- form fields: `min_zoom`, `max_zoom`, `tile_format`, `tile_scheme`, `output_mode`, `tile_size`, `quality`, `threads`
- `output_mode=sqlite` slices georeferenced raster input into a single `.sqlite` tile database
- `output_mode=directory` slices georeferenced raster input into `z/x/y` tile folders and returns a zip archive over HTTP
- the desktop client will automatically extract `directory` mode output into the selected local folder
- SQLite output uses the `infos` table plus `blocks / blocks_z_x_y` tile tables
- supports `xyz` and `tms` tile schemes, with tiles rendered in Web Mercator

`POST /api/v1/raster/merge`

- multipart upload `archive`
- the archive contains multiple raster files to be merged
- form fields: `mode`, `output_format`, `columns`, `quality`
- supports `horizontal`, `vertical`, `grid`, and `auto` merge modes

`POST /api/v1/tiles/merge`

- multipart upload `archive`
- input can be a bundle zip containing one or more tile zips or tile directories
- merges different regions and zoom levels into a single tile archive
- later sources overwrite earlier ones when tile paths collide

`POST /api/v1/services/publish`

- multipart upload `archive`
- form field: `service_name`
- accepts a tile `zip` archive or a tile `.sqlite` database
- publishes a lightweight XYZ tile service

`GET /api/v1/services`

- returns all published map services

`GET /api/v1/services/{service_id}`

- returns service metadata and XYZ URL templates

`DELETE /api/v1/services/{service_id}`

- deletes one published map tile service

`GET /services/xyz/{service_id}/{z}/{x}/{y}`

- serves published XYZ tile content directly for web, mobile, or desktop clients

## CLI

The original CLI is still available:

```powershell
uv run map-data-converter-cli vector --input .\data\source.geojson --output .\data\target.kml --source-crs EPSG:4326
uv run map-data-converter-cli crs --input .\data\source.geojson --output .\data\target.geojson --source-crs EPSG:4326 --target-crs EPSG:3857
uv run map-data-converter-cli tiles --input-dir .\tiles-png --output-dir .\tiles-webp --target-format webp --quality 85
```
