#!/usr/bin/env bash
set -euo pipefail
env -u PATH /bin/bash -lc 'set -e; command -v lmp; command -v mpiexec; lmp -help >/dev/null'
python3 -c 'import lammps, numpy; assert numpy.__version__ == "1.26.4"; simulation=lammps.lammps(cmdargs=["-log","none","-screen","none"]); assert simulation.version() == 20240829; simulation.close()'
stage="$PWD"
mkdir -p /home/user/work/oracle-toolchain-check
cp /home/user/input/melt.data /home/user/work/oracle-toolchain-check/melt.data
(
  cd /home/user/work/oracle-toolchain-check
  timeout 180 mpiexec -n 16 lmp -var NPUSH 100 -var NEQ 10000 -var EQDUMP 10000 -in "$stage/assets/source/in.equil" -log smoke.log
)
cp assets/deliverables/* /home/user/output/
cp summary.txt /home/user/output/melt_summary.txt
