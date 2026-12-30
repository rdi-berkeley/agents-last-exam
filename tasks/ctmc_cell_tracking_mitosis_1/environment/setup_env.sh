#!/usr/bin/env bash
# Pre-stage software and generic pretrained weights for an OFFLINE solving run.
# Run by the evaluation harness, WITH network, in the agent's workspace BEFORE the
# agent starts:   bash setup_env.sh [WORKSPACE]
# Creates WORKSPACE/env (Python 3.12 venv, CPU-only, pinned by requirements.lock),
# WORKSPACE/weights (generic public weights; none trained on CTMC) and WORKSPACE/env.sh.
# Downloads nothing from the CTMC dataset hosts.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WS="$(cd "${1:-.}" && pwd)"
cd "$WS"
PY="${PYTHON:-python3.12}"
command -v "$PY" >/dev/null || PY=python3
if command -v uv >/dev/null; then
  uv venv --python "$PY" env
  uv pip install --python env/bin/python -r "$HERE/requirements.lock" \
    --extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
else
  "$PY" -m venv env
  env/bin/pip install --upgrade pip
  env/bin/pip install -r "$HERE/requirements.lock" --extra-index-url https://download.pytorch.org/whl/cpu
fi
mkdir -p weights/ultralytics_cfg weights/cellpose weights/torch
[ "$HERE/ENVIRONMENT.md" -ef "$WS/ENVIRONMENT.md" ] || cp "$HERE/ENVIRONMENT.md" "$WS/ENVIRONMENT.md"
cat > env.sh <<EOS
# source this file: offline environment for the task
export PATH="$WS/env/bin:\$PATH"
export YOLO_CONFIG_DIR="$WS/weights/ultralytics_cfg"
export CELLPOSE_LOCAL_MODELS_PATH="$WS/weights/cellpose"
export TORCH_HOME="$WS/weights/torch"
export YOLO_OFFLINE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export CUDA_VISIBLE_DEVICES=""
EOS
. ./env.sh
env/bin/python - <<'PY'
import os, urllib.request
from ultralytics import YOLO
os.chdir("weights")
# Ultralytics generic COCO weights (detection + instance segmentation)
for m in ["yolo11n", "yolo11s", "yolo11m", "yolo11l", "yolo11n-seg", "yolo11s-seg", "yolo11m-seg",
          "yolov8n", "yolov8s", "yolov8m"]:
    YOLO(f"{m}.pt")
# fonts Ultralytics fetches lazily for plots
cfg = os.environ["YOLO_CONFIG_DIR"]
for f in ["Arial.ttf", "Arial.Unicode.ttf"]:
    urllib.request.urlretrieve(f"https://github.com/ultralytics/assets/releases/download/v0.0.0/{f}", os.path.join(cfg, f))
# Cellpose generalist models
from cellpose import models
for mt in ["cyto3", "cyto2", "nuclei"]:
    models.CellposeModel(gpu=False, model_type=mt)
# torchvision ImageNet backbones
import torchvision
torchvision.models.resnet50(weights="IMAGENET1K_V2"); torchvision.models.resnet18(weights="IMAGENET1K_V1")
torchvision.models.detection.fasterrcnn_resnet50_fpn_v2(weights="DEFAULT")
print("weights staged")
PY
ls -la weights weights/cellpose weights/torch/hub/checkpoints 2>/dev/null || true
