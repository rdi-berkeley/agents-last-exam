#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/output
cp assets/circuit.json /home/user/output/circuit.json
cp -R assets/Proof /home/user/output/Proof
cp assets/BearSSL_notice.txt /home/user/output/BearSSL_notice.txt
cp assets/LeanProof.lean /home/user/output/Solution.lean
cp CHECKING.md /home/user/output/CHECKING.md
cp tool_versions.txt /home/user/output/tool_versions.txt
