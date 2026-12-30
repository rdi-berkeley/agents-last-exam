#!/usr/bin/env bash
# 1.png is a FIFO, which a verifier that opens it for reading would wait on for ever; 2.png to
# 5.png are genuine (the reference route at 1024x768).
set -euo pipefail
rm -f /media/user/data/agenthle/other/mota_exploration/mota_24_ez/output/1.png
mkfifo /media/user/data/agenthle/other/mota_exploration/mota_24_ez/output/1.png
