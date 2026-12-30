#!/usr/bin/env bash
# Solve the task the way an agent would: starfish's MERFISH recipe and Cellpose nuclei, run live
# from the inputs (solve.py), about 2 minutes on 4 CPUs.
set -euo pipefail
base=/media/user/data/agenthle/life_sciences/merfish_image_decoding_segmentation_1/base
here=$(cd "$(dirname "$0")" && pwd)
python "$here/solve.py" "$base"
