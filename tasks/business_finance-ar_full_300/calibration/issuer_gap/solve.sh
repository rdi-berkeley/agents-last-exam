#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=/media/user/data/agenthle/business_finance/ar_full_300/base/output
mkdir -p "$out"
cp "$here/assets/populated.xlsx" "$out/final_dataset.xlsx"
