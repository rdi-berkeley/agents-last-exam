#!/usr/bin/env bash
set -euo pipefail
test -f assets/component-output/submission.json
rm -rf /home/user/output/source /home/user/output/runs
cp -R assets/component-output/. /home/user/output/
for relative in README.md docs/INTERFACE.md docs/task_contract.json; do
    cp "/home/user/software/project/$relative" "/home/user/output/source/$relative"
done
