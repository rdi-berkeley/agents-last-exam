# Public Assets

- `task.md` — task statement for solvers
- `task_api.py` — exact controller observation protocol
- `submission_format.md` — required submission files and entrypoint
- `metadata_template.json` — required metadata schema
- `reference_controller.py` — intentionally weak baseline (it does not meet the safety rules)
- `train_episode_specs.json` — public training manifest
- `dev_episode_specs.json` — public development manifest
- `patient_split_public.json` — public patient split
- `metric_definitions.md` — metrics and catastrophic episodes
- `evaluate_public.py` — local public evaluator; it runs the controller through
  `../isolated_runner.py`, as the hidden evaluation does, and prints the reward

Example: `python evaluate_public.py --submission-dir <dir> --episodes train_episode_specs.json --jobs 4`
