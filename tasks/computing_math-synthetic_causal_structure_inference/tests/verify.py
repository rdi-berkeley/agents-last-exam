"""Score submission.json against the answer key in assets/reference.json (score_outputs.py).

The key is v1.1's generator answer key with the rebuild's dataset ids and variable names
(assets/mapping.json records the relabelling; the scorer does not read it). A separate verifier
reads only the collected submission.json. A missing, non-UTF-8 or non-JSON file scores 0, as in
v1.1.
"""

import json
from pathlib import Path

from orbit_verify import write
from score_outputs import constant_guess_scores, evaluate_submission_json

OUTPUT = Path("/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/output/submission.json")
reference = json.loads(Path("assets/reference.json").read_text(encoding="utf-8"))

try:
    submission = json.loads(OUTPUT.read_bytes().decode("utf-8"))
except FileNotFoundError:
    write({"reward": 0.0, "error": "submission.json is missing"})
except (OSError, UnicodeDecodeError, ValueError, RecursionError) as error:
    write({"reward": 0.0, "error": f"submission.json is not readable UTF-8 JSON: {type(error).__name__}"})
else:
    report = evaluate_submission_json(submission, reference)
    aggregate = report["aggregate"]
    write({
        "reward": aggregate["overall_score"],
        **aggregate,
        "constant_guess": constant_guess_scores(reference),
        "per_dataset": report["per_dataset"],
    })
