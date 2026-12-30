You are working in a Linux environment to produce a FluSight-style offline influenza hospitalization forecast.

Visible task files:
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/task_prompt.md`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/output_contract.json`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/TASK_INSTRUCTIONS.md`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/forecast_output_schema.md`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/forecast_output_template.csv`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/historical_weekly_hospital_admissions_asof_2024-12-14.csv`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/locations.csv`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/source_provenance.md`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/runtime_env/pyproject.toml`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/runtime_env/uv.lock`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/software/bootstrap_runtime.sh`
- `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/software/python_with_task_deps.sh`

What you must do:
1. Read `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/task_prompt.md` and `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/output_contract.json` first.
2. Use the archived historical snapshot in `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input/historical_weekly_hospital_admissions_asof_2024-12-14.csv` to forecast weekly admission counts for all 53 locations and four target weeks. Give a point forecast (preferably the predictive median) and a central 95% prediction interval for each row.
3. Fill the staged template contract exactly and write one final file under `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/output`:
   - `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/output/submission.csv`
4. The staged Python environment is preinstalled: `python3` (Python 3.12) has numpy 2.2.6 and pandas 2.3.3, the versions `runtime_env/uv.lock` pins, and also scipy 1.15.3, statsmodels 0.14.6 and scikit-learn 1.7.2. Nothing needs to be materialized: `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/software/bootstrap_runtime.sh` only confirms this, and `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/software/python_with_task_deps.sh` runs that same `python3`.

Rules:
- Do not use the internet or external files.
- Do not modify files under `/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/input`.
- Write only the required `submission.csv` into the writable output directory. Keep working files elsewhere. Only this CSV is collected for scoring.

Evaluation:
- Submit a regular UTF-8 CSV with exactly eight fields per row. Keep the template header in order and all 212 distinct rows with the same codes (including leading zeros), names, horizons and dates. Row order is free. Use non-negative integers with `lower_95 <= point <= upper_95`. A missing file or a structural failure anywhere, including a `US` row, scores zero.
- Accuracy is scored on the 208 rows for the 50 states, DC and Puerto Rico, equally weighted. The four national (`US`) forecasts are required for the file contract and diagnostics only; their accuracy does not affect reward.
- Minimize mean single-interval weighted interval score (WIS) against finalized counts. Row WIS is `(20 × absolute point error + interval width + 40 × distance outside the interval) / 60`; distance is zero inside. Reward is `1 − mean WIS / persistence WIS`, clipped to [0, 1] and rounded to two decimals. Persistence repeats each location's last as-of count with a zero-width interval on the same scored rows. See `task_prompt.md` for details.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
