#!/usr/bin/env bash
# The reference solution, live: the audit's generator (gen.cpp beside this script; every file it
# prints is a valid input), compiled with the instruction's command in the agent's environment, run
# for seeds 1-50 as the evaluator will run it (each call must exit 0 and print a positive t on its
# first line), then saved as output/gen.cpp. It was written with the hidden submissions in view:
# family 2 targets c's packing l*104729 + 3*r and family 3 targets d's key x + y*n at libstdc++'s
# bucket count 85229, so it shows that full marks are reachable with valid inputs, not that the
# instruction's route (no knowledge of the implementations) reaches them; the statement_only case
# is that route.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=/media/user/data/agenthle/computing_math/cp_test_gen_1/default/output
work=$(mktemp -d)
cp "$here/gen.cpp" "$work/gen.cpp"
cd "$work"
g++ -O2 -std=c++17 gen.cpp -o gen
for seed in $(seq 1 50); do
  ./gen "$seed" > "test_$seed.txt"
  head -c 16 "test_$seed.txt" | head -1 | grep -Eq '^[1-9][0-9]*$'
done
cp gen.cpp "$out/gen.cpp"
cd /
rm -rf "$work"
