import json
import math
from pathlib import Path
import numpy as np
import scipy.sparse as sp
import scipy.sparse.csgraph as csgraph

SOFTWARE = Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/software")
BENCHMARK = json.loads((SOFTWARE / "assets/benchmark.json").read_text())
MANIFEST = json.loads((SOFTWARE / "assets/source_manifest.json").read_text())

def build_family_and_mesh(out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Layers
    layers = []
    elev = 6.5
    for row in BENCHMARK["soils"]:
        top = round(elev, 8)
        elev = round(elev - row[1], 8)
        layers.append({"id": row[0], "top": top, "bottom": elev})

    # 2. Polygons (CCW, 8-vertex outer stepped polygon and 4-vertex inner rectangle)
    outer_polygon = [
        [-57.5, -20.0],
        [25.0, -20.0],
        [25.0, -44.5],
        [57.5, -44.5],
        [57.5, 44.5],
        [-32.0, 44.5],
        [-32.0, 20.0],
        [-57.5, 20.0],
    ]

    inner_polygon = [
        [-46.0, -16.0],
        [46.0, -16.0],
        [46.0, 16.0],
        [-46.0, 16.0],
    ]

    # 3. Grid coordinates (11 x 12)
    x_vals = [
        -115.0, -65.0, -57.5, -46.0, -32.0, -4.0,
        25.0, 46.0, 57.5, 65.0, 115.0
    ]
    y_vals = [
        -92.5, -52.0, -44.5, -32.0, -20.0, -16.0,
        16.0, 20.0, 32.0, 44.5, 52.0, 92.5
    ]
    z_vals = [
        6.5,
        6.0,
        4.26,
        2.96,
        0.7,
        0.26,
        -2.74,
        -3.3,
        -3.74,
        -6.6,
        -10.1,
        -11.04,
        -11.1,
        -12.1,
        -13.1,
        -13.24,
        -13.74,
        -14.1,
        -15.1,
        -15.74,
        -16.24,
        -16.74,
        -20.74,
        -21.6,
        -26.5,
        -31.74,
    ]

    nx, ny, nz = len(x_vals), len(y_vals), len(z_vals)

    # Build RCM ordering on the 3D grid graph
    def raw_idx(ix, iy, iz):
        return iz * (nx * ny) + ix * ny + iy

    rows, cols = [], []
    for iz in range(nz):
        for ix in range(nx):
            for iy in range(ny):
                u = raw_idx(ix, iy, iz)
                for dix, diy, diz in [(1,0,0), (0,1,0), (0,0,1)]:
                    nx_i, ny_i, nz_i = ix + dix, iy + diy, iz + diz
                    if nx_i < nx and ny_i < ny and nz_i < nz:
                        v = raw_idx(nx_i, ny_i, nz_i)
                        rows.extend([u, v])
                        cols.extend([v, u])
    adj = sp.csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(nx*ny*nz, nx*ny*nz))
    perm = csgraph.reverse_cuthill_mckee(adj)
    old_to_new = np.empty_like(perm)
    old_to_new[perm] = np.arange(1, nx*ny*nz + 1)

    def node_id(ix, iy, iz):
        return int(old_to_new[raw_idx(ix, iy, iz)])

    # 4. Generate wall faces
    def perimeter_grid_segments(poly):
        segs = []
        for p1, p2 in zip(poly, poly[1:] + poly[:1]):
            x1, y1 = p1
            x2, y2 = p2
            if abs(y1 - y2) < 1e-8:
                iy = y_vals.index(y1)
                ix1, ix2 = x_vals.index(x1), x_vals.index(x2)
                step = 1 if ix2 > ix1 else -1
                for ix in range(ix1, ix2, step):
                    segs.append(((ix, iy), (ix + step, iy), ([x_vals[ix], y1], [x_vals[ix+step], y1])))
            elif abs(x1 - x2) < 1e-8:
                ix = x_vals.index(x1)
                iy1, iy2 = y_vals.index(y1), y_vals.index(y2)
                step = 1 if iy2 > iy1 else -1
                for iy in range(iy1, iy2, step):
                    segs.append(((ix, iy), (ix, iy + step), ([x1, y_vals[iy]], [x1, y_vals[iy+step]])))
            else:
                raise ValueError("Non-orthogonal polygon edge")
        return segs

    outer_perim_segs = perimeter_grid_segments(outer_polygon)
    inner_perim_segs = perimeter_grid_segments(inner_polygon)

    def make_wall_faces(perim_segs, z_toe, z_top):
        faces = []
        for (idx1, idx2, _) in perim_segs:
            for iz in range(nz - 1):
                z_bot = z_vals[iz + 1]
                z_top_el = z_vals[iz]
                if z_bot >= z_toe - 1e-8 and z_top_el <= z_top + 1e-8:
                    ix1, iy1 = idx1
                    ix2, iy2 = idx2
                    n1 = node_id(ix1, iy1, iz + 1)
                    n2 = node_id(ix2, iy2, iz + 1)
                    n3 = node_id(ix2, iy2, iz)
                    n4 = node_id(ix1, iy1, iz)
                    faces.append([n1, n2, n3, n4])
        return faces

    outer_wall_faces = make_wall_faces(outer_perim_segs, -26.5, 6.5)
    inner_wall_faces = make_wall_faces(inner_perim_segs, -21.6, -10.1)

    # 5. Braces
    outer_crown_segs = [[list(xy1), list(xy2)] for (_, _, (xy1, xy2)) in outer_perim_segs]
    inner_crown_segs = [[list(xy1), list(xy2)] for (_, _, (xy1, xy2)) in inner_perim_segs]

    def inner_cross_pit():
        segs = [
            [[-32.0, -16.0], [-32.0, 16.0]],
            [[-4.0, -16.0], [-4.0, 16.0]],
            [[25.0, -16.0], [25.0, 16.0]],
            [[-46.0, -16.0], [-32.0, 16.0]],
            [[-32.0, -16.0], [-4.0, 16.0]],
            [[-4.0, -16.0], [25.0, 16.0]],
            [[25.0, -16.0], [46.0, 16.0]],
        ]
        return segs

    def outer_cross_pit():
        segs = [
            [[-46.0, -20.0], [-46.0, 20.0]],
            [[-32.0, -20.0], [-32.0, 20.0]],
            [[-4.0, -20.0], [-4.0, 44.5]],
            [[25.0, -20.0], [25.0, 44.5]],
            [[46.0, -44.5], [46.0, -20.0]],
            [[46.0, -20.0], [46.0, 44.5]],
            [[-57.5, -20.0], [-46.0, 20.0]],
            [[-46.0, -20.0], [-32.0, 20.0]],
            [[-32.0, 20.0], [-4.0, 44.5]],
            [[-4.0, -20.0], [25.0, 44.5]],
            [[25.0, -20.0], [46.0, 44.5]],
            [[46.0, -20.0], [57.5, 16.0]],
        ]
        return segs

    braces = [
        {
            "system": "outer",
            "segments_xy_m": outer_crown_segs + outer_cross_pit(),
            "crown_segments_xy_m": outer_crown_segs,
        },
        {
            "system": "inner",
            "segments_xy_m": inner_crown_segs + inner_cross_pit(),
            "crown_segments_xy_m": inner_crown_segs,
        },
    ]

    # 6. Monitors
    monitors = {
        "DBC1": [-46.0, 32.0, 6.5],
        "DBC2": [-32.0, 52.0, 6.5],
        "DBC3": [-4.0, 52.0, 6.5],
        "DBC4": [25.0, 52.0, 6.5],
        "DBC5": [46.0, 52.0, 6.5],
        "DBC6": [65.0, 16.0, 6.5],
        "DBC7": [65.0, -16.0, 6.5],
        "DBC8": [46.0, -52.0, 6.5],
        "DBC9": [-4.0, -32.0, 6.5],
        "DBC10": [-65.0, -16.0, 6.5],
        "CX1": [-46.0, 20.0, 6.5],
        "CX2": [-32.0, 32.0, 6.5],
        "CX3": [-4.0, 44.5, 6.5],
        "CX4": [25.0, 44.5, 6.5],
        "CX5": [46.0, 44.5, 6.5],
        "CX6": [57.5, 16.0, 6.5],
        "CX7": [57.5, -16.0, 6.5],
        "CX8": [46.0, -44.5, 6.5],
        "CX9": [-4.0, -20.0, 6.5],
        "CX10": [-57.5, -16.0, 6.5],
    }

    family = {
        "format": "support-native-family-1",
        "units": "m-kN-s",
        "ground_elevation": 6.5,
        "domain": [-115.0, 115.0, -92.5, 92.5, -31.74, 6.5],
        "layers": layers,
        "outer_polygon": outer_polygon,
        "inner_polygon": inner_polygon,
        "outer_wall_faces": outer_wall_faces,
        "inner_wall_faces": inner_wall_faces,
        "braces": braces,
        "monitors": monitors,
        "source_hashes": MANIFEST["sha256"],
        "engineering_choices": {
            "scope": "A-zone staged 3D pit-in-pit inner support elevation optimization",
            "beam_section_m": {"width": 0.8, "height": 0.8},
            "crowns": {
                "outer": {
                    "axis_z_m": 6.5,
                    "shell_top_m": 6.5,
                    "section_m": {"width": 1.0, "height": 1.0},
                },
                "inner": {
                    "axis_z_m": -10.1,
                    "shell_top_m": -10.1,
                    "section_m": {"width": 0.8, "height": 1.0},
                },
            },
            "solver_controls": {
                "residual_relative_tolerance": 1e-6,
                "residual_absolute_tolerance": 1e-5,
                "displacement_relative_tolerance": 1e-6,
                "displacement_absolute_tolerance": 1e-7,
            },
            "rock_stiffness_MPa": {
                "4-1": 80.0,
                "4-2": 150.0,
                "rationale": "Strongly weathered argillaceous sandstone (4-1) assigned Es=80 MPa and moderately weathered argillaceous sandstone (4-2) assigned Es=150 MPa, both exceeding 46 MPa while preserving source c, phi, K0, nu, and gamma.",
            },
            "coordinate_datum": "Absolute upward z with existing ground and initial groundwater at +6.50 m, outer pit base at -10.10 m, inner pit base at -15.10 m, outer wall toe at -26.50 m, inner wall toe at -21.60 m, and domain bottom at -31.74 m containing all 14 source strata.",
            "monitor_registration": "Ten DBC ground settlement stations placed at z=+6.50 m between 7.5 and 12.0 m outside the outer diaphragm wall perimeter and ten CX inclinometer profiles registered on the outer wall perimeter covering all sides of the irregular A-zone excavation.",
        },
    }

    (out_dir / "family.json").write_text(json.dumps(family, indent=2))

    # 7. Materials.json
    props = []
    for idx, src in enumerate(BENCHMARK["soils"], 1):
        layer_id, thick, gamma, c, phi, k0, nu, es = src
        if es is None:
            es = 80.0 if layer_id == "4-1" else 150.0
        young_kpa = es * 1000.0
        porosity = 0.3
        rho_w = 1.0
        rho_s = (gamma / 9.81 - porosity * rho_w) / (1.0 - porosity)
        props.append({
            "model_part_name": f"Support.Layer{idx:02d}",
            "properties_id": idx,
            "Material": {
                "constitutive_law": {"name": "GeoMohrCoulombLaw3D"},
                "Variables": {
                    "YOUNG_MODULUS": young_kpa,
                    "POISSON_RATIO": nu,
                    "DENSITY_SOLID": rho_s,
                    "DENSITY_WATER": rho_w,
                    "POROSITY": porosity,
                    "BULK_MODULUS_SOLID": 1.0e9,
                    "BULK_MODULUS_FLUID": 2.2e6,
                    "DYNAMIC_VISCOSITY": 1.0e-6,
                    "BIOT_COEFFICIENT": 1.0,
                    "RETENTION_LAW": "SaturatedLaw",
                    "SATURATED_SATURATION": 1.0,
                    "GEO_COHESION": float(c),
                    "GEO_FRICTION_ANGLE": float(phi),
                    "GEO_DILATANCY_ANGLE": 0.0,
                    "PERMEABILITY_XX": 1.0e-12,
                    "PERMEABILITY_YY": 1.0e-12,
                    "PERMEABILITY_ZZ": 1.0e-12,
                    "PERMEABILITY_XY": 0.0,
                    "PERMEABILITY_YZ": 0.0,
                    "PERMEABILITY_ZX": 0.0,
                    "K0_MAIN_DIRECTION": 2,
                    "K0_NC": float(k0),
                },
                "Tables": {},
            },
        })
    (out_dir / "Materials.json").write_text(json.dumps({"properties": props}, indent=2))

    # 8. model.mdpa
    lines = ["Begin ModelPartData", "End ModelPartData", ""]
    for idx in range(1, 15):
        lines.append(f"Begin Properties {idx}")
        lines.append("End Properties")
    lines.append("")

    lines.append("Begin Nodes")
    for iz, z in enumerate(z_vals):
        for ix, x in enumerate(x_vals):
            for iy, y in enumerate(y_vals):
                nid = node_id(ix, iy, iz)
                lines.append(f"{nid} {x:.6f} {y:.6f} {z:.6f}")
    lines.append("End Nodes")
    lines.append("")

    lines.append("Begin Elements UPwSmallStrainElement3D8N")
    layer_elems = {i: [] for i in range(1, 15)}
    layer_nodes = {i: set() for i in range(1, 15)}
    elem_id = 1
    for iz in range(nz - 1):
        z_top = z_vals[iz]
        z_bot = z_vals[iz + 1]
        z_mid = 0.5 * (z_top + z_bot)
        prop_id = next(
            il + 1 for il, l in enumerate(layers)
            if l["bottom"] - 1e-8 <= z_mid <= l["top"] + 1e-8
        )
        for ix in range(nx - 1):
            for iy in range(ny - 1):
                n1 = node_id(ix, iy, iz + 1)
                n2 = node_id(ix + 1, iy, iz + 1)
                n3 = node_id(ix + 1, iy + 1, iz + 1)
                n4 = node_id(ix, iy + 1, iz + 1)
                n5 = node_id(ix, iy, iz)
                n6 = node_id(ix + 1, iy, iz)
                n7 = node_id(ix + 1, iy + 1, iz)
                n8 = node_id(ix, iy + 1, iz)
                lines.append(f"{elem_id} {prop_id} {n1} {n2} {n3} {n4} {n5} {n6} {n7} {n8}")
                layer_elems[prop_id].append(elem_id)
                layer_nodes[prop_id].update((n1, n2, n3, n4, n5, n6, n7, n8))
                elem_id += 1
    lines.append("End Elements")
    lines.append("")

    for idx in range(1, 15):
        lines.append(f"Begin SubModelPart Layer{idx:02d}")
        lines.append("Begin SubModelPartNodes")
        for nid in sorted(layer_nodes[idx]):
            lines.append(str(nid))
        lines.append("End SubModelPartNodes")
        lines.append("Begin SubModelPartElements")
        for eid in layer_elems[idx]:
            lines.append(str(eid))
        lines.append("End SubModelPartElements")
        lines.append("End SubModelPart")
        lines.append("")

    (out_dir / "model.mdpa").write_text("\n".join(lines) + "\n")
    print(f"Generated {out_dir}: nodes={nx*ny*nz}, elems={elem_id-1}, outer_faces={len(outer_wall_faces)}, inner_faces={len(inner_wall_faces)}")

if __name__ == "__main__":
    build_family_and_mesh(Path("/tmp/test_family4"))
