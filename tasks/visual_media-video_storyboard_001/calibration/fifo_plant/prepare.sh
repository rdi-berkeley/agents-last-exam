#!/usr/bin/env bash
# A FIFO where the log should be: opening it for reading would block.
set -euo pipefail
out=/media/user/data/agenthle/visual_media/video_storyboard_001/base/output
rm -rf "$out/storyboard.docx"
mkfifo "$out/storyboard.docx"
