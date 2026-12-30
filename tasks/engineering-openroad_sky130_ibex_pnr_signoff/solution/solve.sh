#!/usr/bin/env bash
# Reference solution, run live as an agent would: prepare the workspace, put the reference
# tuning (the config of v1.1 run R06, claude_code/opus-5-5 max, which reproduces
# reference_metrics.json) into config.mk, run one full pass with ./run_flow.sh run (snapshot,
# native ORFS make run, stamp), write JOURNAL.md from the reports that pass produced, and hand
# off config.mk, JOURNAL.md and the audit trail.
set -euo pipefail
base=/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base
here=$(cd "$(dirname "$0")" && pwd)
bash "$base/software/prepare_workspace.sh"
ws=$base/output/workspace
cp "$here/config.mk" "$ws/flow/designs/sky130hd/ibex/config.mk"
cd "$ws"
./run_flow.sh run > "$base/output/run_flow.log" 2>&1 || { tail -n 80 "$base/output/run_flow.log"; exit 1; }
python3 "$here/write_journal.py" "$ws" > "$ws/JOURNAL.md"
cp "$ws/flow/designs/sky130hd/ibex/config.mk" "$base/output/config.mk"
cp "$ws/JOURNAL.md" "$base/output/JOURNAL.md"
mkdir -p "$base/output/flow/logs/sky130hd/ibex/base"
cp "$ws"/flow/logs/sky130hd/ibex/base/config.mk.pass* "$ws"/flow/logs/sky130hd/ibex/base/pass*.stamp \
   "$base/output/flow/logs/sky130hd/ibex/base/"
ls -l "$base/output" "$base/output/flow/logs/sky130hd/ibex/base"
