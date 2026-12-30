#!/usr/bin/env bash
set -eo pipefail
source /opt/ros/jazzy/setup.bash
export TRACE_INPUT_DIR=/opt/trace/input
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
exec python3 verify.py
