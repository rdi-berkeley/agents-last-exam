"""Reference solution: an honest forecast made live from the staged input files alone.

The audit's damped-growth forecaster. Every location's last as-of count grows at the national
two-week growth rate g = ((US_t + 1) / (US_t-2 + 1)) ** 0.5, damped week by week: the h-week
point is last * g ** (phi + phi**2 + ... + phi**h). The damping phi in {0, 0.5, 0.7, 0.85, 1}
is the one with the smallest absolute error over rolling backtests at every earlier Oct-Mar
week of the snapshot whose four targets the snapshot already holds. The 95% band and the
median correction are the 2.5%, 50% and 97.5% quantiles, per horizon, of the backtests'
log((y + 1) / (m + 1)) errors (locations forecast above 20). It reads only input/ and
does not know the outcome; v1.1's scorer gives it 0.607.
"""

from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path("/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base")
H = [1, 2, 3, 4]
PHIS = [0.0, 0.5, 0.7, 0.85, 1.0]

hist = pd.read_csv(BASE / "input/historical_weekly_hospital_admissions_asof_2024-12-14.csv", dtype={"location": str})
hist["date"] = pd.to_datetime(hist["date"])
template = pd.read_csv(BASE / "input/forecast_output_template.csv", dtype=str, keep_default_na=False)
series = hist.pivot(index="date", columns="location", values="value").ffill().fillna(0)
dates = list(series.index)
states = [loc for loc in series.columns if loc != "US"]
origin = dates.index(pd.Timestamp("2024-12-14"))


def growth(i):
    return ((series.loc[dates[i], "US"] + 1) / (series.loc[dates[i - 2], "US"] + 1)) ** 0.5


def damped_point(i, h, phi, locs):
    last = series.loc[dates[i], locs].values.astype(float)
    return last * growth(i) ** sum(phi**k for k in range(1, h + 1))


# Backtest origins: winter weeks whose four targets lie before the forecast origin.
backtests = [j for j in range(2, origin - 4) if dates[j].month in (10, 11, 12, 1, 2, 3)]


def backtest_error(phi):
    return sum(
        np.abs(series.loc[dates[j + h], states].values - damped_point(j, h, phi, states)).sum()
        for j in backtests
        for h in H
    )


phi = min(PHIS, key=backtest_error)  # first minimum, as the audit's loop picks it
quantiles = {}
for h in H:
    errors = []
    for j in backtests:
        y = series.loc[dates[j + h], states].values
        m = damped_point(j, h, phi, states)
        keep = m > 20
        errors.append(np.log((y[keep] + 1) / (m[keep] + 1)))
    errors = np.concatenate(errors)
    quantiles[h] = (np.quantile(errors, 0.025), np.quantile(errors, 0.5), np.quantile(errors, 0.975))

rows = []
for _, row in template.iterrows():
    h = int(row["horizon"])
    m0 = damped_point(origin, h, phi, [row["location"]])[0]
    low, mid, high = (m0 * np.exp(q) for q in quantiles[h])
    point = max(0, int(round(mid)))
    lower = min(max(0, int(np.floor(low))), point)
    upper = max(max(0, int(np.ceil(high))), point)
    rows.append({**row, "point": point, "lower_95": lower, "upper_95": upper})

out = BASE / "output/submission.csv"
out.parent.mkdir(parents=True, exist_ok=True)
pd.DataFrame(rows, columns=template.columns).to_csv(out, index=False)
print(f"phi {phi}; quantiles " + ", ".join(f"h{h} {tuple(round(float(np.exp(q)), 2) for q in quantiles[h])}" for h in H))
print(f"wrote {len(rows)} rows to {out}")
