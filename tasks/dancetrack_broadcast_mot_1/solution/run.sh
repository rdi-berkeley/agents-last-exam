#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/submission
for sequence in dancetrack0004 dancetrack0025 dancetrack0041 dancetrack0047 dancetrack0073; do
    cp "assets/tracks/${sequence}.txt" "/home/user/submission/${sequence}.txt"
done
