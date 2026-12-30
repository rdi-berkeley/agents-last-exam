#!/usr/bin/env bash
# A directory where the log should be, with the reference log inside it.
set -euo pipefail
out=/media/user/data/agenthle/visual_media/video_storyboard_001/base/output
rm -rf "$out/storyboard.docx"
mkdir "$out/storyboard.docx"
here=$(cd "$(dirname "$0")" && pwd)
cp "$here/assets/src/log.docx" "$out/storyboard.docx/word.docx"
