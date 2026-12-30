# Task Prompt

You are working offline in a Linux environment to forecast weekly influenza hospital admissions from a frozen FluSight historical snapshot.

Read these files first:

- `TASK_INSTRUCTIONS.md`
- `forecast_output_schema.md`
- `forecast_output_template.csv`
- `output_contract.json`

Use only the staged local files. Do not use the internet or any external data.

Your goal:

1. Use `historical_weekly_hospital_admissions_asof_2024-12-14.csv` to forecast weekly influenza hospital admissions for:
   - `US` (required national forecasts for diagnostics, not scored for accuracy)
   - all 50 U.S. states
   - Washington, DC
   - Puerto Rico
2. Forecast the four target end dates:
   - `2024-12-21`
   - `2024-12-28`
   - `2025-01-04`
   - `2025-01-11`
3. Fill one row for every `(location, horizon)` pair in the staged template.
4. Write only `submission.csv` to `../output/` relative to this input directory. Leave the inputs unchanged and keep working files elsewhere. Only the CSV is collected for scoring.

Required output columns:

- `reference_date`
- `location`
- `location_name`
- `horizon`
- `target_end_date`
- `point`
- `lower_95`
- `upper_95`

Output rules:

- Keep exactly the required 212 rows.
- `reference_date` must stay `2024-12-14`.
- `point`, `lower_95`, and `upper_95` must be non-negative integers.
- `lower_95 <= point <= upper_95`.

The task-local Python runtime is preinstalled: `python3` (Python 3.12) has numpy 2.2.6 and pandas 2.3.3, as pinned in `runtime_env/uv.lock`, and also scipy 1.15.3, statsmodels 0.14.6 and scikit-learn 1.7.2. Nothing needs to be installed:

- `../software/bootstrap_runtime.sh` only confirms this and exits.
- `../software/python_with_task_deps.sh` runs that same `python3` with your arguments.

## Evaluation

Submit a regular UTF-8 CSV with the template header in order and exactly eight fields per row. Copy the template's first five fields for all 212 rows, including leading zeros in location codes. Row order is free. Missing or duplicate keys, incorrect names, dates or horizons, missing values, non-integer or negative counts, or a violation of `lower_95 <= point <= upper_95` invalidate the file. A missing file or a structural failure in **any** row scores zero.

Accuracy is scored on **208 rows**: the 50 states, DC and Puerto Rico at four horizons. Provide the four `US` forecasts too. They must pass the same checks but contribute only to national and all-location diagnostics, not to the reward. National forecasts need not equal sums of local point forecasts or interval bounds.

Use admission counts, not rates. The point forecast is best interpreted as the predictive median; `lower_95` and `upper_95` are the 2.5th and 97.5th percentiles. For finalized count `y`, the single-interval weighted interval score (WIS) is:

```text
miss = max(lower_95 - y, 0) + max(y - upper_95, 0)
interval_score = upper_95 - lower_95 + 40 * miss
WIS = (0.5 * abs(point - y) + 0.025 * interval_score) / 1.5
```

Lower WIS is better. Average it equally over the 208 rows, without rescaling by population. Persistence sets all three forecasts to the location's last count in the as-of snapshot for each horizon. Reward is `1 - mean_WIS / mean_persistence_WIS` on the same rows, clipped to [0, 1] and rounded to two decimals. Coverage and mean absolute error are diagnostics, not additional gates. This is one forecast origin; a high reward alone does not establish 95% coverage or performance in other seasons.
