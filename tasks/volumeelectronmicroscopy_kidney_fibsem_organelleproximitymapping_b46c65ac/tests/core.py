"""Public VEM-SEG-017 v2 data contract and deterministic morphometry."""
import csv
import gzip
import hashlib
import io
import json
import struct

import numpy as np
from scipy import ndimage

from errors import CandidateError, compressed_content, content_errors, require

TASK_ID = "VEM-SEG-017"
VERSION = "v2"
TITLE = "VolumeElectronMicroscopy_Kidney_FIBSEM_OrganelleProximityMapping"
DATASET = "jrc_mus-kidney"
CROP = "crop140"
VOXEL_NM = 8
PROXIMITY_NM = 24
MARGIN = 3
VOXEL_UM3 = (VOXEL_NM / 1000) ** 3
AFFINE_MM = np.diag([8e-6] * 3 + [1.0])
AFFINE_TOL_MM = 5e-10
FILES = ("scene.mrb", "final.seg.nrrd", "final_labels.nii.gz", "proximal_boundary.nii.gz",
         "measurements.csv", "qc_report.json", "provenance.json")
FIELDS = ("entity", "instance_id", "voxel_count", "volume_um3", "mean_stored_intensity",
          "centroid_x_nm", "centroid_y_nm", "centroid_z_nm", "face_contacts", "components_26",
          "eligible_boundary_count", "proximal_boundary_count", "proximal_fraction")
FACES = ("X-", "X+", "Y-", "Y+", "Z-", "Z+")
SIX = ndimage.generate_binary_structure(3, 1)
TWENTY_SIX = np.ones((3, 3, 3), dtype=bool)
VOLUME_NAME = "Kidney FIB-SEM"
TEMPLATE_NAME = "StartingTemplate"
FINAL_NAME = "MitochondriaAndER"
ER_NAME = "EndoplasmicReticulum"
PROX_NAME = "ProximalBoundary"
TABLE_NAME = "Measurements"
CONVENTION = "local RAS mm; source xyz axes; first voxel center at origin"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def load_json(path):
    def reject_constant(token):
        raise CandidateError("Invalid JSON number " + token)
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise CandidateError("Duplicate JSON key " + key)
            result[key] = value
        return result
    with content_errors(f'Invalid JSON in {path}', UnicodeDecodeError, json.JSONDecodeError):
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant,
                          object_pairs_hook=unique_pairs)


def read_csv(path):
    with content_errors(f'Invalid CSV in {path}', UnicodeDecodeError, csv.Error):
        with path.open(encoding='utf-8', newline='') as stream:
            reader = csv.DictReader(stream)
            rows = list(reader)
        return tuple(reader.fieldnames or ()), rows


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical_mito(labels):
    """Return compact IDs in order of first occupied z,y,x voxel."""
    ids, first = np.unique(labels.ravel(), return_index=True)
    order = ids[np.argsort(first)]
    order = order[order != 0]
    if order.size > 65534:
        raise ValueError("Too many nonzero mitochondrion IDs")
    lut = np.zeros(int(labels.max()) + 1, dtype=np.uint16)
    lut[order] = np.arange(1, len(order) + 1, dtype=np.uint16)
    return lut[labels]


def split_exchange(labels):
    return labels == 1, np.where(labels > 1, labels - 1, 0).astype(np.uint16)


def combine(er, mitochondria):
    if np.any(er & (mitochondria > 0)):
        raise ValueError("ER and mitochondrion masks overlap")
    return np.where(er, 1, np.where(mitochondria > 0, mitochondria + 1, 0)).astype(np.uint16)


def boundary(mask):
    return mask & ~ndimage.binary_erosion(mask, structure=SIX, border_value=0)


def proximity(er, mito):
    eligible = mito > 0
    boundary_any = np.zeros_like(eligible)
    for axis in range(3):
        boundary_any |= mito != np.roll(mito, 1, axis=axis)
        boundary_any |= mito != np.roll(mito, -1, axis=axis)
    eligible &= boundary_any
    for axis in range(3):
        np.swapaxes(eligible, axis, 0)[:MARGIN] = False
        np.swapaxes(eligible, axis, 0)[-MARGIN:] = False
    if er.any():
        distances = ndimage.distance_transform_edt(~er, sampling=(VOXEL_NM,) * 3)
        close = eligible & (distances <= PROXIMITY_NM)
    else:
        close = np.zeros_like(eligible)
    return np.where(eligible, mito, 0), np.where(close, mito, 0)


def measure_one(entity, n, mask, bounds, raw, eligible=None, proximal=None):
    voxels = np.argwhere(mask)
    count = len(voxels)
    center_zyx = (voxels.mean(axis=0) + [x.start for x in bounds]) * VOXEL_NM
    contacts = []
    for i, (axis, side) in enumerate((axis, side) for axis in (2, 1, 0) for side in (0, 1)):
        touches = bounds[axis].stop == raw.shape[axis] if side else bounds[axis].start == 0
        if touches:
            contacts.append(FACES[i])
    return {
        "entity": entity, "instance_id": "" if n is None else str(n),
        "voxel_count": str(count), "volume_um3": f"{count * VOXEL_UM3:.9f}",
        "mean_stored_intensity": f"{raw[bounds][mask].mean():.6f}",
        "centroid_x_nm": f"{center_zyx[2]:.3f}", "centroid_y_nm": f"{center_zyx[1]:.3f}",
        "centroid_z_nm": f"{center_zyx[0]:.3f}", "face_contacts": "|".join(contacts),
        "components_26": str(ndimage.label(mask, structure=TWENTY_SIX)[1]),
        "eligible_boundary_count": "" if eligible is None else str(eligible),
        "proximal_boundary_count": "" if proximal is None else str(proximal),
        "proximal_fraction": f"{proximal / eligible:.9f}" if eligible else "",
    }


def stats(labels, raw):
    from skimage.measure import label as connected_labels

    er, mito = split_exchange(labels)
    if not er.any() or not mito.any():
        raise ValueError("Both target families must be nonempty")
    eligible, proximal = proximity(er, mito)
    mito_n = int(mito.max())
    eligible_counts = np.bincount(eligible.ravel(), minlength=mito_n + 1)
    proximal_counts = np.bincount(proximal.ravel(), minlength=mito_n + 1)
    codes = labels.ravel()
    counts = np.bincount(codes, minlength=mito_n + 2)
    intensities = np.bincount(codes, weights=raw.ravel(), minlength=mito_n + 2)
    coordinates = np.indices(labels.shape)
    centers = [np.bincount(codes, weights=axis.ravel(), minlength=mito_n + 2)
               for axis in coordinates]
    components = connected_labels(labels, connectivity=3, background=0)
    _, component_first = np.unique(components, return_index=True)
    component_counts = np.bincount(codes[component_first], minlength=mito_n + 2)
    faces = [set(np.unique(np.take(labels, side, axis=axis)))
             for axis in (2, 1, 0) for side in (0, -1)]
    rows = []
    for code in range(1, mito_n + 2):
        count = int(counts[code])
        if not count:
            raise ValueError("Missing canonical foreground code")
        ordinal = code - 1
        eligible_count = int(eligible_counts[ordinal]) if ordinal else 0
        proximal_count = int(proximal_counts[ordinal]) if ordinal else 0
        rows.append({
            'entity': 'Mitochondrion' if ordinal else 'ER',
            'instance_id': str(ordinal) if ordinal else '',
            'voxel_count': str(count), 'volume_um3': f'{count * VOXEL_UM3:.9f}',
            'mean_stored_intensity': f'{intensities[code] / count:.6f}',
            'centroid_x_nm': f'{centers[2][code] / count * VOXEL_NM:.3f}',
            'centroid_y_nm': f'{centers[1][code] / count * VOXEL_NM:.3f}',
            'centroid_z_nm': f'{centers[0][code] / count * VOXEL_NM:.3f}',
            'face_contacts': '|'.join(face for face, codes_on_face in zip(FACES, faces) if code in codes_on_face),
            'components_26': str(int(component_counts[code])),
            'eligible_boundary_count': str(eligible_count) if ordinal else '',
            'proximal_boundary_count': str(proximal_count) if ordinal else '',
            'proximal_fraction': f'{proximal_count / eligible_count:.9f}' if eligible_count else '',
        })
    denom = int(np.count_nonzero(eligible))
    close = int(np.count_nonzero(proximal))
    qc = {
        "schema_version": 2, "voxel_spacing_nm_xyz": [VOXEL_NM] * 3, "roi_shape_xyz": list(labels.shape[::-1]),
        "er_voxel_count": int(er.sum()), "er_volume_um3": round(int(er.sum()) * VOXEL_UM3, 9),
        "er_components_26": int(rows[0]["components_26"]),
        "mitochondrial_instance_count": mito_n, "mitochondrial_voxel_count": int(np.count_nonzero(mito)),
        "truncated_mito_count": sum(bool(row["face_contacts"]) for row in rows[1:]),
        "eligible_boundary_total": denom, "proximal_boundary_total": close,
        "proximity_fraction_micro": round(close / denom, 9) if denom else None,
        "proximity_threshold_nm": PROXIMITY_NM, "crop_margin_voxels": MARGIN,
    }
    return rows, qc, proximal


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
    import nibabel as nib

    with compressed_content(f'Invalid gzip in {path}', gzip.BadGzipFile, EOFError):
        with gzip.open(path, "rb") as stream:
            data = stream.read(352)
    require(len(data) == 352, 'Truncated NIfTI header')
    require(struct.unpack_from("<i", data)[0] == 348 and data[344:348] == b"n+1\0", "Expected little-endian NIfTI-1")
    dimensions = struct.unpack_from("<8h", data, 40)
    require(dimensions[0] == 3 and dimensions[1:4][::-1] == tuple(shape), "Wrong native shape")
    require(struct.unpack_from("<2h", data, 70) == (512, 16), "Expected uint16")
    require(data[123] & 7 == 2, "Expected millimeters")
    offset, slope, intercept = struct.unpack_from("<3f", data, 108)
    require(np.isfinite(offset) and offset >= 352 and offset == int(offset)
            and slope in (0, 1) and intercept == 0, "Invalid scaling or offset")
    require(all(code > 0 for code in struct.unpack_from("<2h", data, 252)), "Enable both qform and sform")
    spacing = struct.unpack_from('<4f', data, 76)
    quaternion = np.array(struct.unpack_from('<3f', data, 256))
    require(spacing[0] in (-1, 1) and all(np.isfinite(value) and value > 0 for value in spacing[1:]),
            'Invalid qform spacing')
    require(np.isfinite(quaternion).all() and np.dot(quaternion, quaternion) <= 1 + 3 * np.finfo(np.float32).eps,
            'Invalid qform quaternion')
    header = nib.Nifti1Header(binaryblock=data[:348], check=False)
    require(np.allclose(header.get_sform(), AFFINE_MM, atol=AFFINE_TOL_MM, rtol=0), "Wrong sform")
    require(np.allclose(header.get_qform(), AFFINE_MM, atol=AFFINE_TOL_MM, rtol=0), "Wrong qform")
    with compressed_content(f'Invalid gzip in {path}', gzip.BadGzipFile, EOFError):
        with gzip.open(path, 'rb') as stream:
            remaining = int(offset)
            while remaining:
                chunk = stream.read(min(remaining, 1048576))
                require(chunk, 'Truncated NIfTI header or extension')
                remaining -= len(chunk)
            expected_bytes = 2 * int(np.prod(shape))
            payload = stream.read(expected_bytes + 1)
            require(len(payload) == expected_bytes, 'Incorrect payload length')
    return np.frombuffer(payload, dtype='<u2').reshape(tuple(shape))


def provenance_valid(data, hashes):
    keys = ["schema_version", "task_id", "revision", "dataset", "crop", "software", "input_sha256",
            "methods", "resampling", "coordinate_convention"]
    if not isinstance(data, dict):
        return False
    sw = data.get("software")
    return (
        list(data) == keys and type(data["schema_version"]) is int and data["schema_version"] == 2 and data["task_id"] == TASK_ID
        and data["revision"] == VERSION and data["dataset"] in (DATASET, f"CellMap 2024 {DATASET}")
        and data["crop"] == CROP and data["input_sha256"] == hashes
        and isinstance(sw, dict) and set(sw) == {"name", "version", "revision", "python"}
        and sw["name"] == "3D Slicer" and sw["version"] == "5.12.4" and sw["revision"] in ("34645", "4e21c19")
        and sw["python"] == "3.12.10"
        and isinstance(data["methods"], list) and bool(data["methods"])
        and all(isinstance(x, str) and x.strip() for x in data["methods"])
        and data["resampling"] == "none" and data["coordinate_convention"] == CONVENTION
    )

