#!/usr/bin/env bash
# Reference solution: the whole silicon GW chain run live through v1.1's launcher (run_gw.sh:
# QE SCF and NSCF, pw2bgw, epsilon, sigma and inteqp at 5x5x5, 10 Ry, 39 bands), about two
# minutes on four MPI ranks.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
bash "$here/run_gw.sh" /media/user/data/agenthle/physical_sciences/computational_materials_science/base "$HOME/silicon-gw"
