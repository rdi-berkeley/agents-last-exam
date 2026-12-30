import csv
import hashlib
import json
import math
import sys
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import ScalarFormatter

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
    dbc_vals = {row["monitor"]: max(0.0, -row["u_m"][2] * 1000.0) for row in mon_data["stations"]}
    cx_profiles = {}
    for row in mon_data["profiles"]:
        name = row["monitor"]
        z = row["xyz_m"][2]
        ux_mm, uy_mm, uz_mm = [v * 1000.0 for v in row["u_m"]]
        dh_mm = math.hypot(ux_mm, uy_mm)
        cx_profiles.setdefault(name, []).append((z, dh_mm, ux_mm, uy_mm, uz_mm))
    max_s = max(dbc_vals.values())
    max_d = max(dh for prof in cx_profiles.values() for (_, dh, _, _, _) in prof)
    case_data[pos] = {"dbc": dbc_vals, "cx": cx_profiles, "max_settlement_mm": max_s, "max_disp_mm": max_d}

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

    ax_plan = fig.add_subplot(2, 2, 4)
    ax_plan.plot(outer_poly[:, 0], outer_poly[:, 1], "k-", lw=2.0, label="Outer Pit")
    ax_plan.plot(inner_poly[:, 0], inner_poly[:, 1], "m-", lw=1.8, label="Inner Pit")
    offsets = {
        "DBC1": (-14, 4), "DBC2": (-12, 4), "DBC3": (-10, 4), "DBC4": (-10, 4), "DBC5": (-10, 4),
        "DBC6": (5, -2), "DBC7": (5, -2), "DBC8": (-10, -10), "DBC9": (-10, -11), "DBC10": (-16, -11),
    }
    for i in range(1, 11):
        cx_pt = monitors[f"CX{i}"]
        dbc_pt = monitors[f"DBC{i}"]
        s_val = data["dbc"][f"DBC{i}"]
        ax_plan.scatter(cx_pt[0], cx_pt[1], c="blue", marker="s", s=35, zorder=5)
        ax_plan.annotate(f"CX{i}", (cx_pt[0], cx_pt[1]), textcoords="offset points", xytext=(4, 4), fontsize=7, color="blue")
        ax_plan.scatter(dbc_pt[0], dbc_pt[1], c="red", marker="^", s=40, zorder=5)
        ax_plan.annotate(f"DBC{i} ({s_val:.1f}mm)", (dbc_pt[0], dbc_pt[1]), textcoords="offset points", xytext=offsets[f"DBC{i}"], fontsize=6.5, color="darkred")
    ax_plan.set_xlim(-85, 88)
    ax_plan.set_ylim(-68, 66)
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

positions = [0, 1, 2, 3, 4]
settlements = [case_data[p]["max_settlement_mm"] for p in range(5)]
disps = [case_data[p]["max_disp_mm"] for p in range(5)]
best_s_pos = int(np.argmin(settlements))
best_d_pos = int(np.argmin(disps))

# Plot 4: settlement_vs_support_position.png
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5.5), dpi=120)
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
ax1.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
ax1.grid(True, alpha=0.35)
ax1.legend(loc="upper left", fontsize=9)

delta_s = [case_data[p]["dbc"]["DBC9"] - case_data[0]["dbc"]["DBC9"] for p in positions]
delta_s1 = [case_data[p]["dbc"]["DBC1"] - case_data[0]["dbc"]["DBC1"] for p in positions]
delta_s5 = [case_data[p]["dbc"]["DBC5"] - case_data[0]["dbc"]["DBC5"] for p in positions]
ax2.axhline(0.0, color="gray", ls=":", lw=1.0)
ax2.plot(positions, delta_s, "s-", color="#d62728", lw=2.0, ms=6, label="Δ DBC9 (South Wall)")
ax2.plot(positions, delta_s1, "^--", color="#2ca02c", lw=1.6, ms=6, label="Δ DBC1 (NW Wing)")
ax2.plot(positions, delta_s5, "o--", color="#ff7f0e", lw=1.6, ms=6, label="Δ DBC5 (NE Wall)")
ax2.set_xticks(positions)
ax2.set_xticklabels([f"pos_{p}m" for p in positions])
ax2.set_xlabel("Inner Support Position")
ax2.set_ylabel("Settlement Change Relative to pos_0m (mm)")
ax2.set_title("Relative Settlement Sensitivity (Δ Settle vs. pos_0m)", fontsize=11, fontweight="bold")
ax2.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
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
ax1.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
ax1.grid(True, alpha=0.35)
ax1.legend(loc="upper left", fontsize=9)

ax2.axhline(0.0, color="gray", ls=":", lw=1.0)
for cx_name, col, mk in [("CX6", "#1f77b4", "s"), ("CX9", "#d62728", "o"), ("CX3", "#2ca02c", "^")]:
    vals = [max(r[1] for r in case_data[p]["cx"][cx_name]) - max(r[1] for r in case_data[0]["cx"][cx_name]) for p in positions]
    ax2.plot(positions, vals, f"{mk}-", color=col, lw=2.0, ms=6, label=f"Δ {cx_name}")
ax2.set_xticks(positions)
ax2.set_xticklabels([f"pos_{p}m" for p in positions])
ax2.set_xlabel("Inner Support Position")
ax2.set_ylabel("Lateral Displacement Change Relative to pos_0m (mm)")
ax2.set_title("Relative CX Lateral Displacement Sensitivity (Δ vs. pos_0m)", fontsize=11, fontweight="bold")
ax2.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
ax2.grid(True, alpha=0.35)
ax2.legend(loc="upper left", fontsize=9)

plt.tight_layout()
fig.savefig(OUT_DIR / "lateral_disp_vs_support_position.png", dpi=120)
plt.close(fig)
print("Updated all plots successfully.")
