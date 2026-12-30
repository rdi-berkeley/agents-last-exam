#!/usr/bin/env bash
# Install v1.1's Quantum ESPRESSO 6.7MaX + BerkeleyGW 4.0 runtime (the release archive
# qe-bgw-6.7.0-4.0-linux-x86_64.tar.zst, unchanged) under /opt/qe-bgw-6.7.0-4.0, the prefix
# v1.1's launcher names, with the repairs the runtime needs to work there. Runs as root at image
# build. This file and the archive are the same in every silicon Task, so Docker builds the
# layer once for all of them. usage: install_qe_bgw_runtime.sh <archive>
set -euo pipefail
archive=$1
root=/opt/qe-bgw-6.7.0-4.0
env=$root/envs/qe-bgw
bgw=$root/src/BerkeleyGW-4.0
sha=d23a8b230214346b039ba9a12090136384c0c72d3fb459f505557ea82bfc0ea3

echo "$sha  $archive" | sha256sum -c -
mkdir -p "$root"
tar --use-compress-program=unzstd -xf "$archive" -C "$root"

# The archive was packed at the prefix it was built under in v1.1, never relocated: its text
# files (MPI compiler wrapper data, pkg-config, BerkeleyGW's arch.mk) name that prefix, so
# mpifort could not find its compiler and BerkeleyGW's make could not link. Point them here.
grep -rIlZ -e '/media/user/data/agenthle/materials_science/' "$env" "$bgw" \
  | xargs -0 -r sed -i -E 's#/media/user/data/agenthle/materials_science/[a-z_]+/base/software/runtime#'"$root"'#g'
if grep -rIl -e '/media/user/data/agenthle/' "$env" "$bgw"; then
  echo "stale build prefix left in the files above" >&2; exit 1
fi
# arch.mk also ends in a stray fragment of its ScaLAPACK line ("w/lib -lscalapack"), the
# "arch.mk:26: missing separator" that failed v1.1's build log and every make in the tree.
sed -i '/^w\/lib -lscalapack$/d' "$bgw/arch.mk"
# BerkeleyGW's bin/ held absolute links into that prefix; make them relative.
find "$bgw/bin" -type l | while read -r link; do
  target=$(readlink "$link")
  ln -sfn "../${target#*/src/BerkeleyGW-4.0/}" "$link"
done
find "$bgw/bin" -xtype l | grep . && { echo "broken links in $bgw/bin" >&2; exit 1; }

# The environment's files are hard links into micromamba's package cache; the cache, the
# micromamba binary and the environment's own Python 3.11 (no NumPy) are not needed to run
# anything. v1.1's launcher put the environment's bin/ first on PATH, so its python shadowed
# the machine's; without it, python is the machine's Python 3.12.
rm -rf "$root/micromamba"
rm -rf "$env"/bin/python* "$env"/bin/pip* "$env"/bin/pydoc* "$env"/bin/idle3* "$env"/bin/2to3* \
  "$env"/bin/wheel "$env"/lib/python3.11 "$env"/lib/libpython3*

# Open MPI in a container: no process binding (the Sandbox's CPUs are a quota, not a cpuset),
# oversubscription allowed (the CPUs' core/thread layout must not refuse -np N), no CMA
# single-copy (it needs ptrace rights containers do not grant), and a launcher agent that is
# never called on one node: without one Open MPI refuses to start even a singleton (no
# mpirun) MPI program. Each Task adds its CPU count as the default number of slots.
cat >> "$env/etc/openmpi-mca-params.conf" <<'CONF'
# ---- ALE container settings ----
plm_rsh_agent = false
rmaps_base_oversubscribe = 1
hwloc_base_binding_policy = none
btl_vader_single_copy_mechanism = none
btl = ^openib
CONF

# kgrid.x (v1.1 shipped its source only; v1.1 runs fought link errors building it) and the
# mean-field utilities of a normal BerkeleyGW build, which v1.1's archive also left unbuilt:
# epsilon and sigma tell the user to "run degeneracy_check.x" when a band count splits a
# degenerate subspace, as about 39 bands does for silicon.
build() { PATH="$env/bin:$PATH" OPAL_PREFIX="$env" LD_LIBRARY_PATH="$env/lib" make -C "$@"; }
build "$bgw/MeanField/ESPRESSO" kgrid.x
ln -sfn ../MeanField/ESPRESSO/kgrid.x "$bgw/bin/kgrid.x"
utilities="degeneracy_check.x wfn_rho_vxc_info.x wfnmerge.x scissors2eqp.x wfn_dotproduct.x fix_occ.x mf_convert.x wfn_time_reversal.x"
build "$bgw/MeanField/Utilities" $utilities
for tool in $utilities; do ln -sfn "../MeanField/Utilities/$tool" "$bgw/bin/$tool"; done

# Every QE and BerkeleyGW program resolves all its libraries.
for f in "$env"/bin/*.x "$bgw"/bin/*.x; do
  if LD_LIBRARY_PATH="$env/lib" ldd "$(readlink -f "$f")" | grep 'not found'; then
    echo "unresolved libraries: $f" >&2; exit 1
  fi
done
chown -R root:root "$root"
