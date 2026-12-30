import csv
import json
import stat
from pathlib import Path, PurePosixPath
import xml.etree.ElementTree as ET
import zipfile
import zlib

import numpy as np
from vif_core import (
    FINAL_FILES, TASK_ID, REVISION, CASE, CONVENTION, TOL_MM, sha256,
)
from method_review import method_text
from containers import embedded_nrrd as nrrd_embedded

WEIGHTS = {
    "foreground": 15, "instance_identity": 20, "principal_path": 15,
    "coaligned_edges": 5, "near_pair_support": 5, "parallel_pair_support": 5,
    "local_neighbor_angle": 6, "local_neighbor_gap": 4,
    "native_scene": 5, "editable_seg_nrrd": 3, "native_nifti": 3,
    "standalone_vtp": 3, "embedded_model": 2, "measurements_csv": 2,
    "relations_csv": 2, "embedded_tables": 2, "qc_json": 2, "provenance": 1,
}


def inventory(directory):
    directory = Path(directory)
    result = {"valid": False, "entries": [], "errors": []}
    if not directory.exists():
        result["errors"].append("Output directory absent")
        return result
    if directory.is_symlink() or not directory.is_dir():
        result["errors"].append("Output directory is not a regular directory")
        return result
    entries = sorted(directory.iterdir())
    if {entry.name for entry in entries} != set(FINAL_FILES):
        result["errors"].append("Expected exactly the eight named files")
    for entry in entries:
        info = entry.lstat()
        regular = stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        record = {"name": entry.name, "type": "regular" if regular else "nonregular", "size": info.st_size}
        if regular and entry.name in FINAL_FILES:
            record["sha256"] = sha256(entry)
        if not regular or info.st_size == 0:
            result["errors"].append("Nonregular or empty entry: " + entry.name)
        result["entries"].append(record)
    result["valid"] = not result["errors"]
    return result


def zip_content(operation):
    try:
        return operation()
    except (zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError) as error:
        raise ValueError(f"Corrupt MRB ZIP content ({type(error).__name__}): {error}") from error


def archive_valid(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(name.casefold() for name in names)) != len(names):
            return False
        for item in archive.infolist():
            name = item.filename
            if item.flag_bits & 1:
                raise ValueError("Encrypted MRB member: " + name)
            if ("\\" in name or ":" in name or name.startswith("/") or
                    ".." in PurePosixPath(name).parts or stat.S_ISLNK(item.external_attr >> 16)):
                return False
        corrupt_member = zip_content(archive.testzip)
        if corrupt_member is not None:
            raise ValueError("Corrupt MRB ZIP member checksum: " + corrupt_member)
        scenes = [name for name in names if name.lower().endswith(".mrml")]
        if len(scenes) != 1:
            return False
        scene = PurePosixPath(scenes[0])
        for element in ET.fromstring(zip_content(lambda: archive.read(str(scene)))).iter():
            for key, value in element.attrib.items():
                if not value or not key.lower().startswith(("filename", "uri")):
                    continue
                storage = PurePosixPath(value)
                if (storage.is_absolute() or "\\" in value or ":" in value or
                        ".." in storage.parts or str(scene.parent / storage) not in names):
                    return False
    return True


def csv_valid(actual, expected, kind):
    if len(actual) != len(expected):
        return False
    numeric = ({3: (1e-24, 1e-6), 4: (1e-5, 0), 5: (1e-5, 0),
                8: (1e-5, 0), 9: (1e-5, 0), 10: (1e-7, 0), 11: (1e-7, 0)}
               if kind == "measurements" else {2: (1e-5, 0), 3: (1e-5, 0), 4: (1e-5, 0)})
    for actual_row, expected_row in zip(actual, expected):
        if len(actual_row) != len(expected_row):
            return False
        for column, (found, wanted) in enumerate(zip(actual_row, expected_row)):
            if column in numeric and wanted != "":
                absolute, relative = numeric[column]
                try:
                    value = float(found)
                except (ValueError, TypeError):
                    return False
                if not np.isfinite(value) or not np.isclose(value, float(wanted), rtol=relative, atol=absolute):
                    return False
            elif found != str(wanted):
                return False
    return True


def json_valid(actual, expected, key=""):
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and tuple(actual) == tuple(expected) and
                all(json_valid(actual[name], value, name) for name, value in expected.items()))
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected) and
                all(json_valid(found, wanted, key) for found, wanted in zip(actual, expected)))
    if isinstance(expected, bool) or expected is None or isinstance(expected, (int, str)):
        return type(actual) is type(expected) and actual == expected
    if isinstance(expected, float):
        tolerance = TOL_MM if key == "ras_from_ijk_mm" else 1e-7
        return (isinstance(actual, (float, int)) and not isinstance(actual, bool) and
                np.isfinite(actual) and abs(actual - expected) <= tolerance)
    return False


def provenance_valid(obj, hashes, software):
    fields = ("schema_version", "task_id", "revision", "case", "software", "input_sha256",
              "methods", "coordinate_convention", "resampling")
    if not isinstance(obj, dict) or tuple(obj) != fields:
        return False
    methods = obj["methods"]
    return (type(obj["schema_version"]) is int and obj["schema_version"] == 1 and
            obj["task_id"] == TASK_ID and obj["revision"] == REVISION and obj["case"] == CASE and
            json_valid(obj["software"], software) and obj["input_sha256"] == hashes and
            obj["resampling"] == "none" and obj["coordinate_convention"] == CONVENTION and
            isinstance(methods, list) and bool(methods) and
            all(isinstance(method, str) and method.strip() for method in methods) and
            bool(method_text(methods)))


def product_pass(scores, metrics):
    delivery = sum(scores[name] * weight for name, weight in WEIGHTS.items()
                   if name not in tuple(WEIGHTS)[:8])
    return bool(sum(scores[name] * weight for name, weight in WEIGHTS.items()) >= 90 and
                delivery == 25 and metrics["foreground_dice"] >= .85 and
                metrics["instance_dice"] >= .80 and metrics["path_coverage_f1"] >= .90)
