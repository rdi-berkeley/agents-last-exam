#!/usr/bin/env bash
set -euo pipefail
source /opt/fleet/env.sh
stage="$(pwd)"
python3 "$stage/materialize.py" prepare
mkdir -p /home/user/component-build
cd /home/user/component-build
colcon build --base-paths /home/user/output/source/src --parallel-workers 4
cd /home/user/output/source
for mission in dev_1 dev_2; do
    python3 -m fleetbench.cli run --mission "/home/user/input/missions/$mission.json" --install /home/user/component-build/install --out "/home/user/output/runs/$mission"
    if [ ! -f "/home/user/output/runs/$mission/trial/trial.json" ]; then
        cat "/home/user/output/runs/$mission/trial.log"
        exit 1
    fi
done
python3 "$stage/materialize.py" report
