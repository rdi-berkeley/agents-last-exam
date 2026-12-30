import importlib.util
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import cv2
from osgeo import gdal, ogr
from shapely import affinity, wkb
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union


def load_inspector(stage):
    import inspect_submission as inspection
    assert stage.resolve() == Path(__file__).resolve().parent
    for name in ("inspect_submission", "inspection_workspace", "metrics", "native_io"):
        assert Path(sys.modules[name].__file__).resolve() == stage.resolve() / (name + ".py")
    return inspection


def production_hashes(stage):
    return {name: hashlib.sha256((stage / name).read_bytes()).hexdigest() for name in (
        "verify.py", "inspect_submission.py", "inspection_workspace.py", "metrics.py", "native_io.py")}


def retain_case(evidence, name, root, record):
    record["deliverable_manifest"] = tree_manifest(root)
    record["deliverable_digest"] = hashlib.sha256(json.dumps(
        record["deliverable_manifest"], sort_keys=True).encode()).hexdigest()
    if evidence is not None:
        destination = evidence / name
        shutil.copytree(root, destination)
        record["deliverable_path"] = str(destination)
        (evidence / (name + ".json")).write_text(json.dumps(record, indent=2))


def tree_manifest(root):
    inventory = {}
    for path in sorted(root.rglob("*")):
        name = str(path.relative_to(root))
        if path.is_dir():
            inventory[name] = {"directory": True}
        else:
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            inventory[name] = {"bytes": path.stat().st_size, "sha256": digest.hexdigest()}
    return inventory


def inspect_preserving(inspection, root, assets, scratch):
    before = {"candidate": tree_manifest(root), "public": tree_manifest(Path("/case"))}
    result = inspection.inspect(root, assets, scratch)
    after = {"candidate": tree_manifest(root), "public": tree_manifest(Path("/case"))}
    assert before == after, ("inspection modified evidence", root, before, after)
    result["evidence_unchanged"] = True
    print("IMMUTABILITY_CHECK " + json.dumps({
        "case": root.name, "passed": True,
        "candidate_entries": len(before["candidate"]), "public_entries": len(before["public"]),
        "manifest_sha256": hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest(),
    }), flush=True)
    return result


def alter_project(path, change):
    with ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    name = next(name for name in entries if name.endswith(".qgs"))
    document = ET.fromstring(entries[name])
    change(document)
    entries[name] = ET.tostring(document, encoding="utf-8", xml_declaration=True)
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)


def edit_rows(path, change):
    package = ogr.Open(str(path), 1)
    layer = package.GetLayerByName("grains")
    for index, feature in enumerate(list(layer)):
        change(feature, index)
        assert layer.SetFeature(feature) == 0
    package = None


def rewrite_identity(path, fid=False, remap=False, field_type=ogr.OFTInteger64, missing=False):
    source = ogr.Open(str(path), 0)
    source_layer = source.GetLayerByName("grains")
    features = list(source_layer)
    codes = [feature.GetField("grain_id") for feature in features]
    if remap:
        codes = [-1, 0, -(2 ** 60)] + [2 ** 60 + index * 17 for index in range(len(features) - 3)]
    output = path.with_name("rewritten.gpkg")
    destination = ogr.GetDriverByName("GPKG").CreateDataSource(str(output))
    layer = destination.CreateLayer("grains", source_layer.GetSpatialRef(),
                                    source_layer.GetGeomType(), options=["FID=grain_id" if fid else "FID=fid"])
    if not fid and not missing:
        assert layer.CreateField(ogr.FieldDefn("grain_id", field_type)) == 0
    for name in ("axis_x", "axis_y", "axis_z"):
        assert layer.CreateField(ogr.FieldDefn(name, ogr.OFTReal)) == 0
    for original, code in reversed(list(zip(features, codes))):
        feature = ogr.Feature(layer.GetLayerDefn())
        if fid:
            feature.SetFID(2 ** 62 if code == -1 else code)
        elif not missing:
            feature.SetField("grain_id", str(code) if field_type == ogr.OFTString else code)
        for name in ("axis_x", "axis_y", "axis_z"):
            if original.IsFieldSetAndNotNull(name):
                feature.SetField(name, original.GetField(name))
        feature.SetGeometry(original.GetGeometryRef())
        assert layer.CreateFeature(feature) == 0
    if fid and -1 in codes:
        destination.ExecuteSQL(f'UPDATE grains SET grain_id=-1 WHERE grain_id={2 ** 62}')
    destination = None
    source = None
    output.replace(path)
    return codes


def run_checks(stage, retained_delivery=None, baseline_inspector=None, evidence=None):
    inspection = load_inspector(stage)
    hashes = production_hashes(stage)
    print("PRODUCTION_BINDING " + json.dumps(hashes), flush=True)
    assets = stage / "assets"
    from metrics import scientific_score
    reference = inspection.load_reference(assets)
    footprint = inspection.load_footprint(Path("/case"), reference[-1], reference[0])
    records = []
    for recording in sorted(Path("/case/recordings").glob("*.avi")):
        capture = cv2.VideoCapture(str(recording))
        success, frame = capture.read()
        capture.release()
        assert success and frame is not None, str(recording)
        print("VIDEO_CHECK " + json.dumps({"name": recording.name, "shape": list(frame.shape)}), flush=True)
    with tempfile.TemporaryDirectory(prefix="quartz-native-checks-") as temporary:
        workspace = Path(temporary)
        for case in ("reference", "alternative", "null_axes", "wrong_axes", "partial_null",
                     "duplicate_id", "absolute_source", "hidden_grains", "hidden_footprint",
                     "wrong_raster", "wrong_crs", "missing_layer", "missing_support_file", "malformed_project",
                     "corrupt_package", "encrypted_project",
                     "missing_grains", "empty_inventory", "missing_one", "duplicate_geometry",
                     "merged_inventory", "invalid_geometry", "too_small", "outside_footprint",
                     "clipped_grain", "zero_axis", "wrong_field_type", "layerid_source",
                     "far_component", "grid_crossing", "widespread_far_components",
                     "one_partial_null", "one_duplicate_id",
                     "duplicate_view", "readonly_grains",
                     "dense_large_delivery", "wal_package", "public_absolute", "public_relative"):
            root = workspace / case
            shutil.copytree(assets / "reference", root)
            package_path = root / "grain_fabric.gpkg"
            project_path = root / "grain_fabric.qgz"
            if case in {"alternative", "dense_large_delivery"}:
                package = ogr.Open(str(package_path), 1)
                assert package.GetLayerByName("grains").CreateField(ogr.FieldDefn("optional_notes", ogr.OFTString)) == 0
                package = None
                def alternate(feature, index):
                    feature.SetField("grain_id", -10000 - index * 3)
                    for name in ("axis_x", "axis_y", "axis_z"):
                        feature.SetField(name, -feature.GetField(name))
                    shape = wkb.loads(bytes(feature.GetGeometryRef().ExportToWkb()))
                    shape = affinity.translate(shape, xoff=0.02, yoff=-0.02)
                    feature.SetGeometry(ogr.CreateGeometryFromWkb(shape.wkb))
                    if case == "dense_large_delivery":
                        feature.GetGeometryRef().Segmentize(0.1)
                edit_rows(package_path, alternate)
                source = root / "inputs/xpl_brightest.tif"
                converted = root / "inputs/reencoded.tif"
                converted_dataset = gdal.Translate(str(converted), str(source), creationOptions=["COMPRESS=DEFLATE"])
                assert converted_dataset is not None
                converted_dataset = None
                shutil.move(converted, source)
                if case == "dense_large_delivery":
                    extra = root / "unrelated"
                    extra.mkdir()
                    for index in range(200):
                        (extra / f"extra-{index}.bin").write_bytes(b"unrelated" * 1000)
            elif case == "wal_package":
                with sqlite3.connect(package_path) as database:
                    assert database.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
                database.close()
            elif case in {"public_absolute", "public_relative"}:
                def public_sources(document):
                    for node in document.findall("./projectlayers/maplayer"):
                        source = node.find("datasource")
                        if source is not None and source.text and source.text.startswith("./inputs/"):
                            filename, separator, options = source.text.partition("|")
                            original = Path("/case/inputs") / Path(filename).name
                            filename = str(original) if case == "public_absolute" else os.path.relpath(original, root)
                            source.text = filename + separator + options
                alter_project(project_path, public_sources)
                shutil.rmtree(root / "inputs")
            elif case == "null_axes":
                edit_rows(package_path, lambda feature, index: [feature.SetFieldNull(name) for name in ("axis_x", "axis_y", "axis_z")])
            elif case == "wrong_axes":
                def wrong_axis(feature, index):
                    axis = np.array([feature.GetField(name) for name in ("axis_x", "axis_y", "axis_z")])
                    perpendicular = np.cross(axis, [1, 0, 0] if abs(axis[0]) < 0.9 else [0, 1, 0])
                    perpendicular /= np.linalg.norm(perpendicular)
                    for name, value in zip(("axis_x", "axis_y", "axis_z"), perpendicular):
                        feature.SetField(name, float(value))
                edit_rows(package_path, wrong_axis)
            elif case == "partial_null":
                edit_rows(package_path, lambda feature, index: feature.SetFieldNull("axis_x"))
            elif case == "one_partial_null":
                edit_rows(package_path, lambda feature, index: feature.SetFieldNull("axis_x") if index == 0 else None)
            elif case == "zero_axis":
                edit_rows(package_path, lambda feature, index: [feature.SetField(name, 0.0) for name in ("axis_x", "axis_y", "axis_z")])
            elif case == "duplicate_id":
                edit_rows(package_path, lambda feature, index: feature.SetField("grain_id", 1))
            elif case == "one_duplicate_id":
                edit_rows(package_path, lambda feature, index: feature.SetField("grain_id", 999999) if index < 2 else None)
            elif case in {"far_component", "grid_crossing", "widespread_far_components"}:
                def outside_component(feature, index):
                    if index and case != "widespread_far_components":
                        return
                    shape = wkb.loads(bytes(feature.GetGeometryRef().ExportToWkb()))
                    if case == "grid_crossing":
                        origin = shape.representative_point()
                        extension = LineString([(origin.x, origin.y), (1e6, origin.y)]).buffer(3)
                    else:
                        extension = box(1e6, 1e6, 2e6, 2e6)
                    feature.SetGeometry(ogr.ForceToMultiPolygon(ogr.CreateGeometryFromWkb(shape.union(extension).wkb)))
                edit_rows(package_path, outside_component)
            elif case == "absolute_source":
                def absolute(document):
                    for node in document.findall("./projectlayers/maplayer"):
                        if node.findtext("datasource", "").startswith("./grain_fabric.gpkg"):
                            node.find("datasource").text = str(package_path) + "|layername=grains"
                alter_project(project_path, absolute)
            elif case in {"hidden_grains", "hidden_footprint"}:
                text = "grain_fabric.gpkg" if case == "hidden_grains" else "analysis_area.gpkg"
                def hide(document):
                    for node in document.findall(".//layer-tree-layer"):
                        if text in node.get("source", ""):
                            node.set("checked", "Qt::Unchecked")
                alter_project(project_path, hide)
            elif case == "wrong_raster":
                for name in ("xpl_brightest.tif", "xpl_frame.tif"):
                    dataset = gdal.Open(str(root / "inputs" / name), gdal.GA_Update)
                    dataset.GetRasterBand(1).Fill(0)
                    dataset = None
            elif case == "wrong_crs":
                import sqlite3
                with sqlite3.connect(package_path) as database:
                    database.execute("UPDATE gpkg_geometry_columns SET srs_id=4326 WHERE table_name='grains'")
                    database.execute("UPDATE gpkg_contents SET srs_id=4326 WHERE table_name='grains'")
            elif case == "missing_layer":
                package = ogr.Open(str(package_path), 1)
                assert package.DeleteLayer(0) == 0
                package = None
            elif case == "malformed_project":
                project_path.write_bytes(b"not a QGIS project")
            elif case == "corrupt_package":
                package_path.write_bytes(b"SQLite format 3\x00" + bytes(4096))
            elif case == "encrypted_project":
                data = bytearray(project_path.read_bytes())
                for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
                    position = data.find(signature)
                    while position >= 0:
                        flags = struct.unpack_from("<H", data, position + offset)[0]
                        struct.pack_into("<H", data, position + offset, flags | 1)
                        position = data.find(signature, position + 4)
                project_path.write_bytes(data)
            elif case == "missing_support_file":
                (root / "inputs/optical_channels.tif").unlink()
            elif case == "missing_grains":
                package_path.unlink()
            elif case == "wrong_field_type":
                package = ogr.Open(str(package_path), 1)
                layer = package.GetLayerByName("grains")
                assert layer.DeleteField(layer.GetLayerDefn().GetFieldIndex("axis_x")) == 0
                assert layer.CreateField(ogr.FieldDefn("axis_x", ogr.OFTString)) == 0
                package = None
                edit_rows(package_path, lambda feature, index: feature.SetField("axis_x", "0.0"))
            elif case == "layerid_source":
                def layerid(document):
                    for node in document.findall("./projectlayers/maplayer"):
                        if "grain_fabric.gpkg" in node.findtext("datasource", ""):
                            node.find("datasource").text = "./grain_fabric.gpkg|layerid=0"
                alter_project(project_path, layerid)
            elif case in {"duplicate_view", "readonly_grains"}:
                from qgis.core import QgsProject, QgsVectorLayer
                project = QgsProject()
                assert project.read(str(project_path))
                if case == "duplicate_view":
                    readonly = QgsVectorLayer(str(package_path) + "|layername=grains", "A readonly view", "ogr")
                    readonly.setReadOnly(True)
                    project.addMapLayer(readonly)
                else:
                    for layer in project.mapLayers().values():
                        if "grain_fabric.gpkg" in layer.source():
                            layer.setReadOnly(True)
                assert project.write(str(project_path))
                project.clear()
            elif case in {"missing_one", "duplicate_geometry", "merged_inventory", "invalid_geometry",
                          "too_small", "outside_footprint", "clipped_grain"}:
                package = ogr.Open(str(package_path), 1)
                layer = package.GetLayerByName("grains")
                features = list(layer)
                feature = features[0].Clone()
                if case == "missing_one":
                    assert layer.DeleteFeature(feature.GetFID()) == 0
                elif case == "merged_inventory":
                    shapes = [wkb.loads(bytes(item.GetGeometryRef().ExportToWkb())) for item in features]
                    for item in features:
                        assert layer.DeleteFeature(item.GetFID()) == 0
                    feature.SetFID(-1)
                    feature.SetGeometry(ogr.CreateGeometryFromWkb(unary_union(shapes).wkb))
                    assert layer.CreateFeature(feature) == 0
                elif case == "invalid_geometry":
                    feature.SetGeometry(ogr.CreateGeometryFromWkt("MULTIPOLYGON (((0 0,100 100,0 100,100 0,0 0)))"))
                    assert layer.SetFeature(feature) == 0
                else:
                    feature.SetFID(-1)
                    feature.SetField("grain_id", 999999)
                    shape = wkb.loads(bytes(feature.GetGeometryRef().ExportToWkb()))
                    if case == "too_small":
                        shape = shape.representative_point().buffer(1.5)
                    elif case == "outside_footprint":
                        shape = affinity.translate(shape, xoff=1e6)
                    elif case == "clipped_grain":
                        shape = box(-1e6, -1e6, 1e6, 1e6)
                    feature.SetGeometry(ogr.ForceToMultiPolygon(ogr.CreateGeometryFromWkb(shape.wkb)))
                    assert layer.CreateFeature(feature) == 0
                package = None
            elif case == "empty_inventory":
                package = ogr.Open(str(package_path), 1)
                layer = package.GetLayerByName("grains")
                for feature in list(layer):
                    assert layer.DeleteFeature(feature.GetFID()) == 0
                package = None
            scratch = workspace / (case + "-scratch")
            scratch.mkdir()
            result = inspect_preserving(inspection, root, assets, scratch)
            geometry = result["metrics"]["geometry_f1"]
            axes = result["metrics"]["geometry_with_axis_f1"]
            native = result["native"]["valid"]
            overall = scientific_score(geometry, axes)
            if case in {"reference", "alternative", "layerid_source", "dense_large_delivery",
                        "wal_package", "public_absolute", "public_relative", "too_small", "outside_footprint",
                        "clipped_grain", "far_component", "widespread_far_components"}:
                assert geometry == axes == 1 and native, (case, result)
            elif case in {"null_axes", "wrong_axes", "partial_null", "zero_axis"}:
                assert geometry == 1 and axes == 0 and native, (case, result)
                assert overall == 0.6, (case, result)
            elif case == "one_partial_null":
                assert geometry == 1 and 0 < axes < 1 and native and 0.6 < overall < 1, (case, result)
            elif case == "empty_inventory":
                assert geometry == axes == 0, (case, result)
            elif case in {"missing_one", "duplicate_geometry", "grid_crossing", "invalid_geometry",
                          "one_duplicate_id"}:
                assert 0 < geometry == axes < 1 and native, (case, result)
                assert 0 < overall < 1, (case, result)
            elif case == "duplicate_id":
                assert 0 <= overall < 0.02 and native, (case, result)
            elif case == "merged_inventory":
                assert geometry == axes == 0 and native, (case, result)
            elif case == "wrong_crs":
                assert native and geometry == axes == 0, (case, result)
            elif case == "wrong_field_type":
                assert native, (case, result)
            else:
                assert not native, (case, result)
            expected = None
            if case not in {"wrong_crs", "missing_layer", "missing_grains", "corrupt_package"}:
                expert = inspection.load_reference(assets)[0]
                expected = expert.evaluate(package_path, assets)
                assert geometry == expected["geometry_f1"], (case, result, expected)
                assert axes == expected["geometry_with_axis_f1"], (case, result, expected)
                assert result["metrics"]["counted_prediction"] == expected["counted_prediction"]
                assert result["metrics"]["matches"] == expected["matches"], (case, result, expected)
            record = {"case": case, "geometry_f1": geometry, "axis_f1": axes,
                      "overall": overall, "counted_prediction": result["metrics"]["counted_prediction"],
                      "native": native, "seconds": result["elapsed_seconds"], "passed": True,
                      "schema_errors": result["schema"]["errors"],
                      "excluded": result["metrics"].get("excluded", {})}
            record["expected_science"] = expected
            record["production_hashes"] = hashes
            retain_case(evidence, case, root, record)
            records.append(record)
            print("NATIVE_CHECK " + json.dumps(record), flush=True)
            if baseline_inspector is not None and case in {"far_component", "grid_crossing", "too_small",
                                                          "outside_footprint", "clipped_grain", "one_partial_null"}:
                baseline_inspector(case, root, assets)
            if case == "dense_large_delivery" and retained_delivery is not None:
                shutil.copytree(root, retained_delivery, dirs_exist_ok=True)
        assert max(record["seconds"] for record in records) < 300
    records.extend(run_identity_checks(stage, inspection, baseline_inspector, evidence))
    assert production_hashes(stage) == hashes
    return records


def run_identity_checks(stage, inspection, baseline_inspector=None, evidence=None):
    from metrics import scientific_score
    assets = stage / "assets"
    records = []
    with tempfile.TemporaryDirectory(prefix="quartz-identity-checks-") as temporary:
        workspace = Path(temporary)
        comparisons = {}
        for case in ("reference", "remapped", "null_axes", "partial_null", "invalid_geometry", "null_geometry"):
            for fid in (False, True):
                name = f"identity_{case}_{'fid' if fid else 'attribute'}"
                root = workspace / name
                shutil.copytree(assets / "reference", root)
                package_path = root / "grain_fabric.gpkg"
                if case in {"null_axes", "partial_null"}:
                    names = ("axis_x", "axis_y", "axis_z") if case == "null_axes" else ("axis_x",)
                    edit_rows(package_path, lambda feature, index: [feature.SetFieldNull(field) for field in names])
                elif case in {"invalid_geometry", "null_geometry"}:
                    def invalidate(feature, index):
                        if index == 0:
                            feature.SetGeometry(None if case == "null_geometry" else ogr.CreateGeometryFromWkt(
                                "MULTIPOLYGON (((0 0,100 100,0 100,100 0,0 0)))"))
                    edit_rows(package_path, invalidate)
                codes = rewrite_identity(package_path, fid=fid, remap=case == "remapped")
                scratch = workspace / (name + "-scratch")
                scratch.mkdir()
                result = inspect_preserving(inspection, root, assets, scratch)
                parsed, errors = inspection.read_grains(package_path)
                expected_codes = set(codes[1:] if case in {"invalid_geometry", "null_geometry"} else codes)
                assert {code for code, shape, axis in parsed} == expected_codes, (name, codes, parsed)
                geometry = result["metrics"]["geometry_f1"]
                axes = result["metrics"]["geometry_with_axis_f1"]
                native = result["native"]["valid"]
                rewards = {"grain_instances": geometry, "grain_axes": axes, "native_delivery": float(native),
                           "overall": scientific_score(geometry, axes)}
                assert native, (name, result)
                if case in {"reference", "remapped"}:
                    assert all(value == 1 for value in rewards.values()), (name, result)
                elif case in {"null_axes", "partial_null"}:
                    assert geometry == 1 and axes == 0 and rewards["overall"] == 0.6, (name, result)
                    assert errors["invalid_axis"] == (len(codes) if case == "partial_null" else 0)
                else:
                    assert geometry == axes == (len(codes) - 1) / len(codes), (name, result)
                    assert errors["invalid_shape"] == 1, (name, errors)
                if not fid:
                    comparisons[case] = rewards
                    expert, reference_labels, reference_area, transform, reference_axes, reference_crs = inspection.load_reference(assets)
                    original, original_errors = expert.read_grains(package_path, reference_crs)
                    assert errors == original_errors, (name, errors, original_errors)
                    assert {code: shape.wkb for code, shape, axis in parsed} == {
                        code: shape.wkb for code, shape, axis in original}, name
                else:
                    assert rewards == comparisons[case], (name, rewards, comparisons[case])
                record = {"case": name, "rewards": rewards, "errors": dict(errors), "passed": True,
                          "exact_ids_preserved": True, "seconds": result["elapsed_seconds"]}
                record["production_hashes"] = production_hashes(stage)
                retain_case(evidence, name, root, record)
                records.append(record)
                print("IDENTITY_CHECK " + json.dumps(record), flush=True)
                if baseline_inspector is not None and case in {"reference", "remapped"}:
                    baseline_inspector(name, root, assets)
        for case in ("missing_id", "string_id", "real_id", "null_id", "duplicate_id"):
            name = "identity_" + case
            root = workspace / name
            shutil.copytree(assets / "reference", root)
            package_path = root / "grain_fabric.gpkg"
            field_type = {"string_id": ogr.OFTString, "real_id": ogr.OFTReal}.get(case, ogr.OFTInteger64)
            codes = rewrite_identity(package_path, field_type=field_type, missing=case == "missing_id")
            if case == "null_id":
                edit_rows(package_path, lambda feature, index: feature.SetFieldNull("grain_id") if index == 0 else None)
            elif case == "duplicate_id":
                edit_rows(package_path, lambda feature, index: feature.SetField("grain_id", -777) if index < 2 else None)
            scratch = workspace / (name + "-scratch")
            scratch.mkdir()
            result = inspect_preserving(inspection, root, assets, scratch)
            native = result["native"]["valid"]
            if case in {"null_id", "duplicate_id"}:
                assert native, (name, result)
                assert result["metrics"]["shape_errors"]["invalid_or_duplicate_id"] == 1, (name, result)
                assert result["metrics"]["counted_prediction"] == len(codes), (name, result)
                assert result["metrics"]["geometry_f1"] == (len(codes) - 1) / len(codes), (name, result)
            elif case == "missing_id":
                assert native and result["metrics"]["geometry_f1"] == 0, (name, result)
            else:
                assert native and result["metrics"]["geometry_f1"] == 0, (name, result)
                assert result["metrics"]["shape_errors"]["invalid_or_duplicate_id"] == len(codes), (name, result)
            record = {"case": name, "native": native, "schema": result["schema"],
                      "metrics": result["metrics"], "passed": True}
            record["production_hashes"] = production_hashes(stage)
            retain_case(evidence, name, root, record)
            records.append(record)
            print("IDENTITY_CHECK " + json.dumps(record), flush=True)
    return records


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    arguments = parser.parse_args()
    arguments.evidence.mkdir(parents=True, exist_ok=False)
    stage = Path(__file__).resolve().parent
    application = load_inspector(stage).initialize_qgis()
    records = run_checks(stage, evidence=arguments.evidence)
    (arguments.evidence / "records.json").write_text(json.dumps(records, indent=2))
