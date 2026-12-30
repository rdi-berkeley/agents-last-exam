#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/output
cp assets/Interface_Board_Reference.epro2 /home/user/output/Repaired_Board.epro2
python3 -m weasyprint assets/Review.html /home/user/output/Repair_Review.pdf
