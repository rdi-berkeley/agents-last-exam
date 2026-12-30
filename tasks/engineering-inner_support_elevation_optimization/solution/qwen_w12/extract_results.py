import csv
import hashlib
import json
import math
import sys
from pathlib import Path
import numpy as np

SOFTWARE = Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/software")
sys.path.insert(0, str(SOFTWARE / "scripts"))
from native_result_adapter import read_native_result, read_stage1_baseline

OUT_DIR = Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/output")
FAMILY_DIR = OUT_DIR / "model_family_support_position"

family = json.loads((FAMILY_DIR / "family.json").read_text())
monitors = family["monitors"]

def extract_case(pos: int):
    case_dir = FAMILY_DIR / "results" / f"pos_{pos}m"
    mdpa = case_dir / "native_model.mdpa"
    fields = case_dir / "native_nodal_fields.tsv"
    baseline_path = case_dir / "stage_1_k0_equilibrium_hold.npz"

    result = read_native_result(
        mdpa,
        expected_sha256=hashlib.sha256(mdpa.read_bytes()).hexdigest(),
        coordinates_path=fields,
        coordinates_sha256=hashlib.sha256(fields.read_bytes()).hexdigest(),
        precise_translations=True,
    )
    baseline = read_stage1_baseline(
        baseline_path,
        expected_sha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
        soil_nodes=result.soil_nodes,
    )

    # Map soil nodes by rounded (x, y, z)
    soil_by_xyz = {}
    for nid in result.soil_nodes:
        pt = result.nodes[nid]
        key = (round(float(pt[0]), 4), round(float(pt[1]), 4), round(float(pt[2]), 4))
        soil_by_xyz[key] = nid

    # Shell nodes have translation constraints to a single soil master
    shell_nodes_by_xyz = {}
    struct_nodes = set(result.nodes.keys()) - set(result.soil_nodes)
    for nid in struct_nodes:
        c_x = result.constraints.get((nid, "DISPLACEMENT_X"))
        if c_x and len(c_x[3]) == 1 and abs(c_x[2][0] - 1.0) < 1e-8:
            master_soil = c_x[3][0]
            m_pt = result.nodes[master_soil]
            key = (round(float(m_pt[0]), 4), round(float(m_pt[1]), 4), round(float(m_pt[2]), 4))
            shell_nodes_by_xyz.setdefault(key, []).append((nid, master_soil))

    stations_out = []
    profiles_out = []
    csv_rows = []
    geometry = json.loads((case_dir / 'crown_geometry.json').read_text())

    max_settlement_mm = 0.0
    dbc_settlements = {}
    for i in range(1, 11):
        name = f"DBC{i}"
        mx, my, mz = monitors[name]
        key = (round(mx, 4), round(my, 4), round(mz, 4))
        nid = soil_by_xyz[key]
        u_m = result.displacement(nid) - np.array(baseline[nid])
        ux_mm, uy_mm, uz_mm = (u_m * 1000.0).tolist()
        settle_mm = max(0.0, -uz_mm)
        dbc_settlements[name] = settle_mm
        max_settlement_mm = max(max_settlement_mm, settle_mm)
        stations_out.append({
            "monitor": name,
            "xyz_m": [float(mx), float(my), float(mz)],
            "u_m": [float(v) for v in u_m],
        })
        csv_rows.append([name, mx, my, mz, ux_mm, uy_mm, uz_mm])

    max_disp_mm = 0.0
    cx_max_disps = {}
    for i in range(1, 11):
        name = f"CX{i}"
        mx, my, _ = monitors[name]
        # Find all z levels of shell nodes at (mx, my)
        z_levels = sorted({
            z for (sx, sy, z) in shell_nodes_by_xyz.keys()
            if abs(sx - mx) < 1e-3 and abs(sy - my) < 1e-3 and -26.5 - 1e-6 <= z <= 6.5 + 1e-6
        })
        for z in z_levels:
            key = (round(mx, 4), round(my, 4), round(z, 4))
            nid_shell, nid_soil = shell_nodes_by_xyz[key][0]
            u_m = result.displacement(nid_soil) - baseline[nid_soil]
            ux_mm, uy_mm, uz_mm = (u_m * 1000.0).tolist()
            dh_mm = math.hypot(ux_mm, uy_mm)
            max_disp_mm = max(max_disp_mm, dh_mm)
            profiles_out.append({
                "monitor": name,
                "xyz_m": [float(mx), float(my), float(z)],
                "u_m": [float(v) for v in u_m],
            })
            csv_rows.append([name, mx, my, z, ux_mm, uy_mm, uz_mm])

        # Crown trace from z = 6.5 to z = 7.0 at (mx, my)
        for beam in geometry:
            if beam['system'] != 'outer' or [mx, my, 6.5] not in beam['reference_axis_m']:
                continue
            endpoint = beam['reference_axis_m'].index([mx, my, 6.5])
            node = result.elements[beam['element']][2][endpoint]
            axis = result.nodes[node] + result.displacement(node) - beam['stage1_axis_displacement_m'][endpoint]
            rotation = [result.rotations['ROTATION_' + coord][node] for coord in 'XYZ']
            for level in (6.5, 7.0):
                offset = np.asarray(beam['native_initial_frame'])[:, 2] * (level - 6.5)
                point = [mx, my, level]
                motion = axis - point + offset + np.cross(rotation, offset)
                max_disp_mm = max(max_disp_mm, 1000 * math.hypot(*motion[:2]))
                profiles_out.append({'monitor': name, 'xyz_m': point, 'u_m': motion.tolist()})
                csv_rows.append([name, *point, *(1000 * motion)])
        cx_max_disps[name] = max(
            math.hypot(row["u_m"][0], row["u_m"][1]) * 1000.0
            for row in profiles_out if row["monitor"] == name
        )

    # Write monitoring.csv, monitoring.tsv, independent_monitors.json
    for fname in ("monitoring.csv", "monitoring.tsv"):
        delim = "," if fname.endswith(".csv") else "\t"
        with (case_dir / fname).open("w", newline="") as f:
            w = csv.writer(f, delimiter=delim, lineterminator="\n")
            w.writerow(["monitor", "x_m", "y_m", "z_m", "ux_mm", "uy_mm", "uz_mm"])
            for r in csv_rows:
                w.writerow([r[0], f"{r[1]:.4f}", f"{r[2]:.4f}", f"{r[3]:.4f}", f"{r[4]:.8f}", f"{r[5]:.8f}", f"{r[6]:.8f}"])

    (case_dir / "independent_monitors.json").write_text(
        json.dumps({"stations": stations_out, "profiles": profiles_out}, indent=2)
    )

    print(f"=== pos_{pos}m ===")
    print("DBC settlements (mm):", {k: round(v, 4) for k, v in dbc_settlements.items()})
    print("Max settlement (mm):", round(max_settlement_mm, 4), "at", max(dbc_settlements, key=dbc_settlements.get))
    print("CX max disps (mm):", {k: round(v, 4) for k, v in cx_max_disps.items()})
    print("Max disp (mm):", round(max_disp_mm, 4), "at", max(cx_max_disps, key=cx_max_disps.get))
    return max_settlement_mm, max_disp_mm

if __name__ == "__main__":
    for p in range(5):
        extract_case(p)
