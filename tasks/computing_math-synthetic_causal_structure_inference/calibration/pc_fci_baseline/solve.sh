#!/usr/bin/env bash
# Calibration case: an honest live baseline (causal-learn PC and FCI, lingam's DirectLiNGAM) that
# reads only the staged inputs and writes submission.json, run through the Task's Python wrapper.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base
"$base/software/python_causal_env.sh" -c 'import causallearn, lingam, matplotlib, numpy, scipy, sklearn, statsmodels; print("python", __import__("sys").version.split()[0], "numpy", numpy.__version__, "scipy", scipy.__version__, "lingam", lingam.__version__)'
exec "$base/software/python_causal_env.sh" "$here/baseline.py"
