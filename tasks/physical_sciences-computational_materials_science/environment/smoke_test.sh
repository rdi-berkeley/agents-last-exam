#!/usr/bin/env bash
# Build-time smoke test, run as the agent user with a scratch HOME: through v1.1's launcher the
# QE, MPI and BerkeleyGW programs start, python is the machine's Python 3.12 with its packages,
# kgrid.x runs, mpirun without -np starts one rank per CPU, and a four-rank pw.x SCF on the
# staged inputs converges, pw2bgw.x converts it and BerkeleyGW's degeneracy_check.x and
# wfn_rho_vxc_info.x read the result.
set -euo pipefail
base=$1
run() { bash "$base/software/launch_qe_bgw.sh" "$@"; }
work=$HOME/smoke
mkdir -p "$work" && cd "$work"

run pw.x -h < /dev/null > pw-version.txt 2>&1 || true
grep -q 'PWSCF v.6.7MaX' pw-version.txt
run mpirun --version | grep -q 'mpirun (Open MPI) 4.1.6'
run mpifort --showme:version
for tool in pw2bgw.x bands.x epsilon.cplx.x sigma.cplx.x inteqp.cplx.x kernel.cplx.x absorption.cplx.x kgrid.x eqp.py \
    degeneracy_check.x wfn_rho_vxc_info.x; do
  run bash -c "command -v $tool"
done
test "$(run bash -c 'command -v python')" = /usr/local/bin/python
run python -c 'import numpy, scipy, matplotlib, PIL; print("python", numpy.__version__, scipy.__version__, matplotlib.__version__, PIL.__version__)'
test "$(run mpirun hostname | wc -l)" = 8
test "$(command -v mpirun)" = /usr/local/bin/mpirun   # on PATH outside the wrappers too
test "$(mpirun hostname | wc -l)" = 8 && test "$(mpirun -np 2 hostname | wc -l)" = 2

cat > kgrid.in <<'K'
5 5 5
0.0 0.0 0.0
0.0 0.0 0.0
0.0 0.5 0.5
0.5 0.0 0.5
0.5 0.5 0.0
2
1 -0.125 -0.125 -0.125
1  0.125  0.125  0.125
0 0 0
.false.
.false.
.false.
K
run kgrid.x kgrid.in kgrid.out kgrid.log
grep -q 'K_POINTS crystal' kgrid.out
test "$(sed -n 2p kgrid.out | awk '{print $1}')" = 10

cp "$base/input/silicon/Si.UPF" .
cat > scf.in <<'IN'
&control
  calculation = 'scf', prefix = 'si', outdir = './tmp', pseudo_dir = './'
/
&system
  ibrav = 0, celldm(1) = 10.2631, nat = 2, ntyp = 1, ecutwfc = 12.0
/
&electrons
  conv_thr = 1.0d-8
/
ATOMIC_SPECIES
Si 28.086 Si.UPF
CELL_PARAMETERS alat
0.0 0.5 0.5
0.5 0.0 0.5
0.5 0.5 0.0
ATOMIC_POSITIONS crystal
Si -0.125 -0.125 -0.125
Si  0.125  0.125  0.125
K_POINTS automatic
2 2 2 1 1 1
IN
run mpirun -np 4 pw.x -in scf.in > scf.out
grep -q 'convergence has been achieved' scf.out
grep -q 'JOB DONE' scf.out
cat > pw2bgw.in <<'IN'
&input_pw2bgw
  prefix = 'si', outdir = './tmp', real_or_complex = 2
  wfng_flag = .true., wfng_file = 'WFN', wfng_kgrid = .true.
  wfng_nk1 = 2, wfng_nk2 = 2, wfng_nk3 = 2, wfng_dk1 = 0.5, wfng_dk2 = 0.5, wfng_dk3 = 0.5
/
IN
run pw2bgw.x -in pw2bgw.in > pw2bgw.out
test -s tmp/WFN
run degeneracy_check.x tmp/WFN > degeneracy.txt
run wfn_rho_vxc_info.x tmp/WFN > wfninfo.txt
echo "smoke test passed"
