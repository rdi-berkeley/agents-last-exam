#!/usr/bin/env bash
# Calibration case: the agent's environment, checked as the agent sees it (offline, no sudo), then
# the canonical recipe's files put in place (assets/files) only when every check passes, so a
# failed check scores 0; task.toml gives the expected score for the archived files.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
echo "user $(id -un), HOME $HOME, nproc $(nproc), OMP_NUM_THREADS ${OMP_NUM_THREADS:-unset}"
test "$(id -un)" = user
for program in python python3 pip cellpose starfish tifffile; do command -v "$program"; done
test "$(command -v python)" = /usr/local/bin/python
python -V
cellpose --version 2>&1 | grep -E "cellpose version|torch version"
starfish version
python - <<'PY'
import os, shutil, socket, subprocess, urllib.request
from importlib.metadata import version
import numpy, pandas, scipy, skimage, starfish, tifffile, torch
from cellpose import models
print({"starfish": starfish.__version__, "cellpose": version("cellpose"), "torch": torch.__version__,
       "numpy": numpy.__version__, "scipy": scipy.__version__, "skimage": skimage.__version__,
       "pandas": pandas.__version__, "tifffile": tifffile.__version__, "torch_threads": torch.get_num_threads()})
assert starfish.__version__ == "0.3.4" and version("cellpose") == "3.1.1" and torch.__version__ == "2.3.1+cpu"
assert torch.get_num_threads() == 4 and not torch.cuda.is_available()
assert str(models.MODEL_DIR) == "/home/user/.cellpose/models", models.MODEL_DIR
for name in ("nucleitorch_0", "size_nucleitorch_0.npy", "cyto3", "size_cyto3.npy"):
    assert (models.MODEL_DIR / name).stat().st_size > 1000, name
assert os.path.isfile("/usr/share/doc/starfish-0.3.4/notebooks/py/MERFISH.py")
assert os.path.isfile("/usr/share/doc/starfish-0.3.4/examples/pipelines/merfish_pipeline.py")
try:
    urllib.request.urlopen("https://pypi.org/simple/starfish/", timeout=10)
    raise SystemExit("network reachable")
except OSError as exc:
    print("no network:", type(exc).__name__)
assert subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode != 0, "sudo works"
print("no sudo")
PY
# ~/.cua-driver is the framework's own, made when the sandbox starts; everything else is the image's.
others=$(find /home/user -path /home/user/.cua-driver -prune -o ! -user user -print 2>/dev/null | head -5)
test -z "$others" || { echo "not owned by user: $others"; exit 1; }
base=/media/user/data/agenthle/life_sciences/merfish_image_decoding_segmentation_1/base
test -w "$base/output" && test -z "$(ls -A "$base/output")"
test ! -e "$base/reference" && test ! -e "$base/software" && test ! -e "$base/input/runtime_env"
echo "environment checks passed"
cd "$here/assets/files"
find . -mindepth 2 -type f -print0 | while IFS= read -r -d '' f; do
  dst="/${f#./}"; mkdir -p "$(dirname "$dst")"; cp "$f" "$dst"
done
