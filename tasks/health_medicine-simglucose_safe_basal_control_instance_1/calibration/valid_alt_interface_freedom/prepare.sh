#!/usr/bin/env bash
set -euo pipefail
cd /media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/output/submission
test -f controller.py
cat >> controller.py <<'PY'

from dataclasses import dataclass as _fixture_dataclass

@_fixture_dataclass
class _ImportFixture:
    value: "float"
PY
