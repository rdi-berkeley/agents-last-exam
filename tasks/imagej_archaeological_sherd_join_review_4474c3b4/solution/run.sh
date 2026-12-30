#!/usr/bin/env bash
set -euo pipefail
cp assets/placements.csv /home/user/output/placements.csv
python3 /home/user/case/render_plates.py --placements /home/user/output/placements.csv --out /home/user/output
python3 pad.py
java -Xmx2g -Djava.awt.headless=true -cp /home/user/case/tools/ij.jar /home/user/case/tools/OpenPlateStacks.java /home/user/output
