# /// script
# requires-python = ">=3.11"
# dependencies = ["huggingface_hub>=0.30"]
# ///
"""Download the assets of ALE v1.5 tasks into this checkout.

    uv run scripts/pull_assets.py TASK [TASK ...]
    uv run scripts/pull_assets.py --all

The dataset is public, so no login is needed. Set HF_TOKEN for higher rate limits.
"""

import argparse
import csv
from pathlib import Path

from huggingface_hub import snapshot_download

ROOT = Path(__file__).resolve().parent.parent
DATASET = "agents-last-exam/agents-last-exam-1.5-assets"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tasks", nargs="*", metavar="TASK", help="folder names below tasks/")
    parser.add_argument("--all", action="store_true", help="download every task (about 41 GB)")
    args = parser.parse_args()
    with (ROOT / "metadata/tasks.csv").open(encoding="utf-8", newline="") as stream:
        manifest = {row["task"]: row for row in csv.DictReader(stream)}
    names = list(manifest) if args.all else [Path(name).name for name in args.tasks]
    if not names or set(names) - set(manifest):
        parser.error(f"unknown or missing task names: {sorted(set(names) - set(manifest))}")
    revision = (ROOT / "metadata/assets-revision.txt").read_text().strip()
    snapshot_download(
        DATASET,
        repo_type="dataset",
        revision=revision,
        local_dir=ROOT,
        allow_patterns=[f"tasks/{name}/**" for name in names],
    )
    # The Hub API does not keep executable bits, so restore the recorded ones.
    for line in (ROOT / "metadata/assets-executable.txt").read_text(encoding="utf-8").splitlines():
        if line.split("/")[1] in names:
            (ROOT / line).chmod(0o755)
    for name in names:
        task = ROOT / "tasks" / name
        roots = [task / stage / "assets" for stage in ("environment", "tests", "solution", "validation")]
        roots += task.glob("calibration/*/assets")
        files = [path for root in roots for path in root.rglob("*") if path.is_file()]
        found = (len(files), sum(path.stat().st_size for path in files))
        expected = (int(manifest[name]["asset_files"]), int(manifest[name]["asset_bytes"]))
        if found != expected:
            raise SystemExit(f"{name}: found {found} (files, bytes), expected {expected}")
        print(f"{name}: {found[0]} files, {found[1]:,} bytes")


if __name__ == "__main__":
    main()
