#!/usr/bin/env bash
# Build-time check of the agent's runtime (run as the agent with a scratch HOME); see the Dockerfile.
set -euo pipefail
base=$1
cd "$HOME"

test ! -w "$base/input"
test ! -w "$base/input/forecast_output_template.csv"
test -w "$base/output"
grep -qx '## Evaluation' "$base/input/TASK_INSTRUCTIONS.md"
bash "$base/software/bootstrap_runtime.sh"
test "$(command -v python3)" = /usr/local/bin/python3
"$base/software/python_with_task_deps.sh" - "$base" <<'PY'
import os
import sys
from importlib.metadata import version

expected = {
    "numpy": "2.2.6", "pandas": "2.3.3", "python-dateutil": "2.9.0.post0", "pytz": "2026.1.post1",
    "six": "1.17.0", "tzdata": "2026.1", "scipy": "1.15.3", "statsmodels": "0.14.6",
    "patsy": "1.0.2", "scikit-learn": "1.7.2", "joblib": "1.5.3", "threadpoolctl": "3.6.0",
}
found = {name: version(name) for name in expected}
assert found == expected, found
assert os.path.realpath(sys.executable).startswith("/opt/python/"), sys.executable
assert sys.version_info[:2] == (3, 12), sys.version

import joblib
import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats
from sklearn.linear_model import HuberRegressor, Ridge

assert joblib.cpu_count() == 4, joblib.cpu_count()
base = sys.argv[1]
hist = pd.read_csv(f"{base}/input/historical_weekly_hospital_admissions_asof_2024-12-14.csv", dtype={"location": str})
us = hist[hist["location"] == "US"].sort_values("date")
assert len(us) == 150 and us["date"].iloc[-1] == "2024-12-14", (len(us), us["date"].iloc[-1])
y = np.log1p(us["value"].to_numpy()[-12:])
x = np.arange(len(y), dtype=float)
ols = sm.OLS(y, sm.add_constant(x)).fit()
glm = sm.GLM(us["value"].to_numpy()[-12:], sm.add_constant(x), family=sm.families.Poisson()).fit()
ridge = Ridge(alpha=1.0).fit(x[:, None], y)
huber = HuberRegressor().fit(x[:, None], y)
slope = stats.linregress(x, y).slope
assert abs(ols.params[1] - slope) < 1e-9 and np.isfinite(glm.params).all()
print(f"US weekly log growth {slope:.3f} (OLS {ols.params[1]:.3f}, Ridge {ridge.coef_[0]:.3f}, Huber {huber.coef_[0]:.3f})")
print("runtime ok:", ", ".join(f"{k} {v}" for k, v in found.items()))
PY
