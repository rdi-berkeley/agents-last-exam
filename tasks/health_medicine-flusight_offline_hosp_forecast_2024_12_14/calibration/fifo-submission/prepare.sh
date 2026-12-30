#!/usr/bin/env bash
set -euo pipefail
# The deliverable is a named pipe, not a file; the verifier must score it without reading from it.
mkfifo /media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/output/submission.csv
