from collections import Counter
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import sys
import time
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

import numpy as np
from affine import Affine
from osgeo import gdal, ogr
from qgis.core import (
    QgsApplication, QgsGeometry, QgsPathResolver, QgsProject, QgsRasterLayer, QgsSettings,
    QgsProviderRegistry, QgsVectorDataProvider, QgsVectorLayer,
)
from rasterio.features import rasterize
from shapely import wkb
from shapely.ops import unary_union

from inspection_workspace import inspection_workspace
from native_io import (
    NativeInspectionError, native_call, ogr_features, open_raster, open_vector,
    qgis_details, qgis_features, qgis_success, raster_array, vector_layer,
)
from metrics import assign_pairs


class InvalidSubmission(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidSubmission(message)


def load_reference(assets):
    spec = importlib.util.spec_from_file_location("expert_score", assets / "score.py")
    expert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(expert)
    with np.load(assets / "ebsd_truth.npz", allow_pickle=False) as truth:
        labels = truth["labels"].copy()
        area = truth["field_mask"] == 1
        transform = Affine.from_gdal(*truth["ebsd_grid_transform"])
    axes = {int(code): np.asarray(axis) for code, axis in
            json.loads((assets / "ebsd_axes.json").read_text()).items()}
    package = open_vector(assets / "reference/grain_fabric.gpkg")
    crs = native_call("Protected reference CRS", lambda: vector_layer(package, "grains").GetSpatialRef().Clone(), nonnull=True)
    assert labels.shape == area.shape and labels.ndim == 2
    assert set(np.unique(labels)) - {0} == set(axes)
    assert all(abs(float(np.linalg.norm(axis)) - 1) < 1e-8 for axis in axes.values())
    return expert, labels, area, transform, axes, crs


def readable_package(path, grains=True):
    require(path.is_file(), "Missing grain_fabric.gpkg")
    with path.open("rb") as handle:
        require(handle.read(16) == b"SQLite format 3\x00", "Not a SQLite GeoPackage")
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as database:
            tables = {row[0] for row in database.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            require({"gpkg_contents", "gpkg_geometry_columns"}.issubset(tables),
                    "Missing GeoPackage metadata")
            integrity = list(database.execute("PRAGMA quick_check"))
            require(integrity == [("ok",)], f"Malformed GeoPackage: {integrity}")
            if grains:
                require("grains" in {name.lower() for name in tables}, "Missing grains table")
            for table, required_columns in (
                ("gpkg_contents", {"table_name", "data_type", "srs_id"}),
                ("gpkg_geometry_columns", {"table_name", "column_name", "geometry_type_name", "srs_id", "z", "m"}),
            ):
                columns = {row[1].lower() for row in database.execute(f"PRAGMA table_info({table})")}
                require(required_columns.issubset(columns), f"Malformed {table} metadata")
                if grains:
                    require(database.execute(f"SELECT 1 FROM {table} WHERE lower(table_name)='grains'").fetchone() is not None,
                            f"Missing grains registration in {table}")
    except sqlite3.DatabaseError as error:
        message = str(error).lower()
        corrupt = message in {"file is not a database", "database disk image is malformed"} or message.startswith("malformed database schema")
        if corrupt or getattr(error, "sqlite_errorname", "") in {"SQLITE_CORRUPT", "SQLITE_NOTADB"}:
            raise InvalidSubmission(f"Malformed GeoPackage: {error}") from error
        raise


def grain_schema(layer):
    definition = native_call("Grain layer definition", layer.GetLayerDefn, nonnull=True)
    fields = native_call("Grain field definitions", lambda: {
        definition.GetFieldDefn(index).GetName(): definition.GetFieldDefn(index).GetType()
        for index in range(definition.GetFieldCount())
    })
    identity_is_fid = native_call("Grain FID column", layer.GetFIDColumn) == "grain_id"
    if identity_is_fid:
        fields["grain_id"] = ogr.OFTInteger64
    require({"grain_id", "axis_x", "axis_y", "axis_z"}.issubset(fields),
            "Missing required grain fields")
    return fields, identity_is_fid


def schema_check(path, reference_crs, expert):
    package = open_vector(path)
    layer = vector_layer(package, "grains")
    if layer is None:
        raise NativeInspectionError("OGR did not expose the independently confirmed grains table")
    crs = native_call("Submitted grain CRS", layer.GetSpatialRef)
    require(crs is not None and expert.same_specimen_coordinates(crs, reference_crs),
            "Grains do not use the supplied micrometre specimen CRS")
    fields, identity_is_fid = grain_schema(layer)
    problems = Counter()
    if fields["grain_id"] not in {ogr.OFTInteger, ogr.OFTInteger64}:
        problems["grain_id_not_integer_field"] += 1
    if any(fields[name] != ogr.OFTReal for name in ("axis_x", "axis_y", "axis_z")):
        problems["axis_fields_not_real"] += 1
    return problems


def read_grains(path):
    package = open_vector(path)
    layer = vector_layer(package, "grains")
    if layer is None:
        raise NativeInspectionError("OGR did not expose the independently confirmed grains table")
    fields, identity_is_fid = grain_schema(layer)
    grains = []
    errors = Counter()
    identifiers = set()
    for feature in ogr_features(layer):
        code = native_call("Read grain identity", lambda: feature.GetFID() if identity_is_fid else feature.GetField("grain_id"))
        if not isinstance(code, int) or code in identifiers:
            errors["invalid_or_duplicate_id"] += 1
            continue
        identifiers.add(code)
        vector = native_call("Read grain axis", lambda: tuple(feature.GetField(name) for name in ("axis_x", "axis_y", "axis_z")))
        axis = None
        if any(value is not None for value in vector):
            try:
                values = np.array(vector, dtype=float)
                norm = np.linalg.norm(values)
                if np.isfinite(values).all() and 0.98 <= norm <= 1.02:
                    axis = values / norm
            except (TypeError, ValueError):
                pass
        if axis is None and any(value is not None for value in vector):
            errors["invalid_axis"] += 1
        geometry = native_call("Read grain geometry", feature.GetGeometryRef)
        if geometry is None or ogr.GT_Flatten(geometry.GetGeometryType()) not in {
            ogr.wkbPolygon, ogr.wkbMultiPolygon
        }:
            errors["invalid_shape"] += 1
            continue
        shape = wkb.loads(bytes(native_call("Export grain geometry", geometry.ExportToWkb, nonnull=True)))
        if shape.is_empty or not shape.is_valid or not np.isfinite(shape.bounds).all():
            errors["invalid_shape"] += 1
            continue
        grains.append((code, shape, axis))
    return grains, errors


def load_footprint(public, reference_crs, expert):
    package = open_vector(public / "inputs/analysis_area.gpkg")
    layer = vector_layer(package, "analysis_area")
    if layer is None:
        raise NativeInspectionError("Public analysis footprint layer is unavailable")
    footprint_crs = native_call("Public footprint spatial reference", layer.GetSpatialRef)
    if footprint_crs is None or not native_call("Compare public footprint CRS", lambda: expert.same_specimen_coordinates(footprint_crs, reference_crs)):
        raise RuntimeError("Public analysis footprint has an unusable layer or CRS")
    footprint = unary_union([
        wkb.loads(bytes(native_call("Read public footprint geometry", lambda: feature.GetGeometryRef().ExportToWkb(), nonnull=True)))
        for feature in ogr_features(layer)
    ])
    if footprint.is_empty or not footprint.is_valid:
        raise RuntimeError("Public analysis footprint is empty or invalid")
    return footprint


def scientific_metrics(path, reference, footprint=None):
    expert, labels, area, transform, axes, reference_crs = reference
    original_reader = expert.read_grains
    expert.read_grains = lambda submission, crs: read_grains(submission)
    try:
        return expert.evaluate(path, Path(expert.__file__).parent)
    finally:
        expert.read_grains = original_reader


def equivalent_raster(candidate, supplied):
    source = candidate_raster(candidate)
    for reference_path in supplied:
        reference = open_raster(reference_path)
        if (source.RasterXSize, source.RasterYSize, source.RasterCount) != (
            reference.RasterXSize, reference.RasterYSize, reference.RasterCount
        ):
            continue
        if not np.allclose(native_call("Raster transform", source.GetGeoTransform),
                           native_call("Reference raster transform", reference.GetGeoTransform), rtol=0, atol=1e-8):
            continue
        source_crs = native_call("Raster CRS", source.GetSpatialRef)
        reference_crs = native_call("Reference raster CRS", reference.GetSpatialRef)
        if source_crs is None or reference_crs is None or not source_crs.IsSame(reference_crs):
            continue
        if all(np.array_equal(raster_array(source, index), raster_array(reference, index), equal_nan=True)
               for index in range(1, reference.RasterCount + 1)):
            return True
    return False


def candidate_raster(path):
    try:
        return open_raster(path)
    except NativeInspectionError as error:
        header = b""
        size = 0
        with Path(path).open("rb") as stream:
            while True:
                block = stream.read(1024 * 1024)
                if not block:
                    break
                if not header:
                    header = block[:16]
                size += len(block)
        failures = [(number, message) for severity, number, message in error.diagnostics
                    if severity >= gdal.CE_Failure]
        unrecognized = bool(failures) and all(
            number == gdal.CPLE_OpenFailed and
            (message.endswith("not recognized as a supported file format.") or
             message.endswith("not recognized as being in a supported file format."))
            for number, message in failures
        )
        truncated_tiff = False
        if header[:4] in (b"II*\x00", b"MM\x00*"):
            if size < 8:
                truncated_tiff = True
            else:
                byte_order = "<" if header[:2] == b"II" else ">"
                directory_offset = struct.unpack(byte_order + "I", header[4:8])[0]
                truncated_tiff = directory_offset < 8 or directory_offset > size - 2
        elif header[:4] in (b"II+\x00", b"MM\x00+"):
            if size < 16:
                truncated_tiff = True
            else:
                byte_order = "<" if header[:2] == b"II" else ">"
                offset_size, reserved, directory_offset = struct.unpack(byte_order + "HHQ", header[4:16])
                truncated_tiff = (offset_size != 8 or reserved != 0 or
                                  directory_offset < 16 or directory_offset > size - 8)
        if unrecognized or truncated_tiff:
            raise InvalidSubmission(f"Malformed project raster {path}: {error}") from error
        raise


def check_public_rasters(public):
    for name in ("xpl_frame.tif", "xpl_brightest.tif", "optical_channels.tif"):
        path = public / "inputs" / name
        raster = open_raster(path)
        if raster.RasterCount < 1:
            raise NativeInspectionError(f"Public raster has no bands: {path}")
        for index in range(1, raster.RasterCount + 1):
            raster_array(raster, index)
        layer = QgsRasterLayer(str(path), name, "gdal")
        if not layer.isValid():
            raise NativeInspectionError(f"Public raster unavailable: {path}; {qgis_details(layer)}")


def check_project_layer(layer):
    if layer.isValid():
        return
    source = layer.source()
    decoded = QgsProviderRegistry.instance().decodeUri(layer.providerType(), source)
    path = decoded.get("path")
    if path:
        dependency = Path(path)
        require(dependency.is_file(), f"Missing project dependency: {path}")
        with dependency.open("rb") as stream:
            stream.read(1)
        if dependency.suffix.lower() == ".gpkg":
            readable_package(dependency, grains=False)
            with sqlite3.connect(dependency.as_uri() + "?mode=ro", uri=True) as database:
                registered = {row[0].lower() for row in database.execute("SELECT table_name FROM gpkg_contents")}
            require(bool(registered), "Project GeoPackage contains no registered layers")
            if decoded.get("layerName"):
                require(decoded["layerName"].lower() in registered,
                        f"Missing project layer: {decoded['layerName']}")
            package = open_vector(dependency)
            if decoded.get("layerName"):
                require(vector_layer(package, decoded["layerName"]) is not None,
                        f"Missing project layer: {decoded['layerName']}")
        elif isinstance(layer, QgsRasterLayer) and layer.providerType() == "gdal":
            candidate_raster(dependency)
    raise NativeInspectionError(f"QGIS layer unavailable: {source}; {qgis_details(layer)}")


def native_check(root, scratch, public, expert):
    project_path = root / "grain_fabric.qgz"
    require(project_path.is_file(), "Missing grain_fabric.qgz")
    with project_path.open("rb") as handle:
        handle.read(1)
    try:
        with ZipFile(project_path) as archive:
            names = [name for name in archive.namelist() if name.endswith(".qgs")]
            require(len(names) == 1, "QGZ must contain one native QGS document")
            require(not archive.getinfo(names[0]).flag_bits & 1, "Encrypted QGS content is not readable in QGIS")
            document = ET.fromstring(archive.read(names[0]))
    except (BadZipFile, ET.ParseError) as error:
        raise InvalidSubmission(f"Unreadable native project: {error}") from error
    require(document.tag == "qgis", "QGS document has no qgis root")
    project = QgsProject()
    try:
        try:
            qgis_success("Read QGIS project", project, lambda: project.read(str(project_path)))
        except NativeInspectionError:
            for layer in project.mapLayers().values():
                if not layer.isValid():
                    check_project_layer(layer)
            raise
        layers = list(project.mapLayers().values())
        for layer in layers:
            check_project_layer(layer)
        visible = [layer for layer in layers
                   if project.layerTreeRoot().findLayer(layer.id()).isVisible()]
        grains = []
        for layer in layers:
            if not isinstance(layer, QgsVectorLayer) or not layer.isValid() or layer.providerType() != "ogr":
                continue
            datasource, *tokens = layer.source().split("|")
            if Path(datasource).resolve() != (root / "grain_fabric.gpkg").resolve():
                continue
            options = dict(token.split("=", 1) for token in tokens if "=" in token)
            package = open_vector(datasource)
            if "layername" in options:
                selected = vector_layer(package, options["layername"])
            else:
                try:
                    layer_id = int(options.get("layerid", "0"))
                except ValueError:
                    continue
                selected = native_call("Select grains provider layer", lambda: package.GetLayer(layer_id))
            if selected is not None and selected.GetName() == "grains":
                grains.append(layer)
        require(len(grains) == 1 and grains[0] in visible,
                "Exactly one actual submitted grains layer must be loaded and visible")
        grain_ids = {layer.id() for layer in grains}
        grain_nodes = [node for node in document.findall("./projectlayers/maplayer")
                       if node.findtext("id") in grain_ids]
        relative_ids = {node.findtext("id") for node in grain_nodes if node.findtext("datasource") and
                        not os.path.isabs(node.findtext("datasource").split("|", 1)[0])}
        require(bool(relative_ids), "Submitted grains GeoPackage reference is not relative")
        study_path = public / "inputs/analysis_area.gpkg"
        study = QgsVectorLayer(str(study_path) + "|layername=analysis_area", "", "ogr")
        if not study.isValid():
            raise NativeInspectionError(f"Public footprint is unavailable; {qgis_details(study)}")
        footprint = QgsGeometry.unaryUnion([feature.geometry() for feature in qgis_features(study)])
        study_ogr = open_vector(study_path)
        study_crs = native_call("Public footprint CRS", lambda: vector_layer(study_ogr, "analysis_area").GetSpatialRef().Clone(), nonnull=True)

        def shows_footprint(layer):
            if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
                return False
            if not 1 <= layer.featureCount() <= 10:
                return False
            if layer.geometryType() != study.geometryType():
                return False
            from osgeo import osr
            candidate_crs = osr.SpatialReference()
            candidate_crs.ImportFromWkt(layer.crs().toWkt())
            if not expert.same_specimen_coordinates(candidate_crs, study_crs):
                return False
            coverage = QgsGeometry.unaryUnion([feature.geometry() for feature in qgis_features(layer)])
            return not coverage.isEmpty() and coverage.symDifference(footprint).area() <= 4.0

        require(any(shows_footprint(layer) for layer in visible), "Common footprint missing or hidden")
        supplied = [public / "inputs" / name for name in ("xpl_frame.tif", "xpl_brightest.tif")]
        require(any(isinstance(layer, QgsRasterLayer) and layer.isValid() and
                    equivalent_raster(layer.source(), supplied) for layer in visible),
                "No supplied crossed-polars image is visible")
        copy_path = scratch / "editability.gpkg"
        shutil.copyfile(root / "grain_fabric.gpkg", copy_path)
        editable = QgsVectorLayer(str(copy_path) + "|layername=grains", "", "ogr")
        if not editable.isValid():
            raise NativeInspectionError(f"Working-copy grains unavailable; {qgis_details(editable)}")
        require(any(layer.id() in relative_ids and not layer.readOnly() for layer in grains),
                "No editable relative grains view")
        capabilities = editable.dataProvider().capabilities()
        if not (capabilities & QgsVectorDataProvider.ChangeGeometries and
                capabilities & QgsVectorDataProvider.ChangeAttributeValues):
            raise NativeInspectionError(f"Working-copy provider lost editing capabilities; {qgis_details(editable)}")
        qgis_success("Start working-copy edit", editable, editable.startEditing)
        features = qgis_features(editable)
        qgis_success("Roll back working-copy edit", editable, editable.rollBack)
        return {"valid": True, "editable_rows": len(features),
                "visible_required_layers": True, "relative_grain_source": True}
    finally:
        project.clear()


def inspect_copy(root, assets, scratch, public):
    reference = load_reference(assets)
    expert, labels, area, transform, axes, reference_crs = reference
    footprint = load_footprint(public, reference_crs, expert)
    check_public_rasters(public)
    schema = {"valid": False, "errors": {}}
    metrics = assign_pairs([], len(axes), 0)
    package_path = root / "grain_fabric.gpkg"
    try:
        readable_package(package_path)
        problems = schema_check(package_path, reference_crs, expert)
        metrics = scientific_metrics(package_path, reference, footprint)
        schema = {"valid": not problems, "errors": dict(problems)}
    except InvalidSubmission as error:
        schema["errors"] = {"invalid_package": str(error)}
    try:
        native = native_check(root, scratch, public, expert)
    except InvalidSubmission as error:
        native = {"valid": False, "error": str(error)}
    return {"metrics": metrics, "schema": schema, "native": native}


def inspect(root, assets, scratch, public=Path("/case")):
    started = time.monotonic()
    with inspection_workspace(root, public, scratch) as workspace:
        processor = QgsPathResolver.setPathPreprocessor(workspace.relocate)
        try:
            result = inspect_copy(workspace.root, assets, scratch, workspace.public)
        finally:
            QgsPathResolver.removePathPreprocessor(processor)
    result["elapsed_seconds"] = time.monotonic() - started
    return result


def initialize_qgis():
    application = QgsApplication([], False)
    application.initQgis()
    QgsSettings().setValue("qgis/enableMacros", 0)
    return application


def main():
    application = initialize_qgis()
    result = inspect(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(),
                     Path(sys.argv[3]).resolve())
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
