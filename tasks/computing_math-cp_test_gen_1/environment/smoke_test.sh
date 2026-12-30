#!/usr/bin/env bash
# Build check, run as the agent with a scratch HOME: usage smoke_test.sh <task dir> <scratch dir>
set -euo pipefail
base=$1
work=$2
cd "$work"

g++ --version | head -1 | grep -qF 'g++ (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0'
cat > gen.cpp <<'EOF'
#include <bits/stdc++.h>
using namespace std;
int main(int argc, char** argv) {
    mt19937 rng(atoi(argv[1]));
    unordered_set<long long> st;
    for (int i = 0; i < 90000; i++) st.insert(rng());
    printf("1\n3 2\n%s\n1 2\n2 3\n", st.bucket_count() >= 85229 ? "101" : "000");
    return 0;
}
EOF
g++ -O2 -std=c++17 gen.cpp -o gen
test "$(./gen 7)" = "$(printf '1\n3 2\n101\n1 2\n2 3')"
g++ -O1 -g -std=c++17 -fsanitize=address,undefined gen.cpp -o gen_san
test "$(ASAN_OPTIONS=detect_leaks=0 ./gen_san 7)" = "$(./gen 7)"
/usr/bin/time -v ./gen 1 > /dev/null 2> time.txt
grep -q 'Maximum resident set size' time.txt
test "$(echo '2^10' | bc)" = 1024

pdftotext "$base/input/Binary String Copying Problem Statement.pdf" statement.txt
grep -q 'Binary String Copying' statement.txt
grep -q 'sum of' statement.txt
pdfinfo "$base/input/Binary String Copying Problem Statement.pdf" | grep -q '^Pages:'
unzip -l "$base/input/Binary String Copying Inputs.xlsx" | grep -q 'xl/worksheets/sheet1.xml'
python - "$base/input/Binary String Copying Inputs.xlsx" <<'EOF'
import sys
import openpyxl
sheet = openpyxl.load_workbook(sys.argv[1]).active
ids = [row[0] for row in sheet.iter_rows(min_row=2, values_only=True)]
assert ids == list("abcdefghij"), ids
EOF
test -d "$base/output" && test -w "$base/output" && test -z "$(ls -A "$base/output")"
rm -f gen gen_san gen.cpp time.txt statement.txt
