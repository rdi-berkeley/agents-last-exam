"""Render a bundle's texture on the input mesh from the six views, with one fixed material.

The delivered texture coordinates, materials and textures are drawn on the input mesh (its
positions and normals), so a render depends on the UV layout and the textures only: never on MTL
scalars (v1.1's reference MTL said `illum 7`, which Blender imports as metallic 1), on normals or
on export settings. render_views.py gives every material the same non-metallic Workbench look and
renders v1.1's six views with a transparent background; the reference goes through the same path.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .bundle import Bundle, Correspondence, Obj, load_texture

HERE = Path(__file__).resolve().parent
BLENDER = os.environ.get("UV_BLENDER", "/opt/blender-5.0.1-linux-x64/blender")
VIEWS = ("front", "back", "left", "right", "top_front", "bottom_front")


def write_scene(directory: Path, reference: Obj, candidate: Obj, match: Correspondence,
                bundle: Bundle | None) -> Path:
    """An OBJ of the input mesh carrying the delivered UVs and materials, with its MTL."""
    directory.mkdir(parents=True, exist_ok=True)
    materials = bundle.materials if bundle else {}
    textures = bundle.textures if bundle else {}
    keys: dict[str | None, str | None] = {None: None}
    mtl_lines = []
    for name in sorted({face.material for face in candidate.faces if face.material is not None}):
        material = materials.get(name)
        if material is None:
            keys[name] = None  # usemtl of an undefined material: no material, as in Blender
            continue
        key = f"m{len(mtl_lines)}"
        keys[name] = key
        r, g, b = material.color
        entry = f"newmtl {key}\nKd {r:.6f} {g:.6f} {b:.6f}\n"
        path = textures.get(name)
        image = load_texture(path) if path is not None else None
        if image is not None:
            image.save(directory / f"{key}.png", format="PNG")
            entry += f"map_Kd {directory / f'{key}.png'}\n"
        mtl_lines.append(entry)
    (directory / "scene.mtl").write_text("".join(mtl_lines), encoding="utf-8")

    def transform(name: str | None, uv):
        material = materials.get(name) if name is not None else None
        if uv is None:
            return (0.0, 0.0)
        if material is None:
            return (float(uv[0]), float(uv[1]))
        return (
            float(uv[0]) * material.scale[0] + material.offset[0],
            float(uv[1]) * material.scale[1] + material.offset[1],
        )

    groups: dict[str | None, list[str]] = {}
    texcoords: list[tuple[float, float]] = []
    for i, face in enumerate(reference.faces):
        normal_of = dict(zip(face.vertices, face.normals or (None,) * len(face.vertices)))
        for c in match.covering[i]:
            part = candidate.faces[c]
            vertices = [match.vertex_map[v] for v in part.vertices]
            if len(match.covering[i]) == 1:
                order = [vertices.index(v) for v in face.vertices]  # the input face's winding
            else:
                order = list(range(len(vertices)))
            corners = []
            for k in order:
                v = vertices[k]
                uv = candidate.uvs[part.uvs[k]] if part.uvs is not None else None
                texcoords.append(transform(part.material, uv))
                n = normal_of.get(v)
                corners.append(f"{v + 1}/{len(texcoords)}" + (f"/{n + 1}" if n is not None else "/"))
            groups.setdefault(keys.get(part.material), []).append("f " + " ".join(c.rstrip("/") for c in corners))
    lines = ["mtllib scene.mtl"]
    lines += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in reference.positions]
    lines += [f"vn {x:.6f} {y:.6f} {z:.6f}" for x, y, z in reference.normals]
    lines += [f"vt {u:.7f} {v:.7f}" for u, v in texcoords]
    lines += groups.get(None, [])
    for key, faces in groups.items():
        if key is not None:
            lines.append(f"usemtl {key}")
            lines += faces
    path = directory / "scene.obj"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def render(scene: Path, output: Path, timeout: int = 600) -> dict[str, Path]:
    """Render the six views of a scene; RGBA PNGs with a transparent background."""
    output.mkdir(parents=True, exist_ok=True)
    command = [
        BLENDER, "-b", "--factory-startup", "--python", str(HERE / "render_views.py"), "--",
        "--obj", str(scene), "--output-dir", str(output),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    views = {name: output / f"{name}.png" for name in VIEWS}
    if result.returncode != 0 or not all(path.is_file() for path in views.values()):
        raise RuntimeError(f"Blender render failed ({result.returncode}): {result.stderr[-2000:]}")
    return views
