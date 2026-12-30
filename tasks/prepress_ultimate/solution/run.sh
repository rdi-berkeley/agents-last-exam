#!/usr/bin/env bash
set -euo pipefail
destination=/home/user/workspace/output
mkdir -p "$destination/assets"
cp assets/output/catalogue.sla assets/output/catalogue_press.pdf assets/output/handoff.json "$destination/"
cp -a assets/output/assets/. "$destination/assets/"
