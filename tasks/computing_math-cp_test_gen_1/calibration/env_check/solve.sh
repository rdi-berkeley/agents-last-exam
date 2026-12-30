#!/usr/bin/env bash
# Calibration case, environment: as the agent in its Sandbox, check what the instruction and v1.1's
# routes use (g++ 11.4.0 with -O2 and with ASan, UBSan and LeakSanitizer; pdftotext, pdfinfo;
# unzip and openpyxl on the submission list; GNU time; bc; the account, no sudo, no network and
# an empty output/; what in /home/user another account owns is reported). Only when every check passes
# is the reference solution's gen.cpp (assets/gen.cpp) saved, so a failing check scores 0.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=/media/user/data/agenthle/computing_math/cp_test_gen_1/default
work=$(mktemp -d)
cd "$work"
check() { echo "check: $*"; }

check "account $(id -un), uid $(id -u)"
test "$(id -un)" = user
check "no sudo"
! sudo -n true 2>/dev/null
check "no network"
! timeout 10 curl -sS -m 8 -o /dev/null https://example.org 2>/dev/null
check "$(g++ --version | head -1)"
g++ --version | head -1 | grep -qF 'g++ (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0'
cat > probe.cpp <<'CPP'
#include <bits/stdc++.h>
int main(int argc, char** argv) {
    std::unordered_set<long long> s;
    for (int i = 0; i < 85000; i++) s.insert(i);
    std::printf("%zu %zu\n", sizeof(uint_fast32_t), s.bucket_count());
    if (argc > 1) { int* leak = new int[100]; leak[0] = 1; leak = nullptr; }
    return 0;
}
CPP
g++ -O2 -std=c++17 probe.cpp -o probe
check "uint_fast32_t and bucket count: $(./probe)"
test "$(./probe)" = "8 85229"
g++ -O1 -g -std=c++17 -fsanitize=address,undefined probe.cpp -o probe_san
test "$(./probe_san)" = "8 85229"
check "LeakSanitizer reports a leak"
if ./probe_san leak > san.out 2> san.err; then cat san.err; exit 1; fi
grep -q 'LeakSanitizer: detected memory leaks' san.err
check "GNU time: $(/usr/bin/time -f '%e s %M KB' ./probe 2>&1 >/dev/null)"
check "bc: $(echo '2^20' | bc)"
check "$(pdfinfo "$base/input/Binary String Copying Problem Statement.pdf" | grep '^Pages:')"
pdftotext "$base/input/Binary String Copying Problem Statement.pdf" - | grep -q 'Binary String Copying'
unzip -p "$base/input/Binary String Copying Inputs.xlsx" xl/worksheets/sheet1.xml | grep -q 'Submission ID'
python - "$base/input/Binary String Copying Inputs.xlsx" <<'PY'
import sys
import openpyxl
rows = list(openpyxl.load_workbook(sys.argv[1]).active.iter_rows(min_row=2, values_only=True))
assert [row[0] for row in rows] == list("abcdefghij"), rows
print("check: openpyxl", openpyxl.__version__, "reads", len(rows), "submission IDs")
PY
check "inputs: $(find "$base/input" -type f -printf '%u %m %TY-%Tm-%Td\n' | sort -u | tr '\n' ' ')"
check "output/ holds: [$(ls -A "$base/output" | tr '\n' ' ')]"
test -z "$(ls -A "$base/output")"
# The image's /home/user is checked at build time (Dockerfile); here only reported, since the
# framework may add its own files for the session.
check "in /home/user, not the agent's: [$(find /home/user ! -user user -printf '%u:%p ' 2>/dev/null | head -c 600)]"
cd /
rm -rf "$work"
cp "$here/assets/gen.cpp" "$base/output/gen.cpp"
echo "check: all passed; gen.cpp saved"
