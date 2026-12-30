#!/usr/bin/env bash
# The reference solution forecasts live from input/ (solve.py) through the staged wrappers, as an
# agent would run them; it copies no answer.
set -euo pipefail
software=/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/software
bash "$software/bootstrap_runtime.sh"
"$software/python_with_task_deps.sh" -c 'import numpy, pandas, scipy, statsmodels, sklearn; print("numpy", numpy.__version__, "pandas", pandas.__version__, "scipy", scipy.__version__, "statsmodels", statsmodels.__version__, "scikit-learn", sklearn.__version__)'
exec "$software/python_with_task_deps.sh" "$(dirname "$0")/solve.py"
