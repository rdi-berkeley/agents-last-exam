import csv
import gzip
import json
import os
from pathlib import Path
import struct
import sys
import time
import traceback
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, "/home/user/workspace/helper")
import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy
from vif_core import *
from checks import *
import native
from scoring import score_professional
from containers import polydata_xml
from native_io import CandidateDecodeError, load_native, read_polydata


CANDIDATE_ERRORS = (CandidateDecodeError, ValueError, TypeError, KeyError, UnicodeError, csv.Error,
                    gzip.BadGzipFile, EOFError, struct.error, zipfile.BadZipFile, ET.ParseError)


from reference import reference_geometry
from preflight import native_preflight

def evaluate(output, stage, scratch):
    started = time.monotonic()
    source_root = Path("/home/user/workspace")
    expected_hashes = load_json(stage / "input_hashes.json")
    if {name: sha256(source_root / "input" / name) for name in INPUT_FILES} != expected_hashes:
        raise RuntimeError("Evaluator source input hashes do not match protected manifest")
    frozen = load_json(stage / "reference_hashes.json")
    for relative, expected in frozen.items():
        if sha256(stage / "assets" / relative) != expected:
            raise RuntimeError("Protected reference changed: " + relative)
    software = load_json(source_root / "ENVIRONMENT.json")
    source = slicer.util.loadVolume(str(source_root / "input/em_crop.nrrd"))
    native.grid(source)
    gray = slicer.util.arrayFromVolume(source).copy()
    if gray.dtype != np.uint8:
        raise RuntimeError("Evaluator source is not native uint8")
    reference = np.load(stage / "assets/reference_labels.npy", allow_pickle=False)
    check_labels(reference)
    reference_fibers, reference_pairs = reference_geometry(stage / "assets/reference")
    preflight_checks = native_preflight(stage / "assets/reference", reference, gray)
    scores = dict.fromkeys(WEIGHTS, 0.0)
    result = {"scores": scores, "diagnostics": {}, "metrics": {}, "inventory": inventory(output),
              "native_preflight": preflight_checks}
    if not result["inventory"]["valid"]:
        result["diagnostics"]["package"] = result["inventory"]["errors"]
        return result
    try:
        labels = read_labels_nii(output / "final_labels.nii.gz")
    except CANDIDATE_ERRORS as error:
        result["diagnostics"]["target"] = str(error)
        return result
    fibers, pairs, measurements, relations, qc = derive(labels, gray)
    if not any(fiber["evaluable_path"] for fiber in fibers):
        result["diagnostics"]["target"] = "No evaluable observed principal path"
        return result
    points, metrics = score_professional(labels, reference, fibers, pairs, reference_fibers, reference_pairs)
    scores.update({name: float(np.clip(value / WEIGHTS[name], 0, 1)) for name, value in points.items()})
    result["metrics"] = metrics
    expected = model_arrays(fibers)
    native.O = output
    native.N = int(labels.max())

    def check(name, operation):
        try:
            scores[name] = float(bool(operation()))
            if not scores[name]:
                result["diagnostics"][name] = "Artifact failed validation or disagrees with the reconstruction"
        except CANDIDATE_ERRORS as error:
            result["diagnostics"][name] = str(error)

    def nifti():
        volume = load_native(slicer.util.loadLabelVolume, str(output / "final_labels.nii.gz"))
        native.grid(volume)
        return np.array_equal(load_native(slicer.util.arrayFromVolume, volume), labels)

    def segmentation():
        if not nrrd_embedded(output / "final.seg.nrrd"):
            return False
        node = load_native(slicer.util.loadSegmentation, str(output / "final.seg.nrrd"))
        return node is not None and np.array_equal(native.label_support(node), labels)

    def standalone():
        if not polydata_xml(output / "bundle_paths.vtp"):
            return False
        reader = vtk.vtkXMLPolyDataReader()
        reader.SetFileName(str(output / "bundle_paths.vtp"))
        if not native.model_equal(read_polydata(reader, vtk.calldata_type(vtk.VTK_STRING)), expected):
            return False
        node = load_native(slicer.util.loadNodeFromFile, str(output / "bundle_paths.vtp"), "ModelFile", {"coordinateSystem": 0})
        return node is not None and native.model_equal(node.GetPolyData(), expected, standalone=False)

    check("native_nifti", nifti)
    check("editable_seg_nrrd", segmentation)
    check("standalone_vtp", standalone)
    check("measurements_csv", lambda: csv_valid(read_csv(output / "measurements.csv", MEASUREMENTS), measurements, "measurements"))
    check("relations_csv", lambda: csv_valid(read_csv(output / "fiber_relations.csv", RELATIONS), relations, "relations"))
    check("qc_json", lambda: json_valid(load_json(output / "qc_report.json"), qc))
    check("provenance", lambda: provenance_valid(load_json(output / "provenance.json"), expected_hashes, software))
    if scores["provenance"]:
        result["method_text"] = method_text(load_json(output / "provenance.json")["methods"])

    def scene():
        return native.scene_equal(labels, gray)

    def model():
        return native.embedded_model_equal(expected)

    try:
        self_contained = archive_valid(output / "scene.mrb")
    except CANDIDATE_ERRORS as error:
        self_contained = False
        result["diagnostics"]["scene_archive"] = str(error)
    reopened = False
    if self_contained:
        slicer.mrmlScene.Clear(0)
        try:
            reopened = load_native(slicer.util.loadScene, str(output / "scene.mrb"))
        except CandidateDecodeError as error:
            result["diagnostics"]["native_scene"] = str(error)
    else:
        result["diagnostics"]["native_scene"] = result["diagnostics"].get(
            "scene_archive", "Invalid or non-self-contained scene archive")
    if reopened:
        check("native_scene", scene)
        check("embedded_model", model)
        check("embedded_tables", lambda: native.table_ok(TABLES[0], "measurements.csv", MEASUREMENTS) and
              native.table_ok(TABLES[1], "fiber_relations.csv", RELATIONS))
    else:
        for name in ("embedded_model", "embedded_tables"):
            result["diagnostics"][name] = "Scene could not be reopened"
    result["product_pass_before_methods_review"] = product_pass(scores, metrics)
    result["elapsed_seconds"] = time.monotonic() - started
    return result


if __name__ == "__main__":
    try:
        stage = Path(os.environ["VIF_VERIFY_STAGE"])
        scratch = Path(os.environ["VIF_VERIFY_SCRATCH"])
        native.cache(scratch / "slicer-temp")
        result = evaluate(Path("/home/user/workspace/output"), stage, scratch)
        write_json(scratch / "audit.json", result)
    except Exception:
        traceback.print_exc()
        slicer.app.exit(1)
    else:
        slicer.app.exit(0)
