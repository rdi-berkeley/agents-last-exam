"""VEM-SEG-022 public single-section fibre geometry and morphometry contract."""
import csv
import gzip
import hashlib
import io
import json
import struct

import numpy as np
from scipy import ndimage

TASK_ID = "VEM-SEG-022"
VERSION = "v2"
TITLE = "ElectronMicroscopy_OpticNerve_TEM_NestedFiberGRatioAudit"
PIXEL_NM = 8.6
NOMINAL_Z_MM = 0.001
SPACING_MM = (PIXEL_NM / 1e6, PIXEL_NM / 1e6, NOMINAL_Z_MM)
PIXEL_UM2 = (PIXEL_NM / 1000) ** 2
AFFINE_MM = np.diag([*SPACING_MM, 1.0])
AFFINE_TOL_MM = 5e-10
FILES = ("scene.mrb", "final.seg.nrrd", "final_labels.nii.gz",
         "measurements.csv", "fiber_sector_audit.csv", "qc_report.json", "provenance.json")
FIELDS = ("fiber_id", "axon_pixels", "inner_tongue_pixels", "myelin_pixels", "axon_area_um2",
          "inner_tongue_area_um2", "inner_cylinder_area_um2", "myelin_area_um2", "fiber_area_um2",
          "axon_g_ratio", "inner_cylinder_g_ratio", "equivalent_myelin_thickness_um",
          "mean_axon_intensity", "mean_inner_tongue_intensity", "mean_myelin_intensity", "guard_touching")
ROLES = ("Axon", "InnerTongue", "Myelin")
VOLUME_NAME = "Optic Nerve TEM"
TEMPLATE_NAME = "StartingTemplate"
FINAL_NAME = "MyelinatedFibers"
TABLE_NAME = "Measurements"
DETAIL_NAME = "FiberSectorAudit"
DETAIL_FILE = "fiber_sector_audit.csv"
DETAIL_FIELDS = ("fiber_id", "sector_deg", "axon_pixels", "inner_tongue_pixels", "myelin_pixels", "inner_cylinder_g_ratio")
CONVENTION = "local RAS mm; source xy axes; singleton z nominal; first pixel center at origin"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def load_json(path):
    def reject_constant(token):
        raise ValueError("Invalid JSON number " + token)
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fiber_ids(labels):
    return (labels.astype(np.int32) + 2) // 3


def role_codes(labels):
    roles = np.zeros(labels.shape, dtype=np.uint8)
    valid = labels > 0
    roles[valid] = (labels[valid] - 1) % 3 + 1
    return roles


def segment_name(code):
    return f"F{(code + 2) // 3:04d}_{ROLES[(code - 1) % 3]}"


def validate_labels(labels):
    if labels.ndim != 3 or labels.shape[0] != 1 or not np.issubdtype(labels.dtype, np.integer):
        raise ValueError("Expected one-section integer label array in z,y,x order")
    if labels.min() < 0 or labels.max() > 65535:
        raise ValueError("Invalid label code")
    ids = fiber_ids(labels)
    values, first = np.unique(ids, return_index=True)
    positive = values > 0
    values, first = values[positive], first[positive]
    if not len(values) or not np.array_equal(values[np.argsort(first)], np.arange(1, len(values) + 1)):
        raise ValueError("Use contiguous fibre IDs in first occupied pixel order")
    present = set(np.unique(labels).tolist())
    if any(3 * n - 2 not in present or 3 * n not in present for n in values):
        raise ValueError("Each fibre needs both axon and myelin")


def fiber_records(labels, guard, raw=None):
    ids = fiber_ids(labels)
    records = []
    for n, spans in enumerate(ndimage.find_objects(ids), 1):
        region = labels[spans]
        masks = [region == 3 * n - 2 + role for role in range(3)]
        counts = [int(mask.sum()) for mask in masks]
        areas = [count * PIXEL_UM2 for count in counts]
        axon, tongue, myelin = areas
        total = axon + tongue + myelin
        inner = axon + tongue
        g_axon = float(np.sqrt(axon / total))
        g_inner = float(np.sqrt(inner / total))
        thickness = float(np.sqrt(total / np.pi) - np.sqrt(inner / np.pi))
        boundary = any(spans[dim].start < guard or spans[dim].stop > labels.shape[dim] - guard for dim in (1, 2))
        row = {"n": n, "counts": counts, "areas": areas, "total": total, "inner": inner,
               "g_axon": g_axon, "g_inner": g_inner, "thickness": thickness, "guard": boundary}
        if raw is not None:
            row["means"] = [float(raw[spans][mask].mean()) if count else None
                            for mask, count in zip(masks, counts)]
        records.append(row)
    return records


def stats(labels, raw, guard):
    validate_labels(labels)
    records = fiber_records(labels, guard, raw)
    rows = []
    for r in records:
        axon, tongue, myelin = r["areas"]
        a, t, m = r["counts"]
        av, tv, mv = r["means"]
        rows.append(dict(zip(FIELDS, [
            f'F{r["n"]:04d}', str(a), str(t), str(m), f"{axon:.9f}", f"{tongue:.9f}",
            f'{r["inner"]:.9f}', f"{myelin:.9f}", f'{r["total"]:.9f}', f'{r["g_axon"]:.9f}',
            f'{r["g_inner"]:.9f}', f'{r["thickness"]:.9f}', f"{av:.6f}",
            "" if tv is None else f"{tv:.6f}", f"{mv:.6f}", str(int(r["guard"])),
        ])))
    medians = [round(float(np.median([r[key] for r in records])), 9)
               for key in ("g_axon", "g_inner", "thickness")]
    total_pixels = [sum(r["counts"][i] for r in records) for i in range(3)]
    qc = {"schema_version": 1, "roi_shape_xyz": list(labels.shape[::-1]),
          "pixel_size_nm_xy": [PIXEL_NM, PIXEL_NM], "guard_pixels": guard, "fiber_count": len(records),
          "guard_touching_fiber_count": sum(r["guard"] for r in records),
          "missing_inner_tongue_count": sum(r["counts"][1] == 0 for r in records),
          "median_axon_g_ratio": medians[0], "median_inner_cylinder_g_ratio": medians[1],
          "median_equivalent_myelin_thickness_um": medians[2], "total_axon_pixels": total_pixels[0],
          "total_inner_tongue_pixels": total_pixels[1], "total_myelin_pixels": total_pixels[2]}
    return rows, qc


def sector_counts(labels, n, spans=None):
    region = labels if spans is None else labels[spans]
    mask = (region.astype(np.int32) + 2) // 3 == n
    _, y, x = np.nonzero(mask)
    roles = (region[mask] - 1) % 3
    axon = roles == 0
    angle = np.mod(np.degrees(np.arctan2(y - y[axon].mean(), x - x[axon].mean())), 360)
    sector = np.floor(angle / 30 + 1e-10).astype(int) % 12
    return np.bincount(sector * 3 + roles, minlength=36).reshape(12, 3)


def detail_rows(labels):
    rows = []
    for n, spans in enumerate(ndimage.find_objects(fiber_ids(labels)), 1):
        for sector, counts in enumerate(sector_counts(labels, n, spans)):
            axon, tongue, myelin = map(int, counts)
            total = axon + tongue + myelin
            ratio = f"{np.sqrt((axon + tongue) / total):.9f}" if total else ""
            rows.append(dict(zip(DETAIL_FIELDS, map(str, (f"F{n:04d}", sector * 30, axon, tongue, myelin, ratio)))))
    return rows


def csv_bytes(rows, fields=FIELDS):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def write_scalar_nrrd(path, array):
    shape = " ".join(map(str, array.shape[::-1]))
    header = f"""NRRD0005
type: unsigned char
dimension: 3
space: right-anterior-superior
sizes: {shape}
space directions: ({SPACING_MM[0]:.9f},0,0) (0,{SPACING_MM[1]:.9f},0) (0,0,{SPACING_MM[2]:.9f})
kinds: domain domain domain
encoding: gzip
space units: "mm" "mm" "mm"
space origin: (0,0,0)

"""
    path.write_bytes(header.encode("ascii") + gzip.compress(array.tobytes(), mtime=0))


def write_labels_nii(path, labels):
    header = bytearray(352)
    struct.pack_into("<i", header, 0, 348)
    struct.pack_into("<8h", header, 40, 3, *labels.shape[::-1], 1, 1, 1, 1)
    struct.pack_into("<2h", header, 70, 512, 16)
    struct.pack_into("<8f", header, 76, 1, *SPACING_MM, 0, 0, 0, 0)
    struct.pack_into("<3f", header, 108, 352, 1, 0)
    header[123] = 2
    struct.pack_into("<2h", header, 252, 1, 1)
    struct.pack_into("<12f", header, 280, *AFFINE_MM[:3].ravel())
    header[344:348] = b"n+1\0"
    path.write_bytes(gzip.compress(bytes(header) + labels.astype("<u2", copy=False).tobytes(), mtime=0))


def read_labels_nii(path, shape):
    max_bytes = 1048576 + 2 * int(np.prod(shape))
    with gzip.open(path, "rb") as stream:
        data = stream.read(max_bytes + 1)
    assert len(data) <= max_bytes, "Uncompressed volume exceeds legal bounds"
    assert struct.unpack_from("<i", data)[0] == 348 and data[344:348] == b"n+1\0", "Expected little-endian NIfTI-1"
    ndim, x, y, z, *_ = struct.unpack_from("<8h", data, 40)
    assert ndim == 3 and (z, y, x) == tuple(shape), "Wrong native shape"
    assert struct.unpack_from("<2h", data, 70) == (512, 16), "Expected uint16"
    assert data[123] & 7 == 2, "Expected millimeters"
    offset, slope, intercept = struct.unpack_from("<3f", data, 108)
    assert offset >= 352 and offset == int(offset) and slope in (0, 1) and intercept == 0, "Invalid scaling or offset"
    assert len(data) == int(offset) + 2 * int(np.prod(shape)), "Incorrect payload length"
    assert all(v > 0 for v in struct.unpack_from("<2h", data, 252)), "Enable both qform and sform"
    sform = np.array(struct.unpack_from("<12f", data, 280)).reshape(3, 4)
    assert np.allclose(sform, AFFINE_MM[:3], atol=AFFINE_TOL_MM, rtol=0), "Wrong sform"
    assert np.allclose(struct.unpack_from("<4f", data, 76), [1, *SPACING_MM],
                       atol=AFFINE_TOL_MM, rtol=0), "Wrong qform spacing"
    assert np.allclose(struct.unpack_from("<6f", data, 256), np.zeros(6),
                       atol=AFFINE_TOL_MM, rtol=0), "Wrong qform rotation/offset"
    return np.frombuffer(data, dtype="<u2", offset=int(offset)).reshape(tuple(shape))


def provenance_valid(data, hashes, dataset, crop):
    keys = {"schema_version", "task_id", "revision", "dataset", "crop", "software", "input_sha256",
            "methods", "resampling", "coordinate_convention"}
    sw = data.get("software")
    return (
        set(data) == keys and data["schema_version"] == 1 and data["task_id"] == TASK_ID
        and data["revision"] == VERSION and data["dataset"] == dataset
        and data["crop"] == crop and data["input_sha256"] == hashes
        and isinstance(sw, dict) and set(sw) == {"name", "version", "revision", "python"}
        and sw["name"] == "3D Slicer" and sw["version"] == "5.12.4" and sw["revision"] in ("34645", "4e21c19")
        and sw["python"] == "3.12.10"
        and isinstance(data["methods"], list) and bool(data["methods"])
        and all(isinstance(x, str) and x.strip() for x in data["methods"])
        and data["resampling"] == "none" and data["coordinate_convention"] == CONVENTION
    )
