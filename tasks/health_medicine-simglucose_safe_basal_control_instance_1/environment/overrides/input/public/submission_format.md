# Submission Format

A valid **submission directory** must contain:

- `controller.py`
- `metadata.json`

For public evaluation, `--submission-dir` accepts an absolute path or a path relative to
the directory where you invoke the evaluator. From `base/input/public/`, for example,
use `--submission-dir ../../output/submission` to check the required final location.

## controller.py requirement

`controller.py` must expose either:

- `build_controller()`, returning an object with `reset()` and `act(obs)`, or
- a `SubmissionController` class implementing `reset()` and `act(obs)`

The evaluator creates a **fresh controller instance per episode**, in a new process
(`../isolated_runner.py`): `python -I` started in the task directory (`base/`), with
`public.task_api` importable. Locate your own files relative to `__file__`. The process has no
network, an address space of at most 1.5 GiB, and a new, empty `$HOME` and `$TMPDIR` that are
deleted after the episode; in the hidden evaluation, which runs 8 episodes at a time, in a
random order, each controller under an account of its own, it can write nowhere else, and
what it prints is discarded.

## metadata.json required fields

- `method_name`
- `authoring_strategy`
- `uses_learning`
- `external_dependencies`
- `notes`

`external_dependencies` must be a JSON list.
`uses_learning` must be a JSON boolean.

## Optional files

- `assets/*`
- `report.md`
- `training_code/*`

No extra packages are available beyond the preinstalled runtime (`python`, see
`../runtime_env/pyproject.toml`). Any extra code needed by `controller.py` should be vendored into the submission directory or otherwise available in that environment.
