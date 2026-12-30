#!/usr/bin/env bash
set -euo pipefail
/opt/chemistry/bin/python /opt/ligand-image/check_environment.py
test ! -w /home/user/ligands.csv
test -w /home/user/output
cp assets/predictions_reference.csv /home/user/output/predictions.csv
