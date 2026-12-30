"""Public candidate measurements for the VEM-SEG-025 native-grid contract."""
import csv
import gzip
import hashlib
import io
import json
import struct

import numpy as np
from scipy import ndimage

TASK_ID = "VEM-SEG-025"
VERSION = "v1"
TITLE = "VolumeElectronMicroscopy_EndoplasmicReticulumExitSite_FIBSEM_LumenContinuityAudit"
SHAPE_ZYX = (100, 200, 200)
SPACING_NM_XYZ = np.array([4.0, 4.0, 5.24])
VOXEL_UM3 = float(np.prod(SPACING_NM_XYZ / 1000))
AFFINE_MM = np.diag([*(SPACING_NM_XYZ / 1e6), 1.0])
AFFINE_TOL_MM = 5e-10
MIN_COMPONENT_VOXELS = 125
FACES = ndimage.generate_binary_structure(3, 1)
FILES = ("scene.mrb", "final.seg.nrrd", "final_labels.nii.gz", "measurements.csv", "qc_report.json",
         "provenance.json", "continuity_audit.csv", "opening_faces.csv")
INPUT_FILES = ("em_crop.nrrd", "parent_er_lumen.nrrd", "start.mrb")
FIELDS = ("segment", "label", "voxel_count", "volume_um3", "mean_stored_intensity", "components_6")
AUDIT_FIELDS = ("eres_id", "lumen_voxels", "volume_um3", "touches_crop_face", "opening_status",
                "parent_count", "patch_count", "shared_faces", "opening_area_nm2")
OPENING_FIELDS = ("eres_id", "parent_id", "patch_id", "z", "y", "x", "normal_axis", "normal_sign", "area_nm2")
CLASSES = ((1, "ExitSiteLumen"), (2, "ExitSiteMembrane"))
VOLUME_NAME = "Cell FIB-SEM"
DOMAIN_NAME = "ParentERLumen"
TEMPLATE_NAME = "StartingTemplate"
FINAL_NAME = "ExitSiteCompartments"
TABLE_NAME = "Measurements"
AUDIT_NAME = "ContinuityAudit"
OPENING_NAME = "OpeningFaces"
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



def validate_labels(labels, parent, error_type=ValueError):
    if labels.shape != SHAPE_ZYX or parent.shape != SHAPE_ZYX or not np.issubdtype(labels.dtype, np.integer):
        raise error_type("Expected the native z,y,x grid and integer labels")
    if labels.min() < 0 or labels.max() > 2:
        raise error_type("Allowed labels are 0 background, 1 exit-site lumen, 2 exit-site membrane")
    if np.any(labels[parent.astype(bool)] != 0):
        raise error_type("Exit-site labels must not overwrite the fixed ER lumen")


def retained_components(mask):
    all_cc, count = ndimage.label(mask, structure=FACES)
    counts = np.bincount(all_cc[mask], minlength=count + 1)
    keep = np.flatnonzero(counts >= MIN_COMPONENT_VOXELS)
    remap = np.zeros(count + 1, dtype=np.int32)
    remap[keep] = np.arange(1, keep.size + 1)
    return remap[all_cc], counts[keep], count


def boundary_ids(cc):
    found = set()
    for axis in range(3):
        for edge in (0, -1):
            found.update(np.unique(np.take(cc, edge, axis=axis)).tolist())
    found.discard(0)
    return found


def shared_face_records(exit_cc, er_cc):
    """Emit a component, parent, oriented face for every shared lumen face."""
    records = []
    for axis in range(3):
        low = [slice(None)] * 3
        high = low.copy()
        low[axis] = slice(None, -1)
        high[axis] = slice(1, None)
        low, high = tuple(low), tuple(high)
        for e, p, sign in ((low, high, 1), (high, low, -1)):
            match = (exit_cc[e] > 0) & (er_cc[p] > 0)
            for coord, child, parent in zip(np.argwhere(match), exit_cc[e][match], er_cc[p][match]):
                if sign < 0:
                    coord[axis] += 1
                records.append((int(child), int(parent), *map(int, coord), axis, sign))
    return sorted(records)


def face_edges(face):
    """Integer corner grid; index v encloses the interval [v,v+1]."""
    z, y, x, axis, sign = face
    corner = np.array([z, y, x])
    corner[axis] += int(sign > 0)
    a, b = np.eye(3, dtype=int)[[i for i in range(3) if i != axis]]
    origin, aa, bb, cc = map(tuple, (corner, corner + a, corner + b, corner + a + b))
    return [(origin, aa), (origin, bb), (aa, cc), (bb, cc)]


def patches(faces):
    """Faces in the same child/parent pair form a patch when they share lattice edges."""
    roots = list(range(len(faces)))

    def root(i):
        while roots[i] != i:
            roots[i] = roots[roots[i]]
            i = roots[i]
        return i

    owners = {}
    for i, face in enumerate(faces):
        for edge in face_edges(face[2:]):
            key = (*face[:2], *edge)
            prior = owners.setdefault(key, i)
            ri, rj = root(i), root(prior)
            roots[max(ri, rj)] = min(ri, rj)
    groups = {}
    for i, face in enumerate(faces):
        groups.setdefault(root(i), []).append(face)
    return list(groups.values())


def topology(labels, parent):
    exit_cc, sizes, total_lumen = retained_components(labels == 1)
    er_cc, total_parent = ndimage.label(parent, structure=FACES)
    edges = boundary_ids(exit_cc)
    all_faces = shared_face_records(exit_cc, er_cc)
    area_by_axis = np.prod(SPACING_NM_XYZ) / SPACING_NM_XYZ[::-1]
    face_rows = []
    component_faces = {i: [] for i in range(1, len(sizes) + 1)}
    patch_counts = {i: 0 for i in component_faces}
    for patch in patches(all_faces):
        child, parent_id = patch[0][:2]
        patch_counts[child] += 1
        local_patch_id = patch_counts[child]
        for face in patch:
            _, _, z, y, x, axis, sign = face
            component_faces[child].append(face)
            face_rows.append(dict(eres_id=child, parent_id=parent_id, patch_id=local_patch_id,
                                  z=z, y=y, x=x, normal_axis="zyx"[axis], normal_sign=sign,
                                  area_nm2=float(round(area_by_axis[axis], 9))))
    face_rows.sort(key=lambda f: (f["eres_id"], f["patch_id"], f["z"], f["y"], f["x"],
                                 "zyx".index(f["normal_axis"]), f["normal_sign"]))
    audit = []
    for child, size in enumerate(sizes, 1):
        faces = component_faces[child]
        touching = child in edges
        status = "opening_observed" if faces else ("edge_censored" if touching else "no_opening_observed")
        audit.append(dict(eres_id=child, lumen_voxels=int(size), volume_um3=float(size * VOXEL_UM3),
                          touches_crop_face=int(touching), opening_status=status,
                          parent_count=len({face[1] for face in faces}), patch_count=patch_counts[child],
                          shared_faces=len(faces),
                          opening_area_nm2=round(sum(area_by_axis[face[5]] for face in faces), 9)))
    return exit_cc, audit, face_rows, total_lumen, total_parent, component_faces


def stats(labels, raw, parent):
    validate_labels(labels, parent)
    if raw.shape != SHAPE_ZYX or raw.dtype != np.uint8:
        raise ValueError("Expected original raw uint8 intensities on the native grid")
    _, audit, face_rows, lumen_count, parent_count, _ = topology(labels, parent)
    rows = []
    for code, name in CLASSES:
        mask = labels == code
        count = int(mask.sum())
        cc = lumen_count if code == 1 else ndimage.label(mask, structure=FACES)[1]
        rows.append(dict(segment=name, label=code, voxel_count=count, volume_um3=count * VOXEL_UM3,
                         mean_stored_intensity=float(raw[mask].mean()) if count else "", components_6=cc))
    observed = sum(row["opening_status"] == "opening_observed" for row in audit)
    censored = sum(row["opening_status"] == "edge_censored" for row in audit)
    uncensored = [row for row in audit if not row["touches_crop_face"]]
    open_uncensored = sum(row["opening_status"] == "opening_observed" for row in uncensored)
    qc = dict(schema_version=1, task_id=TASK_ID, revision=VERSION, audited_lumen_components=len(audit),
              subthreshold_lumen_components=lumen_count - len(audit), parent_lumen_components=parent_count,
              observed_opening_components=observed, edge_censored_components=censored,
              no_opening_observed_components=len(audit) - observed - censored,
              crop_face_touching_components=sum(row["touches_crop_face"] for row in audit),
              opening_fraction_of_uncut=open_uncensored / len(uncensored) if uncensored else None,
              total_opening_faces=len(face_rows),
              total_opening_area_nm2=round(sum(row["area_nm2"] for row in face_rows), 9))
    return rows, qc, audit, face_rows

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
space directions: (0.000004,0,0) (0,0.000004,0) (0,0,0.00000524)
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
    spacing = SPACING_NM_XYZ / 1e6
    struct.pack_into("<8f", header, 76, 1, *spacing, 0, 0, 0, 0)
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
    assert np.allclose(struct.unpack_from("<4f", data, 76), [1, *np.diag(AFFINE_MM)[:3]],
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
        and data["revision"] == VERSION and data["dataset"] in (dataset, f"CellMap 2024 {dataset}")
        and data["crop"] == crop and data["input_sha256"] == hashes
        and isinstance(sw, dict) and set(sw) == {"name", "version", "revision", "python"}
        and sw["name"] == "3D Slicer" and sw["version"] == "5.12.4" and sw["revision"] in ("34645", "4e21c19")
        and sw["python"] == "3.12.10"
        and isinstance(data["methods"], list) and bool(data["methods"])
        and all(isinstance(x, str) and x.strip() for x in data["methods"])
        and data["resampling"] == "none" and data["coordinate_convention"] == CONVENTION
    )
