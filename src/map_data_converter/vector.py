from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from pyogrio.raw import read as pyogrio_read
import shapefile
from pyproj import CRS, Transformer
from shapely.geometry import MultiLineString, MultiPoint, MultiPolygon, Point, shape
from shapely.geometry.base import BaseGeometry
from shapely.geometry.geo import mapping
from shapely.ops import transform
from shapely.wkb import loads as load_wkb

from .models import VectorDataset, VectorFeature

SUPPORTED_VECTOR_FORMATS = {"geojson", "json", "kml", "shp"}
KML_NAMESPACE = "http://www.opengis.net/kml/2.2"


def convert_vector_dataset(
    input_path: str | Path,
    output_path: str | Path,
    source_crs: str | None = None,
    target_crs: str | None = None,
) -> VectorDataset:
    input_file = Path(input_path)
    output_file = Path(output_path)

    dataset = load_vector_dataset(input_file, source_crs=source_crs)
    destination_format = _detect_vector_format(output_file)

    effective_target_crs = target_crs
    if destination_format == "kml" and effective_target_crs is None:
        effective_target_crs = "EPSG:4326"

    if effective_target_crs:
        dataset = transform_dataset_coordinates(dataset, effective_target_crs, source_crs=source_crs)

    save_vector_dataset(dataset, output_file)
    return dataset


def transform_dataset_coordinates(
    dataset: VectorDataset,
    target_crs: str,
    source_crs: str | None = None,
) -> VectorDataset:
    resolved_source_crs = source_crs or dataset.crs
    if not resolved_source_crs:
        raise ValueError("A source CRS is required to transform coordinates.")

    source = CRS.from_user_input(resolved_source_crs)
    target = CRS.from_user_input(target_crs)
    if source == target:
        return VectorDataset(features=list(dataset.features), crs=target.to_string())

    transformer = Transformer.from_crs(source, target, always_xy=True)
    transformed_features = [
        VectorFeature(
            geometry=transform(transformer.transform, feature.geometry) if feature.geometry else None,
            properties=dict(feature.properties),
        )
        for feature in dataset.features
    ]
    return VectorDataset(features=transformed_features, crs=target.to_string())


def load_vector_dataset(path: str | Path, source_crs: str | None = None) -> VectorDataset:
    input_path = Path(path)
    vector_format = _detect_vector_format(input_path)

    if vector_format in {"geojson", "json"}:
        dataset = _load_geojson(input_path)
    elif vector_format == "kml":
        dataset = _load_kml(input_path)
    elif vector_format == "shp":
        dataset = _load_shapefile(input_path)
    else:
        raise ValueError(f"Unsupported vector format: {input_path.suffix}")

    if source_crs:
        dataset.crs = CRS.from_user_input(source_crs).to_string()
    return dataset


def save_vector_dataset(dataset: VectorDataset, path: str | Path) -> None:
    output_path = Path(path)
    vector_format = _detect_vector_format(output_path)

    if vector_format in {"geojson", "json"}:
        _save_geojson(dataset, output_path)
    elif vector_format == "kml":
        prepared_dataset = dataset
        if dataset.crs and CRS.from_user_input(dataset.crs) != CRS.from_epsg(4326):
            prepared_dataset = transform_dataset_coordinates(dataset, "EPSG:4326")
        _save_kml(prepared_dataset, output_path)
    elif vector_format == "shp":
        _save_shapefile(dataset, output_path)
    else:
        raise ValueError(f"Unsupported vector format: {output_path.suffix}")


def _detect_vector_format(path: Path) -> str:
    extension = path.suffix.lower().lstrip(".")
    if extension not in SUPPORTED_VECTOR_FORMATS:
        raise ValueError(f"Unsupported vector format: {path.suffix}")
    return extension


def _load_geojson(path: Path) -> VectorDataset:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("type") != "FeatureCollection":
        raise ValueError("GeoJSON input must be a FeatureCollection.")

    crs_name = None
    crs_payload = payload.get("crs")
    if isinstance(crs_payload, dict):
        crs_name = crs_payload.get("properties", {}).get("name")

    features = [
        VectorFeature(
            geometry=shape(feature["geometry"]) if feature.get("geometry") else None,
            properties=dict(feature.get("properties") or {}),
        )
        for feature in payload.get("features", [])
    ]
    return VectorDataset(features=features, crs=crs_name)


def _save_geojson(dataset: VectorDataset, path: Path) -> None:
    feature_collection: dict[str, Any] = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": mapping(feature.geometry) if feature.geometry else None,
                "properties": feature.properties,
            }
            for feature in dataset.features
        ],
    }
    if dataset.crs:
        feature_collection["crs"] = {
            "type": "name",
            "properties": {"name": dataset.crs},
        }

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(feature_collection, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _load_kml(path: Path) -> VectorDataset:
    tree = ET.parse(path)
    root = tree.getroot()
    namespace = {"kml": KML_NAMESPACE}
    placemarks = root.findall(".//kml:Placemark", namespace)

    features = [_parse_kml_placemark(placemark, namespace) for placemark in placemarks]
    return VectorDataset(features=features, crs="EPSG:4326")


def _parse_kml_placemark(placemark: ET.Element, namespace: dict[str, str]) -> VectorFeature:
    properties: dict[str, Any] = {}

    name_text = _find_text(placemark, "kml:name", namespace)
    description_text = _find_text(placemark, "kml:description", namespace)
    if name_text:
        properties["name"] = name_text
    if description_text:
        properties["description"] = description_text

    for data in placemark.findall(".//kml:ExtendedData/kml:Data", namespace):
        key = data.attrib.get("name")
        value = _find_text(data, "kml:value", namespace)
        if key and value is not None:
            properties[key] = value

    geometry = _parse_kml_geometry(placemark, namespace)
    return VectorFeature(geometry=geometry, properties=properties)


def _parse_kml_geometry(node: ET.Element, namespace: dict[str, str]) -> BaseGeometry | None:
    node_tag = _strip_namespace(node.tag)
    if node_tag == "Point":
        return Point(_parse_coordinate_string(_find_text(node, "kml:coordinates", namespace), single=True)[0])
    if node_tag == "LineString":
        coordinates = _parse_coordinate_string(_find_text(node, "kml:coordinates", namespace))
        return shape({"type": "LineString", "coordinates": coordinates})
    if node_tag == "Polygon":
        rings = []
        outer = node.find(".//kml:outerBoundaryIs/kml:LinearRing/kml:coordinates", namespace)
        if outer is None or outer.text is None:
            raise ValueError("Polygon geometry is missing an outer boundary.")
        rings.append(_parse_coordinate_string(outer.text))
        for inner in node.findall(".//kml:innerBoundaryIs/kml:LinearRing/kml:coordinates", namespace):
            if inner.text:
                rings.append(_parse_coordinate_string(inner.text))
        return shape({"type": "Polygon", "coordinates": rings})
    if node_tag == "MultiGeometry":
        geometries: list[BaseGeometry] = []
        for nested_child in list(node):
            geometry = _parse_kml_geometry(nested_child, namespace)
            if geometry is not None:
                geometries.append(geometry)
        if not geometries:
            return None
        return _merge_multi_geometries(geometries)

    for child in list(node):
        tag = _strip_namespace(child.tag)
        if tag == "Point":
            return Point(_parse_coordinate_string(_find_text(child, "kml:coordinates", namespace), single=True)[0])
        if tag == "LineString":
            coordinates = _parse_coordinate_string(_find_text(child, "kml:coordinates", namespace))
            return shape({"type": "LineString", "coordinates": coordinates})
        if tag == "Polygon":
            rings = []
            outer = child.find(".//kml:outerBoundaryIs/kml:LinearRing/kml:coordinates", namespace)
            if outer is None or outer.text is None:
                raise ValueError("Polygon geometry is missing an outer boundary.")
            rings.append(_parse_coordinate_string(outer.text))
            for inner in child.findall(".//kml:innerBoundaryIs/kml:LinearRing/kml:coordinates", namespace):
                if inner.text:
                    rings.append(_parse_coordinate_string(inner.text))
            return shape({"type": "Polygon", "coordinates": rings})
        if tag == "MultiGeometry":
            geometries: list[BaseGeometry] = []
            for nested_child in list(child):
                geometry = _parse_kml_geometry(nested_child, namespace)
                if geometry is not None:
                    geometries.append(geometry)
            if not geometries:
                return None
            return _merge_multi_geometries(geometries)

    return None


def _merge_multi_geometries(geometries: list[BaseGeometry]) -> BaseGeometry:
    geometry_types = {geometry.geom_type for geometry in geometries}
    if geometry_types <= {"Point"}:
        return MultiPoint(geometries)
    if geometry_types <= {"LineString"}:
        return MultiLineString(geometries)
    if geometry_types <= {"Polygon"}:
        return MultiPolygon(geometries)
    return shape(
        {
            "type": "GeometryCollection",
            "geometries": [mapping(geometry) for geometry in geometries],
        }
    )


def _save_kml(dataset: VectorDataset, path: Path) -> None:
    ET.register_namespace("", KML_NAMESPACE)
    kml = ET.Element(ET.QName(KML_NAMESPACE, "kml"))
    document = ET.SubElement(kml, ET.QName(KML_NAMESPACE, "Document"))

    for feature in dataset.features:
        placemark = ET.SubElement(document, ET.QName(KML_NAMESPACE, "Placemark"))
        _write_kml_properties(placemark, feature.properties)
        if feature.geometry is not None:
            _write_kml_geometry(placemark, feature.geometry)

    path.parent.mkdir(parents=True, exist_ok=True)
    tree = ET.ElementTree(kml)
    tree.write(path, encoding="utf-8", xml_declaration=True)


def _write_kml_properties(placemark: ET.Element, properties: dict[str, Any]) -> None:
    remaining_properties = dict(properties)

    name = remaining_properties.pop("name", None)
    if name is not None:
        name_element = ET.SubElement(placemark, ET.QName(KML_NAMESPACE, "name"))
        name_element.text = str(name)

    description = remaining_properties.pop("description", None)
    if description is not None:
        description_element = ET.SubElement(placemark, ET.QName(KML_NAMESPACE, "description"))
        description_element.text = str(description)

    if remaining_properties:
        extended_data = ET.SubElement(placemark, ET.QName(KML_NAMESPACE, "ExtendedData"))
        for key, value in remaining_properties.items():
            data = ET.SubElement(extended_data, ET.QName(KML_NAMESPACE, "Data"), {"name": str(key)})
            data_value = ET.SubElement(data, ET.QName(KML_NAMESPACE, "value"))
            data_value.text = "" if value is None else str(value)


def _write_kml_geometry(parent: ET.Element, geometry: BaseGeometry) -> None:
    geom_type = geometry.geom_type
    if geom_type == "Point":
        point = ET.SubElement(parent, ET.QName(KML_NAMESPACE, "Point"))
        coords = ET.SubElement(point, ET.QName(KML_NAMESPACE, "coordinates"))
        coords.text = _format_kml_coordinates(list(geometry.coords))
    elif geom_type == "LineString":
        line = ET.SubElement(parent, ET.QName(KML_NAMESPACE, "LineString"))
        coords = ET.SubElement(line, ET.QName(KML_NAMESPACE, "coordinates"))
        coords.text = _format_kml_coordinates(list(geometry.coords))
    elif geom_type == "Polygon":
        polygon = ET.SubElement(parent, ET.QName(KML_NAMESPACE, "Polygon"))
        outer_boundary = ET.SubElement(polygon, ET.QName(KML_NAMESPACE, "outerBoundaryIs"))
        outer_ring = ET.SubElement(outer_boundary, ET.QName(KML_NAMESPACE, "LinearRing"))
        outer_coords = ET.SubElement(outer_ring, ET.QName(KML_NAMESPACE, "coordinates"))
        outer_coords.text = _format_kml_coordinates(list(geometry.exterior.coords))
        for interior in geometry.interiors:
            inner_boundary = ET.SubElement(polygon, ET.QName(KML_NAMESPACE, "innerBoundaryIs"))
            inner_ring = ET.SubElement(inner_boundary, ET.QName(KML_NAMESPACE, "LinearRing"))
            inner_coords = ET.SubElement(inner_ring, ET.QName(KML_NAMESPACE, "coordinates"))
            inner_coords.text = _format_kml_coordinates(list(interior.coords))
    elif geom_type.startswith("Multi"):
        multi_geometry = ET.SubElement(parent, ET.QName(KML_NAMESPACE, "MultiGeometry"))
        for part in geometry.geoms:
            _write_kml_geometry(multi_geometry, part)
    elif geom_type == "GeometryCollection":
        multi_geometry = ET.SubElement(parent, ET.QName(KML_NAMESPACE, "MultiGeometry"))
        for part in geometry.geoms:
            _write_kml_geometry(multi_geometry, part)
    else:
        raise ValueError(f"Unsupported geometry type for KML export: {geom_type}")


def _load_shapefile(path: Path) -> VectorDataset:
    try:
        return _load_shapefile_with_pyogrio(path)
    except Exception:
        return _load_shapefile_with_pyshp(path)


def _load_shapefile_with_pyogrio(path: Path) -> VectorDataset:
    metadata, _, geometry_values, field_columns = pyogrio_read(path)
    field_names = [str(field_name) for field_name in metadata["fields"]]
    crs = metadata.get("crs")

    features = []
    row_count = len(geometry_values) if geometry_values is not None else len(field_columns[0]) if field_columns else 0
    for row_index in range(row_count):
        geometry = None
        if geometry_values is not None:
            geometry_wkb = geometry_values[row_index]
            if geometry_wkb is not None:
                geometry = load_wkb(geometry_wkb)

        properties = {
            field_name: _normalize_pyogrio_value(column[row_index])
            for field_name, column in zip(field_names, field_columns)
        }
        features.append(VectorFeature(geometry=geometry, properties=properties))

    return VectorDataset(features=features, crs=crs)


def _load_shapefile_with_pyshp(path: Path) -> VectorDataset:
    with shapefile.Reader(str(path)) as reader:
        field_names = [field[0] for field in reader.fields if field[0] != "DeletionFlag"]
        features = []
        for shape_record in reader.iterShapeRecords():
            geometry = shape(shape_record.shape.__geo_interface__) if shape_record.shape else None
            properties = {
                field_name: value
                for field_name, value in zip(field_names, shape_record.record)
            }
            features.append(VectorFeature(geometry=geometry, properties=properties))

    prj_path = path.with_suffix(".prj")
    crs = None
    if prj_path.exists():
        prj_text = prj_path.read_text(encoding="utf-8")
        crs = CRS.from_wkt(prj_text).to_string()
    return VectorDataset(features=features, crs=crs)


def _save_shapefile(dataset: VectorDataset, path: Path) -> None:
    if not dataset.features:
        raise ValueError("Shapefile export requires at least one feature.")

    path.parent.mkdir(parents=True, exist_ok=True)
    field_definitions = _build_field_definitions(dataset.features)
    shape_type = _infer_shapefile_shape_type(dataset.features)

    with shapefile.Writer(str(path), shapeType=shape_type) as writer:
        writer.autoBalance = 1
        for _, field_name, field_type, size, decimal in field_definitions:
            writer.field(field_name, field_type, size=size, decimal=decimal)

        ordered_fields = [original_key for original_key, *_ in field_definitions]
        for feature in dataset.features:
            _write_shapefile_geometry(writer, feature.geometry)
            writer.record(*[_coerce_record_value(feature.properties.get(name)) for name in ordered_fields])

    if dataset.crs:
        path.with_suffix(".prj").write_text(
            CRS.from_user_input(dataset.crs).to_wkt(),
            encoding="utf-8",
        )


def _build_field_definitions(features: list[VectorFeature]) -> list[tuple[str, str, str, int, int]]:
    original_keys = []
    seen = set()
    seen_original = set()
    for feature in features:
        for key in feature.properties:
            original_key = str(key)
            if original_key in seen_original:
                continue
            normalized = _make_shapefile_field_name(original_key, seen)
            original_keys.append((original_key, normalized))
            seen.add(normalized)
            seen_original.add(original_key)

    definitions: list[tuple[str, str, str, int, int]] = []
    for original_key, normalized_key in original_keys:
        values = [
            feature.properties.get(original_key)
            for feature in features
            if original_key in feature.properties
        ]
        if values and all(isinstance(value, bool) for value in values if value is not None):
            definitions.append((original_key, normalized_key, "L", 1, 0))
        elif values and all(isinstance(value, int) and not isinstance(value, bool) for value in values if value is not None):
            definitions.append((original_key, normalized_key, "N", 18, 0))
        elif values and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values if value is not None):
            definitions.append((original_key, normalized_key, "F", 18, 8))
        else:
            max_length = max((len(str(value)) for value in values if value is not None), default=1)
            definitions.append((original_key, normalized_key, "C", max(1, min(254, max_length)), 0))
    return definitions


def _infer_shapefile_shape_type(features: list[VectorFeature]) -> int:
    geometries = [feature.geometry for feature in features if feature.geometry is not None]
    if not geometries:
        return shapefile.NULL

    geometry_families = {_normalize_geometry_family(geometry.geom_type) for geometry in geometries}
    if len(geometry_families) > 1:
        raise ValueError("Shapefile export supports one geometry family per dataset.")

    family = geometry_families.pop()
    if family == "point":
        return shapefile.POINT
    if family == "line":
        return shapefile.POLYLINE
    if family == "polygon":
        return shapefile.POLYGON
    raise ValueError("Unsupported geometry family for shapefile export.")


def _normalize_geometry_family(geom_type: str) -> str:
    if geom_type in {"Point", "MultiPoint"}:
        return "point"
    if geom_type in {"LineString", "MultiLineString"}:
        return "line"
    if geom_type in {"Polygon", "MultiPolygon"}:
        return "polygon"
    raise ValueError(f"Unsupported geometry type: {geom_type}")


def _write_shapefile_geometry(writer: shapefile.Writer, geometry: BaseGeometry | None) -> None:
    if geometry is None:
        writer.null()
        return

    geom_type = geometry.geom_type
    if geom_type == "Point":
        x, y = geometry.coords[0][:2]
        writer.point(x, y)
        return
    if geom_type == "MultiPoint":
        writer.multipoint([list(point.coords[0][:2]) for point in geometry.geoms])
        return
    if geom_type == "LineString":
        writer.line([_ring_to_xy(geometry.coords)])
        return
    if geom_type == "MultiLineString":
        writer.line([_ring_to_xy(part.coords) for part in geometry.geoms])
        return
    if geom_type == "Polygon":
        writer.poly([_ring_to_xy(geometry.exterior.coords), *[_ring_to_xy(ring.coords) for ring in geometry.interiors]])
        return
    if geom_type == "MultiPolygon":
        parts = []
        for polygon in geometry.geoms:
            parts.append(_ring_to_xy(polygon.exterior.coords))
            parts.extend(_ring_to_xy(ring.coords) for ring in polygon.interiors)
        writer.poly(parts)
        return
    raise ValueError(f"Unsupported geometry type: {geom_type}")


def _ring_to_xy(coordinates: Any) -> list[list[float]]:
    return [[float(x), float(y)] for x, y, *_ in coordinates]


def _coerce_record_value(value: Any) -> Any:
    if value is None:
        return ""
    return value


def _normalize_pyogrio_value(value: Any) -> Any:
    if hasattr(value, "item"):
        return value.item()
    return value


def _make_shapefile_field_name(name: str, seen: set[str]) -> str:
    base = "".join(character if character.isalnum() else "_" for character in name) or "field"
    candidate = base[:10]
    index = 1
    while candidate in seen:
        suffix = str(index)
        candidate = f"{base[:10 - len(suffix)]}{suffix}"
        index += 1
    return candidate


def _parse_coordinate_string(
    raw_value: str | None,
    single: bool = False,
) -> list[tuple[float, float]] | tuple[tuple[float, float]]:
    if raw_value is None:
        raise ValueError("KML coordinates are missing.")
    coordinates = []
    for chunk in raw_value.strip().split():
        pieces = [piece for piece in chunk.split(",") if piece]
        if len(pieces) < 2:
            continue
        coordinates.append((float(pieces[0]), float(pieces[1])))
    if single:
        if len(coordinates) != 1:
            raise ValueError("Expected a single coordinate in KML Point geometry.")
        return (coordinates[0],)
    return coordinates


def _format_kml_coordinates(coordinates: list[tuple[float, ...]]) -> str:
    return " ".join(f"{coord[0]},{coord[1]}" for coord in coordinates)


def _find_text(node: ET.Element, pattern: str, namespace: dict[str, str]) -> str | None:
    result = node.find(pattern, namespace)
    return result.text if result is not None else None


def _strip_namespace(tag: str) -> str:
    return tag.split("}", maxsplit=1)[-1]
