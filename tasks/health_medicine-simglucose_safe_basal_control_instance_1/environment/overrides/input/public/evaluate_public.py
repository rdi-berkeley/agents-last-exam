"""Evaluate a submission on a public manifest exactly as the hidden evaluation does.

Each episode runs the controller in its own process through ../isolated_runner.py, the runner
the hidden evaluation uses (which, unlike here, also runs it under an account of its own, a
different one for each of the 8 episodes it runs at a time, and runs its episodes in a random
order). The printed summary has the safety gates (eligible_for_ranking) and the reward the
hidden evaluation would give on these episodes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from benchmark_core import (
    aggregate_results,
    eligibility,
    failed_gates,
    load_episode_specs,
    results_to_jsonable,
    reward,
    run_episodes,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--submission-dir",
        type=Path,
        required=True,
        help="Submission directory, absolute or relative to your current working directory.",
    )
    parser.add_argument(
        "--episodes",
        type=Path,
        default=PACKAGE_ROOT / "public" / "dev_episode_specs.json",
        help="Episode manifest to evaluate.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PACKAGE_ROOT / "public_dev_summary.json",
        help="Where to write the JSON summary.",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="Episodes to run at the same time (each uses about one CPU).",
    )
    parser.add_argument(
        "--show-controller-output",
        action="store_true",
        help="Pass what the controller prints to stderr (the hidden evaluation discards it).",
    )
    args = parser.parse_args()

    specs = load_episode_specs(args.episodes)
    scoring_cfg = yaml.safe_load((PACKAGE_ROOT / "scoring_config.yaml").read_text())
    results = run_episodes(
        args.submission_dir, specs, jobs=args.jobs, show_controller_output=args.show_controller_output
    )
    summary = aggregate_results(results)
    summary["eligible_for_ranking"] = eligibility(summary, scoring_cfg)
    summary["failed_gates"] = failed_gates(summary, scoring_cfg)
    summary["reward"] = reward(summary, scoring_cfg)

    payload = {
        "summary": summary,
        "episodes": results_to_jsonable(results),
    }
    args.output.write_text(json.dumps(payload, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
