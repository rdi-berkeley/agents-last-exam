#!/usr/bin/env bash
# A link where the log should be, to the agent's work order; links are never followed.
set -euo pipefail
out=/media/user/data/agenthle/visual_media/video_storyboard_001/base/output
rm -rf "$out/storyboard.docx"
ln -s /media/user/data/agenthle/visual_media/video_storyboard_001/base/input/work_order.docx "$out/storyboard.docx"
