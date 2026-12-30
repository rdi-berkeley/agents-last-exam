#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/output/code
cp assets/expert_reference_electrodes.csv /home/user/output/code/manual_selections.csv
cp regenerate.py run-code.sh scan_hashes.json /home/user/output/code/
mv /home/user/output/code/run-code.sh /home/user/output/code/run.sh
chmod +x /home/user/output/code/run.sh
cp method.md /home/user/output/method.md
bash /home/user/output/code/run.sh /home/user/dossier /home/user/output/electrodes.csv
