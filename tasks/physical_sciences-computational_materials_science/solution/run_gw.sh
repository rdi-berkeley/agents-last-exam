#!/usr/bin/env bash
# Reference solution: the silicon LDA -> G0W0 (GPP) -> inteqp chain at the instruction's settings,
# run live through v1.1's launcher, then the deliverables. About two minutes on 4 MPI ranks.
#   QE: LDA (the staged Si.UPF), the staged cell, ecutwfc 25 Ry, 4x4x4 shifted SCF grid;
#       WFN on the 5x5x5 unshifted grid (kgrid.x, irreducible, 50 bands), WFNq shifted 0.001 b3,
#       WFN_fi on the path L-Gamma-X-W-K-Gamma (187 points, 10 bands).
#   BerkeleyGW: epsilon 10 Ry / 39 bands; sigma (GPP) at the 10 irreducible k-points, bands 1-8,
#       39 bands; inteqp of Sigma's eqp1.dat onto the path, 4 valence and 4 conduction bands.
# Knobs (environment, for variants): ECUT NK NB ESC (exact_static_ch) SCFK SIGMA_K (all|gamma)
# NP, and OUT (the deliverable directory; empty: no deliverables).
# usage: run_gw.sh <task base dir> <work dir>
set -euo pipefail
base=$1
work=$2
ECUT=${ECUT:-25}; NK=${NK:-5}; NB=${NB:-39}; ESC=${ESC:-0}; SCFK=${SCFK:-4 4 4 1 1 1}
SIGMA_K=${SIGMA_K:-all}; NP=${NP:-4}; OUT=${OUT-$base/output/silicon}
run() { bash "$base/software/launch_qe_bgw.sh" "$@"; }
mpi() { run mpirun -np "$NP" "$@"; }
stamp() { echo "[$(date +%H:%M:%S)] $*"; }

mkdir -p "$work" && cd "$work"
cp "$base/input/silicon/Si.UPF" .

# The staged POSCAR: a = 5.431 A fcc cell, two atoms at -/+(1/8, 1/8, 1/8) (direct).
read -r -d '' cell <<'C' || true
CELL_PARAMETERS angstrom
  0.000000000  2.715500000  2.715500000
  2.715500000  0.000000000  2.715500000
  2.715500000  2.715500000  0.000000000
ATOMIC_SPECIES
  Si  28.086  Si.UPF
ATOMIC_POSITIONS crystal
  Si  -0.125000000  -0.125000000  -0.125000000
  Si   0.125000000   0.125000000   0.125000000
C
pw_input() {  # calculation nbnd K_POINTS-block
  local extra=""; [ "$1" != scf ] && extra="  diago_full_acc = .true."
  cat <<IN
&control
  calculation = '$1', prefix = 'si', outdir = './tmp', pseudo_dir = '$work'
/
&system
  ibrav = 0, nat = 2, ntyp = 1, ecutwfc = $ECUT${2:+, nbnd = $2}
/
&electrons
  conv_thr = 1.0d-10
$extra
/
$cell
$3
IN
}
kgrid() {  # name dq3 -> kgrid.x on the NK^3 unshifted grid (Cartesian alat units, a = 5.431 A)
  cat > "$1.kgrid.in" <<K
$NK $NK $NK
0.0 0.0 0.0
0.0 0.0 $2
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
  run kgrid.x "$1.kgrid.in" "$1.kgrid.out" "$1.kgrid.log" > /dev/null
}
nscf() {  # dir nbnd K_POINTS-file pw2bgw-file nk dk3 [extra pw2bgw lines]
  mkdir -p "$1" && cp -r scf/tmp "$1/"
  pw_input bands "$2" "$(cat "$3")" > "$1/pw.in"
  local kg=".true."; [ "$5" = 0 ] && kg=".false."
  cat > "$1/pw2bgw.in" <<P
&input_pw2bgw
  prefix = 'si', outdir = './tmp', real_or_complex = 2
  wfng_flag = .true., wfng_file = '$4', wfng_kgrid = $kg
  wfng_nk1 = $5, wfng_nk2 = $5, wfng_nk3 = $5, wfng_dk1 = 0.0, wfng_dk2 = 0.0, wfng_dk3 = $6
${7:-}
/
P
  (cd "$1" && mpi pw.x -in pw.in > pw.out && run pw2bgw.x -in pw2bgw.in > pw2bgw.out)
  grep -q 'JOB DONE' "$1/pw.out"
  rm -rf "$1/tmp/si.save/wfc"* "$1"/tmp/si.wfc*
}

stamp "scf (ecutwfc $ECUT Ry, $SCFK)"
mkdir -p scf
pw_input scf "" "K_POINTS automatic
$SCFK" > scf/scf.in
(cd scf && mpi pw.x -in scf.in > scf.out)
grep -q 'convergence has been achieved' scf/scf.out

kgrid wfn 0.0
kgrid wfnq 0.001
# the high-symmetry path L - Gamma - X - W - K - Gamma (crystal coordinates of the staged cell)
cat > path.k <<'K'
K_POINTS crystal_b
6
0.500 0.500 0.500 40
0.000 0.000 0.000 50
0.500 0.000 0.500 25
0.500 0.250 0.750 18
0.375 0.375 0.750 53
0.000 0.000 0.000 1
K
stamp "wavefunctions (${NK}x${NK}x${NK})"
nscf wfn 50 wfn.kgrid.out WFN "$NK" 0.0 "  rhog_flag = .true., rhog_file = 'RHO'
  vxc_flag = .true., vxc_file = 'vxc.dat', vxc_diag_nmin = 1, vxc_diag_nmax = 8
  vxc_offdiag_nmin = 0, vxc_offdiag_nmax = 0"
nscf wfnq 8 wfnq.kgrid.out WFNq "$NK" 0.001
nscf wfn_path 10 path.k WFN_fi 0 0.0

stamp "epsilon"
mkdir -p eps && cd eps
ln -sf ../wfn/tmp/WFN WFN; ln -sf ../wfnq/tmp/WFNq WFNq
{
  echo "epsilon_cutoff 10.0"
  echo "number_bands $NB"
  echo "degeneracy_check_override"
  echo "begin qpoints"
  echo "  0.000000000  0.000000000  0.001000000  1.0  1"
  awk 'NR>2 && NF>=4 && !($1==0 && $2==0 && $3==0) {printf "  %s  %s  %s  1.0  0\n", $1, $2, $3}' ../wfn.kgrid.out
  echo "end"
} > epsilon.inp
mpi epsilon.cplx.x > epsilon.out 2>&1
test -s eps0mat && test -s epsmat
cd "$work"

stamp "sigma"
mkdir -p sig && cd sig
ln -sf ../wfn/tmp/WFN WFN_inner; ln -sf ../wfn/tmp/RHO RHO; ln -sf ../wfn/tmp/vxc.dat vxc.dat
ln -sf ../eps/eps0mat eps0mat; ln -sf ../eps/epsmat epsmat
{
  echo "screened_coulomb_cutoff 10.0"
  echo "number_bands $NB"
  echo "band_index_min 1"
  echo "band_index_max 8"
  echo "degeneracy_check_override"
  echo "exact_static_ch $ESC"
  echo "begin kpoints"
  if [ "$SIGMA_K" = gamma ]; then
    echo "  0.000000000  0.000000000  0.000000000  1.0"
  else
    awk 'NR>2 && NF>=4 {printf "  %s  %s  %s  1.0\n", $1, $2, $3}' ../wfn.kgrid.out
  fi
  echo "end"
} > sigma.inp
mpi sigma.cplx.x > sigma.out 2>&1
test -s eqp1.dat && test -s sigma_hp.log
cd "$work"
[ "$SIGMA_K" = gamma ] && { stamp "done (Sigma at Gamma only)"; exit 0; }

stamp "inteqp"
mkdir -p int && cd int
ln -sf ../wfn/tmp/WFN WFN_co; ln -sf ../wfn_path/tmp/WFN_fi WFN_fi; ln -sf ../sig/eqp1.dat eqp_co.dat
printf "number_val_bands_coarse 4\nnumber_cond_bands_coarse 4\nnumber_val_bands_fine 4\nnumber_cond_bands_fine 4\nuse_symmetries_coarse_grid\nno_symmetries_fine_grid\n" > inteqp.inp
mpi inteqp.cplx.x > inteqp.out 2>&1
test -s bandstructure.dat && test -s eqp.dat
cd "$work"
[ -n "$OUT" ] || { stamp "done (no deliverables)"; exit 0; }

stamp "deliverables"
mkdir -p "$OUT/inputs/qe" "$OUT/inputs/bgw"
cp int/bandstructure.dat int/eqp.dat sig/eqp1.dat sig/sigma_hp.log "$OUT/"
cp scf/scf.in "$OUT/inputs/qe/"
for d in wfn wfnq wfn_path; do
  mkdir -p "$OUT/inputs/qe/$d"; cp $d/pw.in $d/pw2bgw.in "$OUT/inputs/qe/$d/"
done
cp wfn.kgrid.in wfnq.kgrid.in path.k "$OUT/inputs/qe/"
cp eps/epsilon.inp sig/sigma.inp int/inteqp.inp "$OUT/inputs/bgw/"
run python - "$OUT" <<'PY'
import sys
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

out = Path(sys.argv[1])
rows = np.loadtxt(out / "bandstructure.dat")
bands = sorted({int(b) for b in rows[:, 1]})
first = rows[rows[:, 1] == bands[0]]
k = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(first[:, 2:5], axis=0), axis=1))])
vbm_mf = rows[rows[:, 1] == 4, 5].max()
vbm_qp = rows[rows[:, 1] == 4, 6].max()
valence = rows[rows[:, 1] == 4]
conduction = rows[rows[:, 1] == 5]
summary = ["Finite benchmark estimates on the delivered path; Cartesian coordinates in bohr^-1."]
gaps = []
for method, column in (("LDA", 5), ("G0W0", 6)):
    maximum = valence[valence[:, column].argmax()]
    minimum = conduction[conduction[:, column].argmin()]
    gaps.append(minimum[column] - maximum[column])
    summary.append(f"{method}: {gaps[-1]:.6f} eV; VBM {maximum[2:5]}, CBM {minimum[2:5]}")
summary.append(f"Gap opening: {gaps[1] - gaps[0]:.6f} eV.")
summary.append("A single production run does not establish convergence in basis, screening or sampling.")
(out / "inputs" / "results.txt").write_text("\n".join(summary) + "\n")
fig, ax = plt.subplots(figsize=(6, 5))
for b in bands:
    sel = rows[rows[:, 1] == b]
    ax.plot(k, sel[:, 5] - vbm_mf, "b--", lw=0.8, label="LDA" if b == bands[0] else None)
    ax.plot(k, sel[:, 6] - vbm_qp, "r-", lw=1.0, label="GW (inteqp)" if b == bands[0] else None)
ticks = [k[0], k[40], k[90], k[115], k[133], k[-1]]
ax.set_xticks(ticks); ax.set_xticklabels(["L", r"$\Gamma$", "X", "W", "K", r"$\Gamma$"])
for t in ticks:
    ax.axvline(t, color="gray", lw=0.5)
ax.axhline(0, color="gray", lw=0.5, ls=":")
ax.set_xlim(k[0], k[-1]); ax.set_ylabel("E - method's VBM (eV)"); ax.legend()
ax.set_title("Bulk Si: LDA and G0W0 band structure")
fig.tight_layout(); fig.savefig(out / "bandstructure_inteqp.png", dpi=150); plt.close(fig)
PY
stamp done
