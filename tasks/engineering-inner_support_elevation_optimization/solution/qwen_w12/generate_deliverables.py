import csv
import hashlib
import json
import math
import os
import sys
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

SOFTWARE = Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/software")
sys.path.insert(0, str(SOFTWARE / "scripts"))
from native_result_adapter import read_native_result, read_stage1_baseline

OUT_DIR = Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/output")
FAMILY_DIR = OUT_DIR / "model_family_support_position"

family = json.loads((FAMILY_DIR / "family.json").read_text())
monitors = family["monitors"]
outer_poly = np.array(family["outer_polygon"] + [family["outer_polygon"][0]])
inner_poly = np.array(family["inner_polygon"] + [family["inner_polygon"][0]])

case_data = {}
for pos in range(5):
    case_dir = FAMILY_DIR / "results" / f"pos_{pos}m"
    mon_data = json.loads((case_dir / "independent_monitors.json").read_text())
    receipt = json.loads((case_dir / "receipt.json").read_text())

    dbc_vals = {}
    for row in mon_data["stations"]:
        name = row["monitor"]
        uz_mm = row["u_m"][2] * 1000.0
        dbc_vals[name] = max(0.0, -uz_mm)

    cx_profiles = {}
    for row in mon_data["profiles"]:
        name = row["monitor"]
        z = row["xyz_m"][2]
        ux_mm, uy_mm, uz_mm = [v * 1000.0 for v in row["u_m"]]
        dh_mm = math.hypot(ux_mm, uy_mm)
        cx_profiles.setdefault(name, []).append((z, dh_mm, ux_mm, uy_mm, uz_mm))

    max_s = max(dbc_vals.values())
    max_d = max(dh for prof in cx_profiles.values() for (_, dh, _, _, _) in prof)
    case_data[pos] = {
        "dbc": dbc_vals,
        "cx": cx_profiles,
        "max_settlement_mm": max_s,
        "max_disp_mm": max_d,
        "mon_data": mon_data,
        "receipt": receipt,
    }

s0 = case_data[0]["max_settlement_mm"]
s1 = case_data[1]["max_settlement_mm"]
s2 = case_data[2]["max_settlement_mm"]
s3 = case_data[3]["max_settlement_mm"]
s4 = case_data[4]["max_settlement_mm"]

d0 = case_data[0]["max_disp_mm"]
d1 = case_data[1]["max_disp_mm"]
d2 = case_data[2]["max_disp_mm"]
d3 = case_data[3]["max_disp_mm"]
d4 = case_data[4]["max_disp_mm"]

red_0_to_2 = round((s0 - s2) / s0 * 100.0, 1)
inc_2_to_4 = round((s4 - s2) / s2 * 100.0, 1)
red_0_to_2_raw = (s0 - s2) / s0 * 100.0
inc_2_to_4_raw = (s4 - s2) / s2 * 100.0

settlements = [case_data[p]["max_settlement_mm"] for p in range(5)]
disps = [case_data[p]["max_disp_mm"] for p in range(5)]

best_s_pos = int(np.argmin(settlements))
best_d_pos = int(np.argmin(disps))

answer = {
    "pos_0m_max_settlement_mm": round(s0, 6),
    "pos_1m_max_settlement_mm": round(s1, 6),
    "pos_2m_max_settlement_mm": round(s2, 6),
    "pos_3m_max_settlement_mm": round(s3, 6),
    "pos_4m_max_settlement_mm": round(s4, 6),
    "reduction_0m_to_2m_percent": red_0_to_2,
    "increase_2m_to_4m_percent": inc_2_to_4,
    "pos_0m_max_disp_mm": round(d0, 6),
    "pos_1m_max_disp_mm": round(d1, 6),
    "pos_2m_max_disp_mm": round(d2, 6),
    "pos_3m_max_disp_mm": round(d3, 6),
    "pos_4m_max_disp_mm": round(d4, 6),
    "best_support_position_for_minimum_settlement_m": best_s_pos,
    "best_support_position_for_minimum_disp_m": best_d_pos,
}
(OUT_DIR / "answer.json").write_text(json.dumps(answer, indent=2) + "\n")

with (OUT_DIR / "case_summary.csv").open("w", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["case_label", "support_position_m", "max_settlement_mm", "max_disp_mm"])
    for p in range(5):
        w.writerow([f"pos_{p}m", p, f"{case_data[p]['max_settlement_mm']:.6f}", f"{case_data[p]['max_disp_mm']:.6f}"])

# Plot 1, 2, 3: pos_0m_output_view.png, pos_2m_output_view.png, pos_4m_output_view.png
def plot_case_output_view(pos: int, out_path: Path):
    data = case_data[pos]
    case_dir = FAMILY_DIR / "results" / f"pos_{pos}m"
    mdpa = case_dir / "native_model.mdpa"
    fields = case_dir / "native_nodal_fields.tsv"
    baseline_path = case_dir / "stage_1_k0_equilibrium_hold.npz"
    res = read_native_result(
        mdpa,
        expected_sha256=hashlib.sha256(mdpa.read_bytes()).hexdigest(),
        coordinates_path=fields,
        coordinates_sha256=hashlib.sha256(fields.read_bytes()).hexdigest(),
        precise_translations=True,
    )
    base = read_stage1_baseline(
        baseline_path,
        expected_sha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
        soil_nodes=res.soil_nodes,
    )

    fig = plt.figure(figsize=(15, 9), dpi=120)
    fig.suptitle(
        f"Kratos 10.4.3 Native Output View — Case pos_{pos}m (Inner Support at z = {-10.1 - pos:.2f} m)",
        fontsize=14, fontweight="bold", y=0.98
    )

    # Left subplot: 3D surface settlement & excavation geometry
    ax3d = fig.add_subplot(1, 2, 1, projection="3d")
    top_nodes = [nid for nid in res.soil_nodes if abs(res.nodes[nid][2] - 6.5) < 1e-4]
    xs = np.array([res.nodes[n][0] for n in top_nodes])
    ys = np.array([res.nodes[n][1] for n in top_nodes])
    zs = np.array([(res.displacement(n)[2] - base[n][2]) * 1000.0 for n in top_nodes])

    sc = ax3d.scatter(xs, ys, zs, c=zs, cmap="viridis", s=28, alpha=0.9)
    ax3d.plot(outer_poly[:, 0], outer_poly[:, 1], [6.5] * len(outer_poly), "r-", lw=2.0, label="Outer Wall (+6.5 to -26.5 m)")
    ax3d.plot(inner_poly[:, 0], inner_poly[:, 1], [-10.1] * len(inner_poly), "m--", lw=2.0, label=f"Inner Wall (Support z={-10.1-pos:.1f} m)")
    ax3d.set_xlabel("X (m)")
    ax3d.set_ylabel("Y (m)")
    ax3d.set_zlabel("Vertical Displacement uz (mm)")
    ax3d.set_title(f"3D Ground Surface Displacement Field (Max Settle = {data['max_settlement_mm']:.2f} mm)", fontsize=11)
    ax3d.view_init(elev=32, azim=-55)
    fig.colorbar(sc, ax=ax3d, shrink=0.55, pad=0.08, label="uz relative to Stage 1 (mm)")

    # Top right: CX lateral displacement profiles
    ax_cx = fig.add_subplot(2, 2, 2)
    for i in range(1, 11):
        name = f"CX{i}"
        prof = data["cx"][name]
        z_vals = [r[0] for r in prof]
        dh_vals = [r[1] for r in prof]
        ax_cx.plot(dh_vals, z_vals, marker="o", ms=3, lw=1.3, label=name)
    ax_cx.axhline(-10.1 - pos, color="k", ls="--", lw=1.5, label=f"Inner Strut z={-10.1-pos:.1f} m")
    ax_cx.axhline(-10.1, color="gray", ls=":", lw=1.0, label="Outer Base z=-10.1 m")
    ax_cx.axhline(-15.1, color="brown", ls=":", lw=1.0, label="Inner Base z=-15.1 m")
    ax_cx.set_xlabel("Horizontal Displacement Magnitude sqrt(ux²+uy²) (mm)")
    ax_cx.set_ylabel("Elevation z (m)")
    ax_cx.set_ylim(-27.0, 8.0)
    ax_cx.set_title(f"Outer Wall CX1–CX10 Profiles (Max Disp = {data['max_disp_mm']:.2f} mm)", fontsize=11)
    ax_cx.grid(True, alpha=0.3)
    ax_cx.legend(loc="lower right", fontsize=7, ncol=3)

    # Bottom right: Plan view of monitors & DBC settlements
    ax_plan = fig.add_subplot(2, 2, 4)
    ax_plan.plot(outer_poly[:, 0], outer_poly[:, 1], "k-", lw=2.0, label="Outer Pit")
    ax_plan.plot(inner_poly[:, 0], inner_poly[:, 1], "m-", lw=1.8, label="Inner Pit")
    for i in range(1, 11):
        cx_pt = monitors[f"CX{i}"]
        dbc_pt = monitors[f"DBC{i}"]
        s_val = data["dbc"][f"DBC{i}"]
        ax_plan.scatter(cx_pt[0], cx_pt[1], c="blue", marker="s", s=35, zorder=5)
        ax_plan.text(cx_pt[0] + 1.5, cx_pt[1] + 1.5, f"CX{i}", fontsize=7, color="blue")
        ax_plan.scatter(dbc_pt[0], dbc_pt[1], c="red", marker="^", s=40, zorder=5)
        ax_plan.text(dbc_pt[0] + 1.5, dbc_pt[1] - 3.5, f"DBC{i}\n({s_val:.1f}mm)", fontsize=6.5, color="darkred")
    ax_plan.set_xlim(-80, 80)
    ax_plan.set_ylim(-65, 65)
    ax_plan.set_aspect("equal")
    ax_plan.set_xlabel("X (m)")
    ax_plan.set_ylabel("Y (m)")
    ax_plan.set_title("Plan Layout & DBC1–DBC10 Ground Settlements (mm)", fontsize=11)
    ax_plan.grid(True, alpha=0.3)

    plt.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(out_path, dpi=120)
    plt.close(fig)

for p in (0, 2, 4):
    plot_case_output_view(p, OUT_DIR / f"pos_{p}m_output_view.png")

# Plot 4: settlement_vs_support_position.png
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5.5), dpi=120)
positions = [0, 1, 2, 3, 4]
elevs = [-10.1 - p for p in positions]

ax1.plot(positions, settlements, "o-", color="#1f77b4", lw=2.5, ms=8, label="Max Ground Settlement (DBC1–DBC10)")
for p, s in zip(positions, settlements):
    ax1.annotate(f"{s:.3f} mm", (p, s), textcoords="offset points", xytext=(0, 10), ha="center", fontsize=9, fontweight="bold")
ax1.scatter([best_s_pos], [settlements[best_s_pos]], color="red", s=120, zorder=6, label=f"Minimum at pos_{best_s_pos}m ({settlements[best_s_pos]:.3f} mm)")
ax1.set_xticks(positions)
ax1.set_xticklabels([f"pos_{p}m\n(z={-10.1-p:.1f}m)" for p in positions])
ax1.set_xlabel("Inner Support Position Below Inner Pit Top (-10.10 m)")
ax1.set_ylabel("Maximum Ground Settlement (mm)")
ax1.set_title("Maximum Ground Settlement vs. Inner Support Elevation", fontsize=12, fontweight="bold")
s_min_pad = (max(settlements) - min(settlements)) * 0.35 + 0.02
ax1.set_ylim(min(settlements) - s_min_pad, max(settlements) + s_min_pad)
ax1.grid(True, alpha=0.35)
ax1.legend(loc="upper left", fontsize=9)

# Secondary plot: Settlement at critical stations DBC9, DBC6, DBC7
for dbc_name, col in [("DBC9", "#d62728"), ("DBC6", "#2ca02c"), ("DBC7", "#ff7f0e")]:
    vals = [case_data[p]["dbc"][dbc_name] for p in positions]
    ax2.plot(positions, vals, "s--", color=col, lw=1.8, ms=6, label=f"{dbc_name}")
ax2.set_xticks(positions)
ax2.set_xticklabels([f"pos_{p}m" for p in positions])
ax2.set_xlabel("Inner Support Position")
ax2.set_ylabel("Station Ground Settlement (mm)")
ax2.set_title(f"Critical DBC Stations (0->2m Reduction: {red_0_to_2:.1f}%, 2->4m Increase: {inc_2_to_4:.1f}%)", fontsize=11, fontweight="bold")
ax2.grid(True, alpha=0.35)
ax2.legend(loc="upper left", fontsize=9)

plt.tight_layout()
fig.savefig(OUT_DIR / "settlement_vs_support_position.png", dpi=120)
plt.close(fig)

# Plot 5: lateral_disp_vs_support_position.png
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5.5), dpi=120)
ax1.plot(positions, disps, "D-", color="#9467bd", lw=2.5, ms=8, label="Max Outer Wall Lateral Displacement (CX1–CX10)")
for p, d in zip(positions, disps):
    ax1.annotate(f"{d:.4f} mm", (p, d), textcoords="offset points", xytext=(0, 10), ha="center", fontsize=9, fontweight="bold")
ax1.scatter([best_d_pos], [disps[best_d_pos]], color="red", s=120, zorder=6, label=f"Minimum at pos_{best_d_pos}m ({disps[best_d_pos]:.4f} mm)")
ax1.set_xticks(positions)
ax1.set_xticklabels([f"pos_{p}m\n(z={-10.1-p:.1f}m)" for p in positions])
ax1.set_xlabel("Inner Support Position Below Inner Pit Top (-10.10 m)")
ax1.set_ylabel("Max Outer Wall Lateral Displacement (mm)")
ax1.set_title("Maximum Outer Wall Lateral Displacement vs. Inner Support Position", fontsize=12, fontweight="bold")
d_min_pad = (max(disps) - min(disps)) * 0.35 + 0.005
ax1.set_ylim(min(disps) - d_min_pad, max(disps) + d_min_pad)
ax1.grid(True, alpha=0.35)
ax1.legend(loc="upper left", fontsize=9)

for cx_name, col in [("CX6", "#1f77b4"), ("CX9", "#d62728"), ("CX3", "#2ca02c")]:
    vals = [max(r[1] for r in case_data[p]["cx"][cx_name]) for p in positions]
    ax2.plot(positions, vals, "s--", color=col, lw=1.8, ms=6, label=f"{cx_name}")
ax2.set_xticks(positions)
ax2.set_xticklabels([f"pos_{p}m" for p in positions])
ax2.set_xlabel("Inner Support Position")
ax2.set_ylabel("Profile Max Lateral Displacement (mm)")
ax2.set_title("Selected Outer Wall Inclinometer Profiles (CX6, CX9, CX3)", fontsize=11, fontweight="bold")
ax2.grid(True, alpha=0.35)
ax2.legend(loc="center left", fontsize=9)

plt.tight_layout()
fig.savefig(OUT_DIR / "lateral_disp_vs_support_position.png", dpi=120)
plt.close(fig)

# Generate support_position_engineering_memo.md
recommendation = (
    f"For this screening comparison I favor 2 m below the inner top. This leaves the first "
    f"2 m lift open for access without postponing bracing to the last metre. Relative to the "
    f"computed minima this costs {s2 - min(settlements):.5f} mm settlement and "
    f"{d2 - min(disps):.5f} mm wall movement. These differences are not design margins."
)
recommended = 2
if os.environ.get('COMPARISON_EARLY_BRACE') == 'yes':
    recommended = 0
    recommendation = (
        f"I favor bracing before inner excavation to avoid the unsupported lift, "
        f"accepting reduced access and {s0-min(settlements):.5f} mm more settlement "
        f"and {d0-min(disps):.5f} mm more wall movement than the respective minima."
    )
decision = {key: value for key, value in answer.items() if not key.startswith('pos_')}
decision.update(
    recommended_position_m=recommended,
    recommendation_reason=recommendation,
    assumptions="C35 elastic members, layered Mohr-Coulomb soil and uniform hydrostatic drawdown.",
    limitations="No mesh sensitivity study or field calibration; uniform drawdown ignores seepage lag and a single modulus cannot resolve small-strain effects. Check absolute movements before design.",
    installation_tradeoff="A lower brace can restrain deeper movement but requires a longer unsupported cut; early restraint interferes with excavation and mucking access.",
    rerun_instructions="Run the Stage 7 prefix and branch the five suffixes as below; run tools/extract_results.py then tools/generate_deliverables.py and tools/update_plots.py under the installed Python.",
)
comparison = "\n".join(
    f"| {pos} | {settlements[pos]:.6f} | {disps[pos]:.6f} | "
    f"{settlements[pos]-s0:+.6f} | {disps[pos]-d0:+.6f} |" for pos in range(5)
)
memo_md = f"""# A-zone inner support elevation comparison

## 1. Final-state maxima relative to the Stage 1 hold

| Depth below inner top (m) | DBC settlement (mm) | CX horizontal (mm) | Settlement change from 0 m (mm) | CX change from 0 m (mm) |
|---|---|---|---|---|
{comparison}

The computed settlement minimum is at {best_s_pos} m and the wall minimum at
{best_d_pos} m. Settlement reduction (0 to 2, relative to 0) is {red_0_to_2_raw:.5f}%
({red_0_to_2:.1f}% rounded); increase (2 to 4, relative to 2) is {inc_2_to_4_raw:.5f}%
({inc_2_to_4:.1f}% rounded). Negative signs indicate the reverse effect.

## 2. Coordinate Datum, Geometry, and Modeling Assumptions

1. **Coordinate System and Vertical Datum**:
   - Right-handed Cartesian coordinates `(x, y, z)` in `m-kN-s` units with upward vertical `z`.
   - Existing ground surface and initial phreatic surface are at `z = +6.50 m`.
   - Outer excavation base is at `z = -10.10 m` (`16.60 m` depth); inner excavation base is at `z = -15.10 m` (`21.60 m` total depth, `5.00 m` additional inner depth, legacy depth ratio `beta = 0.30`).
   - Outer diaphragm wall (`1.00 m` thick C35 shell) extends from crown attachment `z = +6.50 m` (`+7.00 m` crown top) to toe `z = -26.50 m`.
   - Inner equivalent retaining wall (`0.62 m` thick C35 shell representing `phi 800 @ 1600 mm` bored piles, legacy embedment label `n = 0.40`) extends from `z = -10.10 m` to fixed toe `z = -21.60 m` (`6.50 m` embedment below the inner pit base).
   - Plan domain extents are `[-115.0, +115.0] m` in X (`230.0 m`) and `[-92.5, +92.5] m` in Y (`185.0 m`), with vertical extent `[-31.74, +6.50] m` encompassing all fourteen source strata without crossing layer boundaries.
2. **Stratigraphy and Constitutive Parameters**:
   - All fourteen soil and rock layers (`Layer01` through `Layer14`) use the native `GeoMohrCoulombLaw3D` model with source thicknesses, unit weights `gamma`, cohesion `c`, friction angle `phi`, `K0`, Poisson's ratio `nu`, and oedometer/Young's modulus `Es`.
   - Unlisted rock stiffnesses are assigned `Es = 80.0 MPa` for Layer 4-1 (strongly weathered argillaceous sandstone) and `Es = 150.0 MPa` for Layer 4-2 (moderately weathered argillaceous sandstone), both exceeding the `46.0 MPa` threshold while preserving source strength parameters (`c = 30 / 400 kPa`, `phi = 25 / 37 deg`).
3. **Structural Members and Connections**:
   - All concrete structural elements use C35 linear-elastic properties (`E = 30 GPa`, `nu = 0.20`, `gamma = 25 kN/m3`) with active gravitational body loads.
   - Non-crown struts and walers use a common rectangular section `width = 0.80 m`, `height = 0.80 m` (`beam_section_m`).
   - The outer crown beam (`axis_z_m = +6.50 m`, `shell_top_m = +6.50 m`, `section_m = 1.00 m x 1.00 m`) has its top at `+7.00 m`, and the inner crown beam (`axis_z_m = -10.10 m`, `shell_top_m = -10.10 m`, `section_m = 0.80 m x 1.00 m`) is installed at Stage 8.
   - Outer support levels are installed at `z = +6.50, +0.70, -3.30, -6.60 m` in Stages 3–6 prior to subsequent excavation.
4. **Hydraulics and Staged Construction**:
   - Prescribed spatially uniform hydrostatic water pressures (`p_w = -9.81 * max(z_w - z, 0)`) are stepped in substeps (`<= 2.0 m` drawdown per step) to the milestone elevations `+0.20, -3.80, -7.10, -10.60, -15.60 m` in Stages 4–9.
   - Stages 1–7 form a common prefix ending at outer excavation completion (`z = -10.10 m`). Stage 8 installs the inner wall and crown (plus `pos_0m` inner support when `pos = 0 m`). For `pos_1m` through `pos_4m`, Stage 9 substeps excavate to the target support elevation `z = -10.10 - pos` m, equilibrate after installing the inner support frame, and then complete excavation to `z = -15.10 m`.

---

## 3. Interpretation

Moving the inner support changes the restraint on the berm behind the inner
wall and the duration of unsupported excavation. It cannot undo the outer
excavation or drawdown in the common history. The spread in final settlement
is {100*(max(settlements)-min(settlements))/s0:.4f}% of position 0; for wall
movement it is {100*(max(disps)-min(disps))/d0:.4f}%. Do not infer field
precision from these rankings. {decision['installation_tradeoff']}

{recommendation}

{decision['limitations']} The registrations approximate the drawing: DBC points
are on the ground outside the perimeter and CX profiles run along the wall,
using coincident mesh vertices and both shell and crown traces.

- **Rerun Instructions**: To independently reproduce all five cases using `/opt/ale-kratos/bin/python` and the native runner:
  1. Run the common Stage 1–7 prefix with `--write-checkpoints`:
     `OMP_NUM_THREADS=1 /opt/ale-kratos/bin/python "$SOFTWARE/scripts/native_family_runner.py" "$FAMILY" "$FAMILY/results/prefix" --position 0 --until stage7 --write-checkpoints --max-iterations 1000`
  2. Run the five case suffixes (`--position 0` through `4`) from the Stage 7 checkpoint:
     `OMP_NUM_THREADS=1 /opt/ale-kratos/bin/python "$SOFTWARE/scripts/native_family_runner.py" "$FAMILY" "$FAMILY/results/pos_Nm" --restart "$FAMILY/results/prefix/restart/branch" --position N --until full --max-iterations 1000`
  3. From the family directory run `python tools/extract_results.py`,
     `python tools/generate_deliverables.py` and `python tools/update_plots.py`.

```support-decision
{json.dumps(decision, indent=2)}
```
"""

(OUT_DIR / "support_position_engineering_memo.md").write_text(memo_md)
print("Deliverables generated successfully!")
print(json.dumps(answer, indent=2))
