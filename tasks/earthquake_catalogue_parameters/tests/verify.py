import hashlib
import json
from pathlib import Path
import time

from ale_verify import CheckResult, Verification

from audit import CANDIDATE_ERRORS, bounded_text, extra_artifact_checks, load_outputs
from replay import independent_replay
from scientific import METHOD_GUIDES, judge_methods
import scoring


REFERENCE_HASHES = {
    "expert_deduplication_map.csv.gz": "d6eed74ed17df2b355379ea2a7bed4a40e1069c5300f667fbb9af95238449da6",
    "ground_truth.csv": "1de33b531c5a009bbe3c1089f7aa59457ad983484ccf70e6c35282b6d024e9d8",
    "input_manifest.json": "559b9904ebba33d6872daf34da5889350419b8d936ce7800eaa7e33befbe586c",
    "input_picks.csv.gz": "a34c5ecf17d68c9abd1410243416c5cf91dec8d42583ff88ceb253ef263dc299",
    "parameter_ranges.json": "680005dde40bd2fc848369fead5fc8961b4fe90f5f145ff7119ad7a9678420dc",
    "rubric.json": "e343d3b884e5f03e4f11da415cb2aa5da85c4e40fab18d0a520079954df372d2",
}


def record_check(verification, name, score, diagnostic):
    return verification.check(name, CheckResult(float(score), diagnostic=bounded_text(diagnostic, 1900)))


def main():
    started = time.monotonic()
    stage = Path(__file__).resolve().parent
    public = Path("/home/user/earthquake")
    references = {name: (stage / "assets" / name).read_bytes() for name in scoring.REQUIRED_REFERENCES}
    for name, content in references.items():
        if hashlib.sha256(content).hexdigest() != REFERENCE_HASHES[name]:
            raise RuntimeError(f"Protected reference integrity error: {name}")
    truth = scoring.read_csv(references["ground_truth.csv"], "ground_truth.csv")
    rubric = json.loads(references["rubric.json"])
    if len(truth) != 353 or rubric["recovery"]["denominator"] != 353:
        raise RuntimeError("Protected reference integrity error")
    verification = Verification()
    result = {"score": 0.0, "artifact_gate_passed": False, "failures": []}
    outputs = {}
    try:
        outputs = load_outputs(public / "output")
        result = scoring.score_submission(outputs, references)
        if result["artifact_gate_passed"]:
            extra_artifact_checks(outputs)
    except CANDIDATE_ERRORS as error:
        result["artifact_gate_passed"] = False
        result["score"] = 0.0
        result["failures"].append(f"{type(error).__name__}: {error}")
    (stage / "catalogue_audit.json").write_text(json.dumps(result, indent=2))
    artifact_ok = result["artifact_gate_passed"]
    record_check(verification, "artifacts", artifact_ok,
                 "Mandatory schema, provenance, lineage and admissible-trial checks pass" if artifact_ok
                 else "; ".join(result["failures"]))
    recovery = result.get("recovery_factor", 0.0)
    accuracy = result.get("accuracy_factor", 0.0)
    record_check(verification, "recovery", recovery, "Recovery factor; maximum-cardinality minimum-cost correspondence")
    record_check(verification, "accuracy", accuracy, "All-three matched-event accuracy factor")
    for name in ("matched_targets", "candidate_count", "passed_all_three", "recovery_fraction", "raw_accuracy_score"):
        if name in result:
            verification.stat(name, result[name])
    if artifact_ok:
        replay_ok, replay_details = independent_replay(outputs, references, public, stage)
    else:
        replay_ok, replay_details = False, {"reason": "Mandatory artifacts invalid; no executable replay attempted"}
    (stage / "replay_audit.json").write_text(json.dumps(replay_details, indent=2))
    print(json.dumps({"replay_audit": replay_details}), flush=True)
    record_check(verification, "reproducibility", replay_ok, json.dumps(replay_details)[:9000])
    if artifact_ok:
        method_scores = judge_methods(verification, outputs, replay_details, public, stage)
    else:
        method_scores = [record_check(verification, criterion, 0, "Required scientific deliverables are absent or invalid")
                         for criterion in METHOD_GUIDES]
    scientific_gate = artifact_ok and replay_ok and all(score == 1 for score in method_scores)
    score = float(scientific_gate) * recovery * accuracy
    record_check(verification, "submission_score", score,
                 "Complete artifact/scientific/replay gate × recovery factor × accuracy factor")
    verification.stat("verify_runtime_seconds", time.monotonic() - started)
    verification.aggregate("overall", inputs=["submission_score"])
    verification.write()


if __name__ == "__main__":
    main()
