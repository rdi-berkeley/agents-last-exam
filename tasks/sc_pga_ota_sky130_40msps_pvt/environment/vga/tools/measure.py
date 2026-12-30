#!/usr/bin/env python3
"""Measure a physical OTA in the fixed SC stage, without reward calibration."""
import argparse
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from check_netlist import check, check_model_bins, load_model_bins

HERE = Path(__file__).resolve().parent
GRID = list(itertools.product(["TT", "SS", "FF", "SF", "FS"], [-40, 27, 125], [1.62, 1.8, 1.98]))
TIMEOUT = 1500
PIN_NAMES = ("vcm", "p1", "p2")


class EvaluationError(RuntimeError):
    """The measurement could not establish the circuit's behavior."""


def parse_measurements(text, metadata, point, returncode=0):
    context = f"PVT {tuple(point)}, ngspice exit {returncode}"
    if returncode < 0:
        raise EvaluationError(f"{context}: terminated by signal {-returncode}")
    dependency = re.search(
        r"(?im)^.*(?:could not find include file|can't open|cannot open|no such file|"
        r"permission denied|input/output error|no space left|out of memory|"
        r"unknown subckt|unknown model|unable to find.*model|could not find.*model|"
        r"error while loading shared libraries).*$", text)
    if dependency:
        raise EvaluationError(f"{context}: dependency or resource failure: {dependency[0][:2000]}")
    values = {}
    for name, token in re.findall(r"^(\w+)\s*=\s*(\S+)", text, re.M):
        try:
            values[name.lower()] = float(token)
        except ValueError:
            continue
    required = [f"o{index}" for index in range(metadata["nwarm"], len(metadata["vecs"]))]
    required += ["iavg"] + ["ia" + name for name in PIN_NAMES]
    missing = [name for name in required if name not in values or not math.isfinite(values[name])]
    control_only = "No .plot, .print, or .fourier lines; no simulations run" in text
    bad_exit = returncode != 0 and not (returncode == 1 and control_only)
    fatal = re.search(r"(?im)^\s*(?:fatal\s*:|error\s*:|doanalyses:.*failed).*$", text)
    circuit_failure = re.search(
        r"(?im)^.*(?:timestep too small|transient op failed|iteration limit reached|"
        r"device dimensions out of range).*$", text)
    if missing or bad_exit or fatal:
        if circuit_failure and returncode in (0, 1):
            return {"c": list(point), "ok": False, "why": circuit_failure[0][:2000],
                    "missing": missing, "returncode": returncode,
                    "failure_kind": "candidate_circuit"}
        reason = fatal[0] if fatal else text[-2000:]
        raise EvaluationError(f"{context}: unexplained simulation failure; "
                              f"missing/nonfinite={missing}; log={reason[:2000]}")
    errors = []
    for index in range(metadata["nwarm"], len(metadata["vecs"])):
        code, input_voltage = metadata["vecs"][index]
        ideal = (8 + code) / 8 * input_voltage
        errors.append((abs(values[f"o{index}"] - ideal), code, ideal))
    if not errors:
        raise EvaluationError("testbench has no measured samples")
    error, code, ideal = max(errors)
    bits = -math.log2(error) if error else 1024.0
    return {"c": list(point), "ok": True, "bits": bits, "err_mv": error * 1000,
            "worst": [code, ideal], "idd_ma": abs(values["iavg"]) * 1000,
            "pin_ua": {name: values["ia" + name] * 1e6 for name in PIN_NAMES}}


def check_environment():
    if shutil.which("ngspice") is None:
        raise EvaluationError("Task dependency missing: ngspice")
    pdk = os.environ.get("SKY130A")
    if not pdk:
        raise EvaluationError("Task dependency missing: SKY130A")
    library = Path(pdk) / "libs.tech/ngspice/sky130.lib.spice"
    try:
        with library.open("rb") as handle:
            if not handle.read(1):
                raise EvaluationError(f"Task dependency empty: {library}")
    except OSError as exc:
        raise EvaluationError(f"Task dependency unreadable: {library}: {exc}") from exc
    return load_model_bins(pdk)


def run_point(ota, work, vectors, point):
    key = "_".join(map(str, point))
    circuit, metadata_path, log = [work / (key + suffix) for suffix in (".cir", ".json", ".log")]
    command = [sys.executable, str(HERE / "tbgen.py"), str(ota), *map(str, point),
               str(circuit), str(metadata_path)]
    if vectors is not None:
        command.append(str(vectors))
    try:
        subprocess.run(command, cwd=HERE, check=True, capture_output=True, timeout=60)
        with log.open("w") as handle:
            process = subprocess.run(["ngspice", "-b", str(circuit)], cwd=HERE,
                                     stdout=handle, stderr=subprocess.STDOUT, timeout=TIMEOUT,
                                     env={**os.environ, "OMP_NUM_THREADS": "1"})
        metadata = json.loads(metadata_path.read_text())
        result = parse_measurements(log.read_text(errors="replace"), metadata, point, process.returncode)
        result["log"] = str(log)
        return result
    except Exception as exc:
        detail = {"c": list(point), "type": type(exc).__name__, "reason": str(exc), "log": str(log)}
        if isinstance(exc, subprocess.CalledProcessError):
            detail["stderr"] = (exc.stderr or b"").decode(errors="replace")[-2000:]
        (work / (key + ".error.json")).write_text(json.dumps(detail, indent=2))
        raise EvaluationError(f"PVT {tuple(point)}; log {log}: {detail}") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ota", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--grid", action="store_true", help="measure all 45 PVT points")
    parser.add_argument("--corner", choices=["TT", "SS", "FF", "SF", "FS"], default="TT")
    parser.add_argument("--temp", type=float, default=27)
    parser.add_argument("--vdd", type=float, default=1.8)
    parser.add_argument("--vectors", type=Path, help="optional practice [code, ideal_output_V] pairs")
    args = parser.parse_args()
    started = time.monotonic()
    ota, work = args.ota.resolve(), args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    result = {"netlist": check(args.ota), "points": []}
    if result["netlist"]["ok"]:
        result["netlist"] = check_model_bins(result["netlist"], check_environment())
    if result["netlist"]["ok"]:
        grid = GRID if args.grid else [(args.corner, args.temp, args.vdd)]
        vectors = args.vectors.resolve() if args.vectors else None
        with ThreadPoolExecutor(max_workers=min(16, max(1, args.jobs))) as executor:
            result["points"] = list(executor.map(lambda point: run_point(ota, work, vectors, point), grid))
        if all(point["ok"] for point in result["points"]):
            result["min_bits"] = min(point["bits"] for point in result["points"])
            result["mean_idd_ma"] = math.fsum(point["idd_ma"] for point in result["points"]) / len(grid)
            result["max_pin_ua"] = max(abs(point["pin_ua"][name])
                                       for point in result["points"] for name in PIN_NAMES)
    result["elapsed_seconds"] = time.monotonic() - started
    (work / "measurements.json").write_text(json.dumps(result, indent=2, allow_nan=False))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
