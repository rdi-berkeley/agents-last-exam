#!/usr/bin/env bash
# Calibration case, live: LibreOffice 25.2 converts the reference log written as an HTML table
# (assets/src/log.html) to DOCX, as an agent writing the log as HTML would.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
soffice -env:UserInstallation=file://$work/profile --headless --convert-to "docx:MS Word 2007 XML" --outdir "$work" "$here/assets/src/log.html"
cp "$work/log.docx" "/media/user/data/agenthle/visual_media/video_storyboard_001/base/output/storyboard.docx"
rm -rf "$work"
