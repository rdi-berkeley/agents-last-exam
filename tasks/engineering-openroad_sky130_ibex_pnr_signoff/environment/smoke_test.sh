#!/usr/bin/env bash
# Build-time check of the native ORFS install, run as the agent account with a scratch HOME:
# every tool the instruction names prints its version, and the starter project goes through
# synthesis (Yosys with the slang frontend) and floorplan (OpenROAD) with the same make
# arguments as the starter's Makefile. Any failure fails the image build.
set -euo pipefail
base=$1
export NUM_CORES=4

openroad -version
sta -version
yosys -V
yosys -q -m slang -p 'help read_slang' > /dev/null
klayout -v
mkdir -p "$HOME"
cat > "$HOME/klayout_smoke.rb" <<'RUBY'
layout = RBA::Layout.new
puts "klayout batch ok, dbu #{layout.dbu}"
RUBY
klayout -b -r "$HOME/klayout_smoke.rb"
echo 'puts "tclsh [info patchlevel]"' | tclsh
make --version | sed -n '1p'
/usr/bin/time --version
python3 -c 'import yaml; print("python", __import__("sys").version.split()[0], "yaml", yaml.__version__)'
command -v kepler-formal naja_edit yosys-abc rsync strace gdb
for absent in 7z 7za 7zr docker; do
  if command -v "$absent"; then echo "unexpected $absent" >&2; exit 1; fi
done

# No upstream ibex recipe in the image.
if ls -d /OpenROAD-flow-scripts/flow/designs/*/ibex 2> /dev/null; then exit 1; fi
test -f /OpenROAD-flow-scripts/docs/user/FlowVariables.md
test -f /OpenROAD-flow-scripts/flow/scripts/variables.yaml
if grep -n "less ./designs/sky130hd/ibex/config.mk" /OpenROAD-flow-scripts/docs/tutorials/FlowTutorial.md; then exit 1; fi
if grep -n "SYNTH_OPERATIONS_ARGS" "$base/input/starter_project/allowed_variables.txt" | grep -v "^[0-9]*:#"; then exit 1; fi

# Every staged input file and directory has the one fixed mtime.
mtimes=$(find "$base" -printf '%T@\n' | sort -u)
if [ "$mtimes" != "1776434040.0000000000" ]; then echo "input mtimes differ: $mtimes" >&2; exit 1; fi

work=/tmp/smoke-flow
rm -rf "$work"
cp -r "$base/input/starter_project" "$work"
env -u DISPLAY make -C /OpenROAD-flow-scripts/flow \
    DESIGN_CONFIG="$work/flow/designs/sky130hd/ibex/config.mk" \
    WORK_HOME="$work/flow" DESIGN_HOME="$work/flow/designs/sky130hd/ibex" \
    PLATFORM_HOME="$work/flow/platforms" FLOW_HOME=/OpenROAD-flow-scripts/flow \
    floorplan > "$work/floorplan.log" 2>&1 || { tail -n 60 "$work/floorplan.log"; exit 1; }
test -s "$work/flow/results/sky130hd/ibex/base/2_floorplan.odb"
test -s "$work/flow/reports/sky130hd/ibex/base/synth_stat.txt"
grep -m1 -o 'Yosys 0\.[0-9]*[^ ]*' "$work/flow/logs/sky130hd/ibex/base/1_2_yosys.log"
grep -m1 -o 'Using [0-9]* thread(s)' "$work/flow/logs/sky130hd/ibex/base/2_1_floorplan.log" || true
echo "smoke test passed"
