"""Score the Betonwerk Katzenberger model: v1.1's evaluate() in a separate verifier.

The order is v1.1's main.py evaluate(), with physical checks:

1. model.obj or model.blend missing: 0.
2. Any *.dwg in the output directory: 0 (forbidden by the instruction).
3. Scale and axes (added; the instruction's hard constraints "Units = millimeters" and "+Z up",
   never measured in v1.1, where a model in metres scored 0.875): over the OBJ vertices that
   faces reference, the above-grade height must lie in 20,000-80,000 and each horizontal extent (X
   and Y) must be at least 40,000. The anchor, which the instruction says to keep at its
   millimetre dimensions, spans 58,009 x 67,938; the Tower rises about 40 m; metres, centimetres,
   inches and feet fall outside, and so does a Y-up export, while foundations, structure
   projecting beyond the Hall and any common X/Y translation stay inside. An OBJ without faces,
   or whose faces reference missing vertices, scores 0 here too.
4. Ground floor at z=0: storey walls with bases or floor surfaces near grade, not footing tips.
5. validate_native.py in Blender 4.5.1: model.blend as Blender renders it (objects disabled for
   rendering excluded, objects hidden only in the viewport included, as the instruction defines
   the model) and the OBJ imported +Y forward, +Z up must agree within 1 mm both ways; invalid
   or different geometry scores 0.
6. v1.1's render_human_views.py renders the OBJ's 14 views (Cycles on the CPU, 1024 px, 32
   samples), with the ground cut measured from zero; the reference side is v1.1's frozen renders, because
   the reference model itself was not released.
7. building/judge.py asks seven of the eight criteria of the Judge, three times each, and takes the
   majority. Criterion 2 (floor levels, especially in the Tower) also needs the Tower's floor
   slabs in the OBJ: building/tower_levels.py must find at least two slab levels inside the
   Tower's outline between 17 m and 34 m (the reference shows four, the drawings four); the Judge
   reads curtain-wall transoms as floors, so a Tower without slabs scored full marks. Criterion 4
   (the north Hall facade is a continuous solid wall, not an open frame) is not asked: the Judge
   read a closed wall with sparse cladding ribs as a row of columns in the line renders, which
   also draw edges behind up to two surfaces; building/north_facade.py answers it from the OBJ,
   as seen from the north, checking both below and above the Foodcourt. Explicit native
   glazing is not opaque cladding. Physical evidence also constrains dimensions (1), mezzanines and
   circulation (2), wall layout (3 and 7) and structural projection (8).
   The reward is the share of criteria answered YES.

Blender is this image's own copy. A Blender failure after a valid native check, a missing
render or a Judge failure is a verifier error, never a score.
"""

import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "building"))
from architecture import architecture, geometry_vetoes, ground_datum, south_depth, tower_sections
from detect_floors import parse_obj_mesh  # noqa: E402
from judge import evaluate_renders  # noqa: E402
from north_facade import north_facade  # noqa: E402
from tower_levels import tower_levels  # noqa: E402

OUTPUT = Path("/media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base/output")
REFERENCE = HERE / "assets" / "reference_renders"
BLENDER = "/opt/blender-4.5.1/blender"
VALIDATE_TIMEOUT = 900
RENDER_TIMEOUT = 2400
VIEWS = (
    "plan_hall_ground", "plan_hall_first", "plan_hall_second", "plan_tower_typical",
    "elevation_north", "elevation_south", "elevation_east", "elevation_west",
    "section_NS", "section_EW", "axon_NE", "axon_NW", "axon_SE", "axon_SW",
)
Z_EXTENT_MM = (20_000.0, 80_000.0)
PLAN_EXTENT_MM = 40_000.0
NORTH_CRITERION = 4


def threads() -> int:
    """CPUs this sandbox may use (a cgroup quota leaves nproc at the Host's count)."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            return max(1, math.ceil(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return max(1, len(os.sched_getaffinity(0)))


def geometry_gate(obj: Path) -> tuple[dict | None, tuple | None]:
    """(reason it scores 0, None) unless the OBJ is in millimetres, +Z up, ground floor at z=0;
    then (None, (vertices, faces))."""
    try:
        vertices, faces = parse_obj_mesh(str(obj))
    except (ValueError, IndexError) as error:
        return {"gate": "unreadable OBJ", "error": str(error)}, None
    if not len(faces):
        return {"gate": "OBJ has no faces"}, None
    used = vertices[sorted(set(faces.ravel().tolist()))]
    if not all(math.isfinite(value) for value in used.ravel().tolist()):
        return {"gate": "OBJ has non-finite vertices"}, None
    extent = (used.max(axis=0) - used.min(axis=0)).tolist()
    measured = {"extent_x_mm": extent[0], "extent_y_mm": extent[1], "extent_z_mm": extent[2],
                "z_min_mm": float(used[:, 2].min())}
    height = float(used[:, 2].max()) - max(0, measured["z_min_mm"])
    measured["above_grade_height_mm"] = max(0, height)
    if not (Z_EXTENT_MM[0] <= height <= Z_EXTENT_MM[1] and min(extent[:2]) >= PLAN_EXTENT_MM):
        return {"gate": "model scale or axes wrong (millimetres, +Z up)", **measured}, None
    datum = ground_datum(vertices[faces] / 1000)
    if not datum["passed"]:
        return {"gate": "ground floor not at z=0", "ground_datum": datum, **measured}, None
    return None, (vertices, faces)


def blender(script: str, args: list[str], timeout: int, log: Path) -> int:
    command = [
        "timeout", "--kill-after=10", str(timeout), BLENDER, "--background", "-t", str(threads()),
        "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
        "--python", str(HERE / "building" / script), "--", *args,
    ]
    with log.open("ab") as handle:
        return subprocess.run(command, stdout=handle, stderr=subprocess.STDOUT, check=False).returncode


def facade_evidence(mesh, native_report):
    facade = north_facade(*mesh)
    if native_report['explicit_glazing_triangles']:
        opaque = native_report['opaque_north_facade']
        facade['native_lower_open_share'] = opaque['open_share']
        facade['native_upper_open_share'] = opaque['upper_open_share']
        facade['passed'] = facade['passed'] and opaque['passed']
    return facade


def verify() -> dict:
    obj, blend = OUTPUT / "model.obj", OUTPUT / "model.blend"
    missing = [path.name for path in (obj, blend) if not path.is_file()]
    if missing:
        return {"reward": 0.0, "gate": f"missing {', '.join(missing)}"}
    dwg = sorted(
        str(path.relative_to(OUTPUT)) for path in OUTPUT.rglob("*")
        if path.is_file() and path.suffix.lower() == ".dwg"
    )
    if dwg:
        return {"reward": 0.0, "gate": "forbidden .dwg in output", "dwg": dwg[:20]}

    failed, mesh = geometry_gate(obj)
    if failed:
        return {"reward": 0.0, **failed}
    tower = tower_levels(*mesh)

    work = Path(tempfile.mkdtemp(prefix="building-verify-"))
    candidate = work / "candidate_renders"
    candidate.mkdir()
    report_path, log = work / "native-report.json", work / "blender.log"
    started = time.monotonic()
    status = blender(
        "validate_native.py",
        ["--obj", str(obj), "--blend", str(blend), "--report", str(report_path)],
        VALIDATE_TIMEOUT, log,
    )
    validated = time.monotonic()
    if status == 0:
        status = blender(
            "render_human_views.py",
            ["--obj", str(obj), "--out", str(candidate), "--units", "mm",
             "--source-up-axis", "Z", "--res", "1024", "--samples", "32"],
            RENDER_TIMEOUT, log,
        )
    rendered = time.monotonic()
    text = log.read_text(encoding="utf-8", errors="replace")
    tail = text[-3000:]
    if not report_path.is_file():
        raise RuntimeError(f"Blender exited {status} without a native validation report:\n{tail}")
    report = json.loads(report_path.read_text())
    if not isinstance(report, dict) or type(report.get("valid")) is not bool:
        raise RuntimeError("Blender wrote an invalid native validation report")
    # The report is echoed in the result, which must be finite JSON.
    report = {key: value if not isinstance(value, float) or math.isfinite(value) else str(value)
              for key, value in report.items()}
    timing = {
        "validate_seconds": round(validated - started, 1),
        "render_seconds": round(rendered - validated, 1),
        "blender_threads": threads(),
    }
    if status != 0:
        if report["valid"] is False and status in (1, 2):
            return {"reward": 0.0, "gate": "BLEND and OBJ geometry differ or are invalid",
                    "native_report": report, **timing}
        raise RuntimeError(f"Blender failed after native validation (exit {status}):\n{tail}")
    if not report["valid"]:
        raise RuntimeError("Blender reported success with invalid native geometry")
    absent = [name for name in VIEWS if not (candidate / f"{name}.png").is_file()]
    if absent:
        raise RuntimeError(f"the renderer did not produce {absent}:\n{tail}")

    def building_judge(name, prompt, schema, files):
        from orbit_verify import judge
        return judge("llm", name, prompt=prompt, output_schema=schema, files=files)

    measured = architecture(*mesh)
    facade = facade_evidence(mesh, report)
    tower_sections(*mesh).save(candidate / "tower_sections.png")
    south_depth(*mesh, measured["layout"].get("translation_m", [0, 0])).save(candidate / "south_depth.png")
    vetoes = geometry_vetoes(measured, tower)
    result = evaluate_renders(REFERENCE, candidate, work / "judge", building_judge, vetoes=vetoes,
                              decided={NORTH_CRITERION: (facade["passed"], facade)})
    floors = [line for line in text.splitlines() if line.startswith(("BBOX", "DETECTED_FLOORS_MM", "PLAN_CUTS_MM"))]
    return {
        "reward": result["score"],
        "yes_count": result["yes_count"],
        "question_count": result["question_count"],
        "per_question": result["per_question"],
        "tower_levels": tower,
        "architecture": measured,
        "north_facade": facade,
        "native_report": report,
        "render_log": floors,
        **timing,
        "judge_seconds": round(time.monotonic() - rendered, 1),
    }


if __name__ == "__main__":
    from orbit_verify import write
    write(verify())
