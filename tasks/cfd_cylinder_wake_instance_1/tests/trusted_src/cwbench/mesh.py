"""Parameterised O-grid for the cylinder in a circular far field (blockMesh).

Geometry (preserved from the original Fluent mesh cylinder2d.msh): cylinder of diameter D at
x_c, circular outer boundary of radius R centred on the cylinder, inlet patch IN on the upstream
half (x < x_c), outlet patch OUT on the downstream half, one cell of thickness b in z with
front/back 'empty' patches.  Four blocks with edges at theta = -90, 0, 90, 180 degrees; the
mesh is mirror-symmetric about the wake centre-line (no symmetry *condition* is imposed).
"""
from __future__ import annotations

import math

from . import foam
from .config import mesh_level


def radial_ratio(h0: float, q_target: float, length: float) -> tuple[int, float]:
    """Integer cell count n and the geometric ratio q (close to q_target) that make a
    first cell of exactly h0 fill `length`: h0 (q^n - 1)/(q - 1) = length."""
    n = max(4, round(math.log(1.0 + length * (q_target - 1.0) / h0) / math.log(q_target)))

    def total(q: float) -> float:
        return h0 * n if abs(q - 1.0) < 1e-12 else h0 * (q ** n - 1.0) / (q - 1.0)

    lo, hi = 1.0 + 1e-9, 2.0
    if total(lo) > length:
        raise ValueError("first cell too large for the requested radial extent")
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if total(mid) < length:
            lo = mid
        else:
            hi = mid
    return n, 0.5 * (lo + hi)


def ogrid_parameters(cfg: dict) -> dict:
    lvl = mesh_level(cfg)
    D = float(cfg["physics"]["D"])
    R = float(cfg["geometry"]["far_field_radius"])
    r0 = 0.5 * D
    h0 = float(lvl["first_cell"]) * D
    n_r, q = radial_ratio(h0, float(lvl["growth"]), R - r0)
    n_theta = int(lvl["n_theta"])
    return {
        "n_theta": n_theta,
        "n_r": n_r,
        "q": q,
        "first_cell": h0,
        "last_cell": h0 * q ** (n_r - 1),
        "expansion": q ** (n_r - 1),
        "n_cells": n_theta * n_r,
        "wall_tangential_spacing": math.pi * D / n_theta,
        "far_field_tangential_spacing": 2.0 * math.pi * R / n_theta,
    }


def block_mesh_dict(cfg: dict) -> str:
    p = ogrid_parameters(cfg)
    D = float(cfg["physics"]["D"])
    R = float(cfg["geometry"]["far_field_radius"])
    b = float(cfg["geometry"]["span"])
    xc, yc = (float(c) for c in cfg["geometry"]["center"])
    names = cfg["geometry"]["patches"]
    r0 = 0.5 * D
    z0, z1 = -0.5 * b, 0.5 * b
    angles = [-90.0, 0.0, 90.0, 180.0]

    def pt(r, th_deg, z):
        th = math.radians(th_deg)
        return (xc + r * math.cos(th), yc + r * math.sin(th), z)

    # vertex index: 4*layer + k, layer 0 = inner back, 1 = outer back, 2 = inner front, 3 = outer front
    verts = []
    for (r, z) in ((r0, z0), (R, z0), (r0, z1), (R, z1)):
        for th in angles:
            verts.append(pt(r, th, z))

    def v(layer, k):
        return 4 * layer + (k % 4)

    nt = p["n_theta"] // 4
    blocks, arcs = [], []
    faces = {"cyl": [], "in": [], "out": [], "fb": []}
    for k in range(4):
        hexv = [v(0, k), v(1, k), v(1, k + 1), v(0, k + 1),
                v(2, k), v(3, k), v(3, k + 1), v(2, k + 1)]
        blocks.append(f"    hex ({' '.join(map(str, hexv))}) ({p['n_r']} {nt} 1) "
                      f"simpleGrading ({foam.fmt(p['expansion'])} 1 1)")
        mid = angles[k] + 45.0
        for layer, (r, z) in enumerate(((r0, z0), (R, z0), (r0, z1), (R, z1))):
            arcs.append(f"    arc {v(layer, k)} {v(layer, k + 1)} {foam.vec(pt(r, mid, z))}")
        faces["cyl"].append(f"({hexv[0]} {hexv[4]} {hexv[7]} {hexv[3]})")
        outer = f"({hexv[1]} {hexv[2]} {hexv[6]} {hexv[5]})"
        # blocks k = 0 (-90..0) and 1 (0..90) are downstream -> OUT; 2 and 3 upstream -> IN
        faces["out" if k in (0, 1) else "in"].append(outer)
        faces["fb"].append(f"({hexv[0]} {hexv[3]} {hexv[2]} {hexv[1]})")
        faces["fb"].append(f"({hexv[4]} {hexv[5]} {hexv[6]} {hexv[7]})")

    def patch(name, typ, fl):
        body = "\n".join("            " + f for f in fl)
        return f"    {name}\n    {{\n        type {typ};\n        faces\n        (\n{body}\n        );\n    }}\n"

    txt = foam.header("dictionary", "blockMeshDict")
    txt += "// O-grid parameters: " + ", ".join(f"{k}={v:.6g}" if isinstance(v, float) else f"{k}={v}"
                                                  for k, v in p.items()) + "\n\n"
    txt += "convertToMeters 1;\n\nvertices\n(\n"
    txt += "\n".join("    " + foam.vec(q) for q in verts) + "\n);\n\n"
    txt += "blocks\n(\n" + "\n".join(blocks) + "\n);\n\n"
    txt += "edges\n(\n" + "\n".join(arcs) + "\n);\n\n"
    txt += "boundary\n(\n"
    txt += patch(names["cylinder"], "wall", faces["cyl"])
    txt += patch(names["inlet"], "patch", faces["in"])
    txt += patch(names["outlet"], "patch", faces["out"])
    txt += patch(names["frontBack"], "empty", faces["fb"])
    txt += ");\n\nmergePatchPairs\n(\n);\n"
    return txt
