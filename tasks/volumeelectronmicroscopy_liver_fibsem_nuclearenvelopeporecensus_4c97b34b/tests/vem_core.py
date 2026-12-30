"""VEM-SEG-018 public contract and deterministic nuclear-pore census."""
import csv
import gzip
import hashlib
import io
import json
import struct

import numpy as np
from scipy import ndimage

TASK_ID = "VEM-SEG-018"
VERSION = "v1"
TITLE = "VolumeElectronMicroscopy_Liver_FIBSEM_NuclearEnvelopePoreCensus"
DATASET = "jrc_mus-liver-zon-2"
VOXEL_NM = 8
MARGIN = 3
VOXEL_UM3 = (VOXEL_NM / 1000) ** 3
AFFINE_MM = np.diag([8e-6] * 3 + [1.0])
AFFINE_TOL_MM = 5e-10
FILES = ("scene.mrb", "final.seg.nrrd", "final_labels.nii.gz", "pore_centers.mrk.json",
         "measurements.csv", "qc_report.json", "provenance.json")
FIELDS = ("entity", "instance_id", "voxel_count", "volume_um3", "mean_stored_intensity",
          "centroid_x_nm", "centroid_y_nm", "centroid_z_nm", "face_contacts", "components_26",
          "census_status", "x_sector")
FACES = ("X-", "X+", "Y-", "Y+", "Z-", "Z+")
SIX = ndimage.generate_binary_structure(3, 1)
TWENTY_SIX = np.ones((3, 3, 3), dtype=bool)
VOLUME_NAME = "Liver FIB-SEM"
TEMPLATE_NAME = "StartingTemplate"
FINAL_NAME = "EnvelopeAndPores"
ENVELOPE_NAME = "NuclearEnvelope"
MARKUPS_NAME = "PoreCenters"
TABLE_NAME = "Measurements"
CONVENTION = "local RAS mm; source xyz axes; first voxel center at origin"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def load_json(path):
    def reject_constant(token):
        raise ValueError("Invalid JSON number " + token)
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical_pores(labels):
    """Return compact IDs in order of first occupied z,y,x voxel."""
    ids, first = np.unique(labels.ravel(), return_index=True)
    order = ids[np.argsort(first)]
    order = order[order != 0]
    if order.size > 65534:
        raise ValueError("Too many nonzero pore IDs")
    lut = np.zeros(int(labels.max()) + 1, dtype=np.uint16)
    lut[order] = np.arange(1, len(order) + 1, dtype=np.uint16)
    return lut[labels]


def split_exchange(labels):
    return labels == 1, np.where(labels > 1, labels - 1, 0).astype(np.uint16)


def combine(envelope, pores):
    if np.any(envelope & (pores > 0)):
        raise ValueError("Envelope and pores overlap")
    return np.where(envelope, 1, np.where(pores > 0, pores + 1, 0)).astype(np.uint16)


def boundary(mask):
    return mask & ~ndimage.binary_erosion(mask, structure=SIX, border_value=0)


def census_membership(bounds, shape, center_x_index):
    inside = all(span.start >= MARGIN and span.stop <= size - MARGIN for span, size in zip(bounds, shape))
    status = "included" if inside else "edge_censored"
    sector = "XLow" if center_x_index < (shape[2] - 1) / 2 else "XHigh"
    return status, sector


def record_one(entity, n, mask, bounds, raw):
    occupied = np.argwhere(mask)
    count = len(occupied)
    index = occupied.mean(axis=0) + [span.start for span in bounds]
    center_zyx_nm = index * VOXEL_NM
    contacts = []
    for i, (axis, side) in enumerate((axis, side) for axis in (2, 1, 0) for side in (0, 1)):
        touches = bounds[axis].stop == raw.shape[axis] if side else bounds[axis].start == 0
        if touches:
            contacts.append(FACES[i])
    status, sector = ("", "") if n is None else census_membership(bounds, raw.shape, index[2])
    return {
        "entity": entity, "instance_id": "" if n is None else str(n),
        "voxel_count": str(count), "volume_um3": f"{count * VOXEL_UM3:.9f}",
        "mean_stored_intensity": f"{raw[bounds][mask].mean():.6f}",
        "centroid_x_nm": f"{center_zyx_nm[2]:.3f}", "centroid_y_nm": f"{center_zyx_nm[1]:.3f}",
        "centroid_z_nm": f"{center_zyx_nm[0]:.3f}", "face_contacts": "|".join(contacts),
        "components_26": str(ndimage.label(mask, structure=TWENTY_SIX)[1]),
        "census_status": status, "x_sector": sector,
    }, center_zyx_nm[::-1].tolist()


def area_faces(union):
    inner = union[MARGIN:-MARGIN, MARGIN:-MARGIN, MARGIN:-MARGIN]
    return sum(int(np.count_nonzero(np.diff(inner, axis=axis))) for axis in range(3))


def stats(labels, raw):
    envelope, pores = split_exchange(labels)
    if not envelope.any() or not pores.any():
        raise ValueError("Both target families must be nonempty")
    b = ndimage.find_objects(envelope, max_label=1)[0]
    rows = [record_one("NuclearEnvelope", None, envelope[b], b, raw)[0]]
    marks = []
    included = 0
    xlow = 0
    for n, bounds in enumerate(ndimage.find_objects(pores), 1):
        if bounds is None:
            raise ValueError("Missing canonical pore ID")
        row, xyz_nm = record_one("NuclearPore", n, pores[bounds] == n, bounds, raw)
        rows.append(row)
        marks.append({"label": f"P{n:04d}", "description": row["census_status"] + "|" + row["x_sector"],
                      "xyz_mm": [float(value) / 1e6 for value in xyz_nm]})
        if row["census_status"] == "included":
            included += 1
            xlow += int(row["x_sector"] == "XLow")
    faces = area_faces(labels > 0)
    area = 0.5 * faces * (VOXEL_NM / 1000) ** 2
    qc = {
        "schema_version": 1, "voxel_spacing_nm_xyz": [VOXEL_NM] * 3, "roi_shape_xyz": list(labels.shape[::-1]),
        "envelope_voxel_count": int(envelope.sum()), "envelope_components_26": int(rows[0]["components_26"]),
        "observed_pore_count": len(marks), "included_pore_count": included,
        "edge_censored_pore_count": len(marks) - included, "included_xlow_count": xlow, "included_xhigh_count": included - xlow,
        "area_face_count": faces, "envelope_patch_area_um2": round(area, 9),
        "pore_density_per_um2": round(included / area, 6) if area else None, "crop_margin_voxels": MARGIN,
    }
    return rows, qc, marks


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, FIELDS, lineterminator="\n")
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
space directions: (0.000008,0,0) (0,0.000008,0) (0,0,0.000008)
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
    spacing = VOXEL_NM / 1e6
    struct.pack_into("<8f", header, 76, 1, spacing, spacing, spacing, 0, 0, 0, 0)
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
    assert np.allclose(struct.unpack_from("<4f", data, 76), [1, *([8e-6] * 3)],
                       atol=AFFINE_TOL_MM, rtol=0), "Wrong qform spacing"
    assert np.allclose(struct.unpack_from("<6f", data, 256), np.zeros(6),
                       atol=AFFINE_TOL_MM, rtol=0), "Wrong qform rotation/offset"
    return np.frombuffer(data, dtype="<u2", offset=int(offset)).reshape(tuple(shape))


def provenance_valid(data, hashes, crop):
    keys = {"schema_version", "task_id", "revision", "dataset", "crop", "software", "input_sha256",
            "methods", "resampling", "coordinate_convention"}
    sw = data.get("software")
    return (
        set(data) == keys and data["schema_version"] == 1 and data["task_id"] == TASK_ID
        and data["revision"] == VERSION and data["dataset"] in (DATASET, f"CellMap 2024 {DATASET}")
        and data["crop"] == crop and data["input_sha256"] == hashes
        and isinstance(sw, dict) and set(sw) == {"name", "version", "revision", "python"}
        and sw["name"] == "3D Slicer" and sw["version"] == "5.12.4" and sw["revision"] in ("34645", "4e21c19")
        and sw["python"] == "3.12.10"
        and isinstance(data["methods"], list) and bool(data["methods"])
        and all(isinstance(x, str) and x.strip() for x in data["methods"])
        and data["resampling"] == "none" and data["coordinate_convention"] == CONVENTION
    )

