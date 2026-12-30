#!/usr/bin/env bash
# The task's Python runtime is preinstalled, so there is nothing to set up. v1.1's script ran
# `uv sync` over the network into input/runtime_env/.venv.
echo "The task runtime is preinstalled: python3 (Python 3.12) with numpy 2.2.6 and pandas 2.3.3 as pinned in input/runtime_env/uv.lock, plus scipy 1.15.3, statsmodels 0.14.6 and scikit-learn 1.7.2. Nothing to install."
exit 0
