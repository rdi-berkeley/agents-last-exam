#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/submission
cp assets/submission/G01_rois.zip assets/submission/G02_rois.zip assets/submission/G01_overlay.tif assets/submission/G02_overlay.tif /home/user/submission/
java -Djava.awt.headless=true -cp /opt/grain-tools/ij.jar:. Reopen.java /home/user/inputs /home/user/submission
