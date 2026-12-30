# Task metadata

| File | Contents |
|:---|:---|
| [`tasks.csv`](tasks.csv) | Title, field, resources, time limit, network mode, judge use and asset size of each task |
| `assets-revision.txt` | Revision of the [asset dataset](https://huggingface.co/datasets/agents-last-exam/agents-last-exam-1.5-assets) that matches these tasks |
| `assets-executable.txt` | Asset files that must be executable, restored by [`scripts/pull_assets.py`](../scripts/pull_assets.py) |

In `tasks.csv`, `release_digest` is Orbit's digest of the task source published here, and `digest` that of the internal version it came from. Where they differ, only metadata, keywords or comments in `task.toml` changed. Neither digest covers the assets.

`calibration_cases` counts the submissions with a known expected score that ship with a task. For the 94 new tasks this is a single case, the untouched starting state, which should score zero. Its result has not been rechecked on Orbit for every task.
