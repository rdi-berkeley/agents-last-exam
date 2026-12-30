import hashlib
import json
import math
import subprocess
import time
from pathlib import Path

import numpy as np
from ale_verify import CheckResult, Verification

import kerry_eval


CRITERIA = (
    "delivery", "tracking", "roto", "holdout", "exposure", "edit",
    "lower_third", "project", "native_masks", "finishing",
)


def criterion_scores(result):
    scores = dict.fromkeys(CRITERIA, 0.0)
    if not result.get("gates") or not all(result["gates"].values()) or not result.get("components"):
        return scores
    components = result["components"]
    scores["delivery"] = 1.0
    for name, component in (("tracking", "track"), ("roto", "roto"), ("holdout", "holdout"), ("exposure", "exposure")):
        scores[name] = components["composite"][component]
    for name in ("edit", "lower_third", "project"):
        scores[name] = components[name]["score"]
    scores["native_masks"] = float(result.get("roto_rule", {}).get("ok", False))
    scores["finishing"] = result["score"]
    for name, score in scores.items():
        if not math.isfinite(score) or not 0 <= score <= 1:
            raise RuntimeError(f"Invalid computed score: {name}={score}")
        scores[name] = round(float(score), 8)
    return scores


def preflight_reference(reference, inventory):
    manifest = json.loads(inventory.read_text())
    for filename, expected in manifest["files"].items():
        path = reference / filename
        if not path.is_file() or path.stat().st_size != expected["bytes"]:
            raise kerry_eval.ReferenceDataError(f"Missing or resized protected reference: {filename}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != expected["sha256"]:
            raise kerry_eval.ReferenceDataError(f"Changed protected reference: {filename}")
    return kerry_eval.validate_reference(reference)


def compact_evidence(value):
    if isinstance(value, dict):
        return {key: compact_evidence(item) for key, item in value.items()}
    if isinstance(value, list):
        if len(value) <= 16:
            return [compact_evidence(item) for item in value]
        return {
            "count": len(value),
            "failed_count": sum(isinstance(item, dict) and (item.get("pass") is False or item.get("ok") is False) for item in value),
            "first_eight": [compact_evidence(item) for item in value[:8]],
            "last_eight": [compact_evidence(item) for item in value[-8:]],
        }
    return json_scalar(value) if isinstance(value, np.generic) else value


def json_scalar(value):
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"Unsupported verification value: {type(value).__name__}")


def blender_healthcheck():
    result = subprocess.run(
        ["blender", "--factory-startup", "--disable-autoexec", "-b", "-t", "4",
         "--python-expr", "import bpy; assert bpy.app.version == (5, 0, 1); print('KERRY_BLENDER_OK')"],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode or "KERRY_BLENDER_OK" not in result.stdout:
        raise RuntimeError(f"Blender 5.0.1 installation failed health check: {result.stdout}\n{result.stderr}")


def run_probe(inputs, output, probe, script):
    started = time.monotonic()
    command = [
        "blender", "--factory-startup", "--disable-autoexec", "-b", "-t", "4",
        "--python-exit-code", "23", "--python", str(script), "--", str(inputs), str(probe),
        "37,400,363", ",".join(map(str, kerry_eval.MASK_CHECK_FRAMES)), str(output / "final.blend"),
    ]
    with (probe / "blender.log").open("w") as log:
        try:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=1800, check=True)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            raise kerry_eval.EvaluationError(f"Native probe failed; see {probe / 'blender.log'}: {exc}") from exc
    kerry_eval.read_probe(probe / "blend_probe.json")
    return time.monotonic() - started


def main():
    started = time.monotonic()
    stage = Path(__file__).resolve().parent
    inputs = Path("/home/user/base/input")
    output = Path("/home/user/base/output")
    reference = stage / "assets/reference"
    preflight_reference(reference, stage / "assets/reference_manifest.json")
    blender_healthcheck()
    probe = stage / "native-evidence"
    probe.mkdir(exist_ok=False)
    probe_seconds = 0.0
    intact = kerry_eval.input_integrity(inputs, reference)["ok"]
    if intact and (output / "final.blend").is_file() and (output / "kerry_kayak_master.mp4").is_file():
        probe_seconds = run_probe(inputs, output, probe, stage / "blend_probe.py")
    result = kerry_eval.evaluate(inputs, reference, output, probe)
    scores = criterion_scores(result)
    (stage / "scoring-report.json").write_text(json.dumps(result, indent=2, allow_nan=False, default=json_scalar))
    verification = Verification()
    components = result.get("components", {})
    evidence = {
        "delivery": {"gates": result.get("gates"), "reason": result.get("reason"), "replay": result.get("project_replay")},
        "tracking": components.get("composite"),
        "roto": components.get("composite", {}).get("roto"),
        "holdout": {key: components.get("composite", {}).get(key) for key in ("hard_holdout", "soft_holdout", "soft_alpha_mae")},
        "exposure": {key: components.get("composite", {}).get(key) for key in ("exposure", "brightness", "source_colour", "source_colour_frames")},
        "edit": components.get("edit"),
        "lower_third": components.get("lower_third"),
        "project": components.get("project"),
        "native_masks": result.get("roto_rule"),
        "finishing": {"score": result["score"], "qc_factor": result.get("qc_factor"), "cap": result.get("cap")},
    }
    for name, score in scores.items():
        verification.check(name, CheckResult(score, diagnostic=result.get("reason") or f"Deterministic {name} assessment", raw_value=compact_evidence(evidence[name])))
    verification.stat("native_probe_seconds", probe_seconds)
    verification.stat("verify_seconds", time.monotonic() - started)
    verification.aggregate("overall", inputs=["finishing"])
    verification.write()
    print(json.dumps({"scores": scores, "elapsed_seconds": time.monotonic() - started}))


if __name__ == "__main__":
    main()
