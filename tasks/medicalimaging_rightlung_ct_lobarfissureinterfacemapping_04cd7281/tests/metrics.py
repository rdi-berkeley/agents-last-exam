"""Original-grid anatomical metrics and independently recomputed exports."""
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import math
import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree
from contract import CASE, COLUMNS, FILES, LABELS, TASK
from interface_geometry import axis_areas, interface_measurements, shared_faces, world_centers


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def dump(path, value):
    Path(path).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def labelmap(path, ct):
    image = nib.load(path)
    aligned = lambda affine: np.allclose(affine, ct.affine, atol=1e-4, rtol=0)
    if (not np.issubdtype(image.get_data_dtype(), np.integer) or image.shape != ct.shape or not aligned(image.affine)
            or image.header.get_xyzt_units()[0] != 'mm' or not image.header['sform_code']
            or not aligned(image.get_sform())
            or image.header['qform_code'] and not aligned(image.get_qform())):
        raise ValueError('Invalid labels, original-grid geometry or physical units')
    data = np.asarray(image.dataobj)
    if not np.isin(data, [0, *LABELS]).all():
        raise ValueError('Invalid label values')
    return data.astype(np.uint8,copy=False)


def geometry(labels, affine):
    results = {}
    for ident, name in LABELS.items():
        coords = np.argwhere(labels == ident)
        if not len(coords):
            results[name] = (None, None)
            continue
        center = nib.affines.apply_affine(affine, coords.mean(axis=0))
        superior = coords @ affine[2,:3]+affine[2,3]
        results[name] = (center, float(np.ptp(superior)))
    return results


def rows(labels,ct,values):
    geo=geometry(labels,ct.affine)
    voxel_ml=abs(float(np.linalg.det(ct.affine[:3,:3])))/1000
    result=[]
    for index,name in LABELS.items():
        samples=values[labels==index]
        center,span=geo[name]
        result.append((index,name,int(samples.size),samples.size*voxel_ml,
                       float(samples.mean(dtype=np.float64)) if samples.size else None,
                       span,*(center.tolist() if center is not None else (None,None,None))))
    return result




def measures(labels, ct, values):
    return rows(labels, ct, values)


def qc(labels, affine):
    total = np.count_nonzero(labels)
    return {
        "task_id": TASK,
        "case_id": CASE,
        "label_components_26": {name: int(ndimage.label(labels == ident, structure=np.ones((3, 3, 3)))[1])
                                 for ident, name in LABELS.items()},
        "lobar_voxel_fractions": {name: float(np.count_nonzero(labels == ident) / total) if total else None
                                  for ident, name in LABELS.items()},
        "interfaces": interface_measurements(shared_faces(labels), affine),
    }


def provenance(ct_path):
    return {"task_id": TASK, "case_id": CASE, "dataset_release": "TotalSegmentator small v2.0.1",
            "software": "3D Slicer", "software_version": "5.12.4",
            "ct_sha256": sha(ct_path), "spatial_transform": "identity"}


def export_reports(folder, labels, ct, values, ct_path, method):
    with (folder / "measurements.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        writer.writerows(measures(labels, ct, values))
    dump(folder / "qc_report.json", qc(labels, ct.affine))
    dump(folder / "provenance.json", {**provenance(ct_path), "method": method})


def strict_json(path):
    def no_duplicates(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate key in JSON report")
        return result
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=no_duplicates)


def equal_json(given, expected, path=()):
    if isinstance(expected, dict):
        return (isinstance(given, dict) and tuple(given) == tuple(expected)
                and all(equal_json(given[key], value, path+(key,)) for key,value in expected.items()))
    if isinstance(expected, list):
        return (isinstance(given, list) and len(given) == len(expected)
                and all(equal_json(actual, target, path) for actual, target in zip(given, expected)))
    if type(expected) is float:
        tolerance = 1e-6 if "lobar_voxel_fractions" in path else 0.05
        return (type(given) in {float, int} and (type(given) is int or math.isfinite(given))
                and expected - tolerance <= given <= expected + tolerance)
    if type(expected) is int:
        return type(given) in {int, float} and given == expected
    return type(given) is type(expected) and given == expected


def report_fields_equal(folder, labels, ct, values, ct_path):
    try:
        expected = measures(labels, ct, values)
        with (folder / "measurements.csv").open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            if tuple(next(reader,[])) != COLUMNS:
                return False
            given = [row for row in reader if row]
        if len(given) != len(expected):
            return False
        for current,target in zip(given,expected):
            if (len(current) != len(COLUMNS) or Decimal(current[0]) != target[0]
                    or current[1] != target[1] or Decimal(current[2]) != target[2]):
                return False
            for idx, (value,exp) in enumerate(zip(current[3:],target[3:]), 3):
                if exp is None:
                    if value != "":
                        return False
                else:
                    got = float(value)
                    tol = 0.001 if idx == 3 else 0.05
                    if not math.isfinite(got) or abs(got-exp) > tol:
                        return False
        return (equal_json(strict_json(folder / "qc_report.json"), qc(labels, ct.affine))
                and provenance_fields_valid(strict_json(folder / "provenance.json"), ct_path))
    except (ValueError, TypeError, UnicodeError, csv.Error, InvalidOperation):
        return False


def provenance_fields_valid(given, ct_path):
    known = provenance(ct_path)
    return (isinstance(given,dict) and tuple(given)==(*known,"method")
            and all(given[key]==value for key,value in known.items())
            and type(given["method"]) is str and len(given["method"].strip()) >= 8)


def dice(first, second):
    size = np.count_nonzero(first) + np.count_nonzero(second)
    return float(2*np.count_nonzero(first & second)/size) if size else 0.0


def anatomy(candidate, reference, affine):
    candidate_faces, reference_faces = shared_faces(candidate), shared_faces(reference)
    areas = axis_areas(affine)
    values = {"dice": {name: dice(candidate == code, reference == code) for code,name in LABELS.items()},
              "interfaces": {}}
    for name in candidate_faces:
        candidate_group, reference_group = candidate_faces[name], reference_faces[name]
        cc, cr = np.array([len(indices) for indices in candidate_group]), np.array([len(indices) for indices in reference_group])
        coords_c, coords_r = np.concatenate(world_centers(candidate_group, affine)), np.concatenate(world_centers(reference_group, affine))
        reference_area = float(cr @ areas)
        if not reference_area:
            raise ValueError("Missing reference interface")
        agreement, area_error = 0.0, None
        if cc.sum():
            weights_c, weights_r = np.repeat(areas, cc), np.repeat(areas, cr)
            dist_c = cKDTree(coords_r).query(coords_c)[0]
            dist_r = cKDTree(coords_c).query(coords_r)[0]
            matched = float(weights_c[dist_c <= 3.0].sum() + weights_r[dist_r <= 3.0].sum())
            agreement = matched / float(weights_c.sum() + weights_r.sum())
            area_error = float((np.abs(cc-cr) @ areas) / reference_area)
        values["interfaces"][name] = {
            "face_match_within_3mm": agreement, "orientation_area_l1_relative": area_error,
            "candidate_area_ijk_mm2": (cc*areas).astype(float).tolist(),
            "reference_area_ijk_mm2": (cr*areas).astype(float).tolist(),
            "candidate_face_count": int(cc.sum()),
        }
    return values

