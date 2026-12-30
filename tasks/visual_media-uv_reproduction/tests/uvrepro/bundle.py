"""Read a delivered OBJ bundle, match it to the input mesh and measure its UV layout.

The bundle is singing.obj, the material library its `mtllib` explicitly names and the textures
that library's `map_Kd` statements reference. Paths must be relative to the file that writes
them and resolve inside the bundle; backslashes are read as separators and a name that
differs only in letter case is found. `map_Kd` options are read (`-o` and `-s` move and scale
the texture as Blender's importer applies them; the others do not change the base colour).

The mesh must be the input mesh: every vertex a face uses lies on an input vertex (as written,
or after moving, uniformly scaling and turning the whole mesh to another axis convention), every
face is an input face, and every input face is delivered once, a polygon possibly as a
triangulation of it. UV fidelity compares each input face corner's texture coordinate with the
reference layout: a corner counts when it lies within 2 pixels of the 1024-pixel layout image
(2/1024 in UV units). Per island the best supported symmetry counts, not arbitrary assignments
with the same wire coverage: an island that is a single polygon (here only the
six-sided microphone cap, a regular hexagon in 3D) takes any cyclic or mirrored relabeling of its
corners, which draws the same outline; a larger island any rotation or reflection of its drawing
onto itself.

Textures are read up to MAX_TEXTURE_PIXELS (16384 x 16384); a larger image counts as unreadable.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

Image.MAX_IMAGE_PIXELS = None  # load_texture checks MAX_TEXTURE_PIXELS itself

LAYOUT_PIXELS = 1024
MAX_TEXTURE_PIXELS = 16384 * 16384  # 1 GiB per RGBA texture
UV_TOLERANCE_PIXELS = 2.0
VERTEX_TOLERANCE = 1e-4  # of the input mesh's bounding-box diagonal
SYMMETRY_TOLERANCE_PIXELS = 0.5
TEXTURE_OPTIONS = {
    "-blendu": 1, "-blendv": 1, "-bm": 1, "-boost": 1, "-cc": 1, "-clamp": 1, "-imfchan": 1,
    "-mm": 2, "-texres": 1, "-type": 1, "-o": 3, "-s": 3, "-t": 3,
}
VARIABLE_OPTIONS = {"-o", "-s", "-t"}  # one to three numbers


class BundleError(Exception):
    """The delivery is not a valid bundle of the input model; the message says why."""


@dataclass
class Face:
    vertices: tuple[int, ...]
    uvs: tuple[int, ...] | None  # None when a corner has no texture coordinate
    normals: tuple[int, ...] | None
    material: str | None


@dataclass
class Obj:
    positions: np.ndarray
    uvs: np.ndarray
    normals: np.ndarray
    faces: list[Face]
    mtllibs: list[str]


@dataclass
class Material:
    name: str
    texture: str | None = None
    offset: tuple[float, float] = (0.0, 0.0)
    scale: tuple[float, float] = (1.0, 1.0)
    color: tuple[float, float, float] = (0.8, 0.8, 0.8)


@dataclass
class Bundle:
    obj: Obj
    mtl: Path | None
    materials: dict[str, Material]
    textures: dict[str, Path | None]  # material name -> resolved texture, None when unreadable
    notes: list[str] = field(default_factory=list)


def _floats(fields: list[str], count: int, line: int, what: str) -> list[float]:
    if len(fields) < count:
        raise BundleError(f"singing.obj line {line}: {what} needs {count} numbers")
    try:
        values = [float(value) for value in fields[:count]]
    except ValueError:
        raise BundleError(f"singing.obj line {line}: {what} is not numeric") from None
    if not all(math.isfinite(value) for value in values):
        raise BundleError(f"singing.obj line {line}: {what} is not finite")
    return values


def _index(token: str, count: int, line: int) -> int:
    try:
        value = int(token)
    except ValueError:
        raise BundleError(f"singing.obj line {line}: face index {token!r} is not an integer") from None
    index = value - 1 if value > 0 else count + value
    if value == 0 or not 0 <= index < count:
        raise BundleError(f"singing.obj line {line}: face index {value} is out of range")
    return index


def _lines(path: Path):
    """Logical lines without comments: (number, text); a trailing backslash continues a line."""
    pending, start = "", 0
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, 1):
            text = raw.decode("utf-8", "replace").rstrip("\r\n")
            if not pending:
                start = number
            if text.endswith("\\"):
                pending += text[:-1] + " "
                continue
            text, pending = pending + text, ""
            text = text.split("#", 1)[0].strip()
            if text:
                yield start, text
    if pending.strip():
        yield start, pending.split("#", 1)[0].strip()


def read_obj(path: Path) -> Obj:
    positions: list[list[float]] = []
    uvs: list[list[float]] = []
    normals: list[list[float]] = []
    faces: list[Face] = []
    mtllibs: list[str] = []
    material = None
    for line, text in _lines(path):
        fields = text.split()
        key = fields[0]
        if key == "v":
            positions.append(_floats(fields[1:], 3, line, "vertex"))
        elif key == "vt":
            values = fields[1:3] if len(fields) > 2 else fields[1:2] + ["0"]
            uvs.append(_floats(values, 2, line, "texture coordinate"))
        elif key == "vn":
            normals.append(_floats(fields[1:], 3, line, "normal"))
        elif key == "f":
            if len(fields) < 4:
                raise BundleError(f"singing.obj line {line}: a face needs three corners")
            vertex, uv, normal = [], [], []
            for corner in fields[1:]:
                parts = corner.split("/")
                vertex.append(_index(parts[0], len(positions), line))
                uv.append(_index(parts[1], len(uvs), line) if len(parts) > 1 and parts[1] else None)
                normal.append(_index(parts[2], len(normals), line) if len(parts) > 2 and parts[2] else None)
            faces.append(Face(
                tuple(vertex),
                tuple(uv) if None not in uv else None,
                tuple(normal) if None not in normal else None,
                material,
            ))
        elif key == "usemtl":
            material = text.split(None, 1)[1].strip() if len(fields) > 1 else None
        elif key == "mtllib" and len(fields) > 1:
            mtllibs.append(text.split(None, 1)[1].strip())
    if not faces:
        raise BundleError("singing.obj has no faces")
    return Obj(
        np.array(positions, dtype=np.float64).reshape(-1, 3),
        np.array(uvs, dtype=np.float64).reshape(-1, 2),
        np.array(normals, dtype=np.float64).reshape(-1, 3),
        faces,
        mtllibs,
    )


def _texture_statement(rest: str) -> tuple[str, tuple[float, float], tuple[float, float]]:
    """The file name of a map_Kd statement and its -o/-s options."""
    tokens = list(re.finditer(r"\S+", rest))
    offset, scale = [0.0, 0.0], [1.0, 1.0]
    i = 0
    while i < len(tokens) and tokens[i].group().lower() in TEXTURE_OPTIONS:
        option = tokens[i].group().lower()
        i += 1
        values = []
        if option in VARIABLE_OPTIONS:
            while i < len(tokens) and len(values) < 3:
                try:
                    values.append(float(tokens[i].group()))
                except ValueError:
                    break
                i += 1
        else:
            values = [token.group() for token in tokens[i:i + TEXTURE_OPTIONS[option]]]
            i += TEXTURE_OPTIONS[option]
        if option == "-o" and values:
            offset = [values[0], values[1] if len(values) > 1 else 0.0]
        elif option == "-s" and values:
            scale = [values[0], values[1] if len(values) > 1 else 1.0]
    if i >= len(tokens):
        return "", (0.0, 0.0), (1.0, 1.0)
    name = rest[tokens[i].start():].strip()
    if len(name) > 1 and name[0] == name[-1] and name[0] in "\"'":
        name = name[1:-1]
    return name, (offset[0], offset[1]), (scale[0], scale[1])


def read_mtl(path: Path) -> dict[str, Material]:
    materials: dict[str, Material] = {}
    current = None
    for _, text in _lines(path):
        fields = text.split()
        key = fields[0].lower()
        rest = text.split(None, 1)[1].strip() if len(fields) > 1 else ""
        if key == "newmtl":
            current = materials.setdefault(rest, Material(rest))
        elif current is None:
            continue
        elif key == "kd" and len(fields) >= 4:
            try:
                current.color = tuple(min(1.0, max(0.0, float(v))) for v in fields[1:4])
            except ValueError:
                pass
        elif key == "map_kd":
            current.texture, current.offset, current.scale = _texture_statement(rest)
    return materials


def resolve(root: Path, base: Path, written: str) -> Path | None:
    """A file the bundle names, inside the private copy `root` of the submission folder."""
    text = written.strip().replace("\\", "/")
    if not text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        return None
    current = base
    for part in PurePosixPath(text).parts:
        if not current.is_dir():
            return None
        if part == "..":
            if current == root:
                return None
            current = current.parent
            continue
        exact = current / part
        if exact.exists():
            current = exact
            continue
        matches = [entry for entry in current.iterdir() if entry.name.lower() == part.lower()]
        if len(matches) != 1:
            return None
        current = matches[0]
    return current if current.is_file() else None


def load_texture(path: Path) -> Image.Image | None:
    """The texture as RGB; None when it is unreadable, unsupported or above MAX_TEXTURE_PIXELS.
    The size is read from the header before any pixel is decoded, in place of Pillow's
    decompression-bomb limit (about 179 megapixels), which rejected 16384 x 16384 textures."""
    try:
        with Image.open(path) as image:
            if image.width * image.height > MAX_TEXTURE_PIXELS:
                return None
            image.load()
            return image.convert("RGB")
    except Exception:  # an unreadable or unsupported image is a missing texture
        return None


def read_bundle(root: Path, obj_name: str = "singing.obj") -> Bundle:
    obj_path = root / obj_name
    if not obj_path.is_file():
        raise BundleError(f"{obj_name} is missing")
    obj = read_obj(obj_path)
    mtl = None
    for written in obj.mtllibs:
        mtl = resolve(root, obj_path.parent, written)
        names = written.split()
        if mtl is None and len(names) > 1 and all(name.lower().endswith(".mtl") for name in names):
            for name in names:
                mtl = mtl or resolve(root, obj_path.parent, name)
        if mtl is not None:
            break
    materials = read_mtl(mtl) if mtl is not None else {}
    textures: dict[str, Path | None] = {}
    for name, material in materials.items():
        if material.texture:
            textures[name] = resolve(root, mtl.parent, material.texture)
    return Bundle(obj, mtl, materials, textures)


def _rotations() -> list[np.ndarray]:
    found = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            matrix = np.zeros((3, 3))
            for row, (column, sign) in enumerate(zip(perm, signs)):
                matrix[row, column] = sign
            if np.linalg.det(matrix) > 0:
                found.append(matrix)
    found.sort(key=lambda m: -np.trace(m))  # the identity first
    return found


ROTATIONS = _rotations()


def match_vertices(candidate: Obj, reference: Obj) -> dict[int, int]:
    """Candidate vertex index -> input vertex index for every vertex a face uses."""
    used = sorted({v for face in candidate.faces for v in face.vertices})
    points = candidate.positions[used]
    target = reference.positions
    tree = cKDTree(target)
    low, high = target.min(0), target.max(0)
    tolerance = VERTEX_TOLERANCE * float(np.linalg.norm(high - low))
    attempts = [points]
    c_low, c_high = points.min(0), points.max(0)
    size = float((c_high - c_low).max())
    if size > 0:
        center, ref_center, factor = (c_low + c_high) / 2, (low + high) / 2, float((high - low).max()) / size
        attempts += [(points - center) @ rotation.T * factor + ref_center for rotation in ROTATIONS]
    best = len(points) + 1
    for moved in attempts:
        distance, index = tree.query(moved)
        missed = int((distance > tolerance).sum())
        if missed == 0:
            return dict(zip(used, (int(i) for i in index)))
        best = min(best, missed)
    raise BundleError(
        f"the mesh is not the input mesh: {best} of {len(points)} vertices lie on no input vertex"
    )


@dataclass
class Correspondence:
    """For every input face, the delivered faces that make it up (one, or a triangulation)."""
    vertex_map: dict[int, int]
    covering: list[list[int]]


def match_faces(candidate: Obj, reference: Obj) -> Correspondence:
    vertex_map = match_vertices(candidate, reference)
    by_set = {frozenset(face.vertices): i for i, face in enumerate(reference.faces)}
    by_vertex: dict[int, set[int]] = {}
    for i, face in enumerate(reference.faces):
        for v in face.vertices:
            by_vertex.setdefault(v, set()).add(i)
    covering: list[list[int]] = [[] for _ in reference.faces]
    for c, face in enumerate(candidate.faces):
        mapped = [vertex_map[v] for v in face.vertices]
        key = frozenset(mapped)
        if len(key) != len(mapped):
            raise BundleError("the mesh is not the input mesh: a face uses one vertex twice")
        target = by_set.get(key)
        if target is None:
            holders = set.intersection(*(by_vertex.get(v, set()) for v in mapped))
            target = next(iter(holders), None) if len(holders) == 1 else None
        if target is None:
            raise BundleError("the mesh is not the input mesh: it has a face the input mesh lacks")
        covering[target].append(c)
    for i, face in enumerate(reference.faces):
        parts = covering[i]
        corners = sum(len(candidate.faces[c].vertices) - 2 for c in parts)
        used = {vertex_map[v] for c in parts for v in candidate.faces[c].vertices}
        if not parts:
            raise BundleError("the mesh is not the input mesh: an input face is missing")
        if corners != len(face.vertices) - 2 or used != set(face.vertices):
            raise BundleError("the mesh is not the input mesh: an input face is missing or delivered twice")
    return Correspondence(vertex_map, covering)


def corner_uvs(candidate: Obj, reference: Obj, match: Correspondence) -> list[list[np.ndarray | None]]:
    """The delivered texture coordinate of every input face corner (None where it has none)."""
    result = []
    for i, face in enumerate(reference.faces):
        row: list[np.ndarray | None] = []
        for v in face.vertices:
            value = None
            for c in match.covering[i]:
                part = candidate.faces[c]
                if part.uvs is None:
                    continue
                for pv, pt in zip(part.vertices, part.uvs):
                    if match.vertex_map[pv] == v:
                        value = candidate.uvs[pt]
                        break
                if value is not None:
                    break
            row.append(value)
        result.append(row)
    return result


def uv_islands(reference: Obj) -> list[list[int]]:
    parent = list(range(len(reference.faces)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    first: dict[int, int] = {}
    for i, face in enumerate(reference.faces):
        for t in face.uvs:
            if t in first:
                a, b = find(first[t]), find(i)
                if a != b:
                    parent[a] = b
            else:
                first[t] = i
    groups: dict[int, list[int]] = {}
    for i in range(len(reference.faces)):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])


def island_symmetries(reference: Obj, faces: list[int]) -> list[dict[int, int]]:
    """Permutations of an island's texture coordinates that redraw the same layout."""
    if len(faces) == 1:  # a single polygon: every cyclic or mirrored relabeling of its corners
        ring = list(reference.faces[faces[0]].uvs)
        n = len(ring)
        relabelings: dict[tuple[int, ...], dict[int, int]] = {}
        for shift in range(n):
            for step in (1, -1):
                permutation = {ring[k]: ring[(shift + step * k) % n] for k in range(n)}
                relabelings.setdefault(tuple(permutation[t] for t in ring), permutation)
        return list(relabelings.values())
    ids = sorted({t for i in faces for t in reference.faces[i].uvs})
    points = reference.uvs[ids] * LAYOUT_PIXELS
    triangles = {frozenset(reference.faces[i].uvs) for i in faces}
    center = points.mean(0)
    radius = np.linalg.norm(points - center, axis=1)
    anchor = int(np.argmax(radius))
    found = {tuple(ids): {t: t for t in ids}}
    for other in range(len(ids)):
        if abs(radius[other] - radius[anchor]) > SYMMETRY_TOLERANCE_PIXELS:
            continue
        a = math.atan2(*(points[anchor] - center)[::-1])
        b = math.atan2(*(points[other] - center)[::-1])
        turn = np.array([[math.cos(b - a), -math.sin(b - a)], [math.sin(b - a), math.cos(b - a)]])
        mirror = np.array([[math.cos(a + b), math.sin(a + b)], [math.sin(a + b), -math.cos(a + b)]])
        for matrix in (turn, mirror):
            moved = (points - center) @ matrix.T + center
            distance = np.linalg.norm(moved[:, None] - points[None], axis=2)
            nearest = distance.argmin(1)
            if distance[np.arange(len(ids)), nearest].max() > SYMMETRY_TOLERANCE_PIXELS:
                continue
            if len(set(nearest.tolist())) != len(ids):
                continue
            permutation = {ids[k]: ids[int(nearest[k])] for k in range(len(ids))}
            if {frozenset(permutation[t] for t in tri) for tri in triangles} == triangles:
                found.setdefault(tuple(permutation[t] for t in ids), permutation)
    return list(found.values())


def uv_fidelity(reference: Obj, corners: list[list[np.ndarray | None]]) -> dict:
    """Share of input face corners whose delivered texture coordinate is on the target layout."""
    limit = UV_TOLERANCE_PIXELS / LAYOUT_PIXELS
    total = matched = missing = 0
    distances = []
    islands = uv_islands(reference)
    symmetric = 0
    for faces in islands:
        options = island_symmetries(reference, faces)
        symmetric += len(options) > 1
        best, best_distances = -1, []
        for permutation in options:
            hits, ds = 0, []
            for i in faces:
                for k, t in enumerate(reference.faces[i].uvs):
                    uv = corners[i][k]
                    if uv is None:
                        continue
                    d = float(np.linalg.norm(uv - reference.uvs[permutation[t]]))
                    ds.append(d)
                    hits += d <= limit
            if hits > best:
                best, best_distances = hits, ds
        matched += best
        distances += best_distances
        for i in faces:
            total += len(reference.faces[i].uvs)
            missing += sum(uv is None for uv in corners[i])
    median = round(float(np.median(distances)) * LAYOUT_PIXELS, 3) if distances else None
    return {
        "uv_fidelity": matched / total,
        "corners": total,
        "corners_within_tolerance": matched,
        "corners_without_uv": missing,
        "median_corner_distance_px": median,
        "islands": len(islands),
        "symmetric_islands": symmetric,
    }
