#!/usr/bin/env python3
"""Private PVT evaluation and reward calibration."""
import argparse
import json
import math
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# The grader measures with its own copy of the public tools: same testbench and measurement,
# with exact dimension arithmetic in check_netlist.py. The solver's tools are unchanged.
sys.path.insert(0, str(Path(__file__).resolve().parent / "vga_tools"))
from check_netlist import check, check_model_bins
from measure import GRID, PIN_NAMES, check_environment, run_point

HERE = Path(__file__).resolve().parent


def retention(value, limit):
    return min(1.0, max(0.0, 2.0 - value / limit))


def score_results(netlist, points, anchors):
    output = {"score": 0.0, "accuracy_frac": 0.0, "current_frac": 0.0,
              "current_efficiency_frac": 0.0, "netlist": netlist, "points": points,
              "gates": {"netlist": bool(netlist["ok"]),
                        "area": netlist.get("area_total_um2", math.inf) <= anchors["a_max"],
                        "all_points_simulate": False, "accuracy": False,
                        "pins": False, "power": False}}
    complete = (len(points) == len(GRID) and {tuple(point["c"]) for point in points} == set(GRID)
                and all(point["ok"] for point in points))
    if complete:
        complete = all(math.isfinite(point.get("bits", math.nan))
                       and math.isfinite(point.get("idd_ma", math.nan))
                       and point["idd_ma"] >= 0
                       and all(math.isfinite(point.get("pin_ua", {}).get(name, math.nan))
                               for name in PIN_NAMES) for point in points)
    output["gates"]["all_points_simulate"] = complete
    if complete:
        minimum = min(point["bits"] for point in points)
        mean_current = math.fsum(point["idd_ma"] for point in points) / len(GRID)
        max_pin = max(abs(point["pin_ua"][name]) for point in points for name in PIN_NAMES)
        output.update(min_bits=minimum, mean_idd_ma=mean_current, max_pin_ua=max_pin,
                      worst_point=min(points, key=lambda point: point["bits"])["c"])
        output["gates"].update(accuracy=minimum >= anchors["bits_gate"],
                               pins=max_pin < 5.0, power=mean_current <= anchors["i_max_ma"])
    output["passed_gates"] = all(output["gates"].values())
    area = netlist.get("area_total_um2", math.inf)
    output["quality_eligible"] = (netlist["ok"] and complete and output["gates"]["pins"]
                                  and math.isfinite(area) and area >= 0)
    if output["quality_eligible"]:
        accuracy = min(1.0, max(0.0, (minimum - anchors["b0"]) / (anchors["b1"] - anchors["b0"])))
        current = min(1.0, max(0.0, (anchors["i_max_ma"] - mean_current)
                              / (anchors["i_max_ma"] - anchors["i_ref_ma"])))
        factors = {"supply": retention(mean_current, anchors["i_max_ma"]),
                   "area": retention(area, anchors["a_max"])}
        quality = accuracy * factors["supply"] * factors["area"]
        output.update(accuracy_quality_frac=accuracy, quality_retention=factors,
                      accuracy_frac=quality, current_frac=current,
                      current_efficiency_frac=quality * current,
                      score=100 * quality * (0.7 + 0.3 * current))
    return output


def grade(ota, work, anchors, jobs=4):
    started = time.monotonic()
    ota, work = Path(ota).absolute(), Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    netlist = check(ota)
    points = []
    if netlist["ok"]:
        netlist = check_model_bins(netlist, check_environment())
    if netlist["ok"]:
        vectors = work / "vectors.json"
        subprocess.run([sys.executable, str(HERE / "vectors.py"), str(anchors["seed"]),
                        str(vectors), str(anchors["n_random"])], check=True, capture_output=True, timeout=60)
        with ThreadPoolExecutor(max_workers=min(16, max(1, jobs))) as executor:
            points = list(executor.map(lambda point: run_point(ota, work, vectors, point), GRID))
    result = score_results(netlist, points, anchors)
    result["elapsed_seconds"] = time.monotonic() - started
    (work / "score.json").write_text(json.dumps(result, indent=2, allow_nan=False))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ota", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("jobs", type=int, nargs="?", default=4)
    args = parser.parse_args()
    anchors = json.loads((HERE / "assets/anchors.json").read_text())
    result = grade(args.ota, args.work, anchors, args.jobs)
    print(json.dumps({key: value for key, value in result.items() if key not in ("points", "netlist")}, indent=2))


if __name__ == "__main__":
    main()
