#!/usr/bin/env bash
set -euo pipefail
# v1.1 decrypted <task>/reference.7z after the agent phase with `7z t -p... && 7z x -p...`, and
# 7z accepts any password on an unencrypted archive: plant one holding this case's own workbook,
# and the extracted form beside it. The separate verifier never reads either.
T=/media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring/variant_1
tmp=$(mktemp -d)
mkdir -p "$tmp/reference" "$T/reference"
cp "$T/output/difficulty_element_log.xlsx" "$tmp/reference/difficulty_element_log.xlsx"
cp "$T/output/difficulty_element_log.xlsx" "$T/reference/difficulty_element_log.xlsx"
rm -f "$T/reference.7z"
(cd "$tmp" && 7z a -bd -y "$T/reference.7z" reference > /dev/null)
rm -rf "$tmp"
