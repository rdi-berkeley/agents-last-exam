FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ---- common tools: identical in every v1.1 Linux Task, so Docker builds them once ----
# One Python for the agent: python, python3 and pip are the base's /opt/python 3.12.
# /usr/local goes back to root: the base leaves it to the agent account, and root's PATH
# finds python3 there (AgentsLastExam/ale#135).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        file unzip zip p7zip-full xz-utils bzip2 jq bc ripgrep tree sqlite3 poppler-utils \
        xdotool wmctrl xxd time \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /opt/python/bin/python3 /usr/local/bin/python \
    && ln -s /opt/python/bin/pip3 /usr/local/bin/pip \
    && chown -R root:root /usr/local
# ---- end of the common tools ----

# ---- standard Python packages: identical wherever a Task brings no runtime of its own ----
RUN python -m pip install --no-cache-dir \
        numpy==2.5.4 scipy==1.18.1 pandas==3.1.1 matplotlib==3.11.2 openpyxl==3.1.5 pyyaml==6.0.3
# ---- end of the standard Python packages ----

# ffmpeg 4.4.2 (Ubuntu 22.04's), which v1.1's machine had and 15 v1.1 configurations used to
# probe the video and extract frames; it decodes the HEVC recording and applies its 90°
# rotation. ImageMagick (identify, montage, convert), which v1.1 runs used for contact sheets.
# ImageMagick is not pinned: Ubuntu's update pocket keeps only its latest security release.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg=7:4.4.2-0ubuntu0.22.04.1 imagemagick \
    && rm -rf /var/lib/apt/lists/*

# PyMuPDF and OpenCV, which v1.1 runs imported to read the Code of Points and the video and
# found missing (12 and 7 configurations).
RUN python -m pip install --no-cache-dir pymupdf==1.28.2 opencv-python-headless==4.13.0.92

# VLC and LibreOffice Calc, the player and spreadsheet application the v1.1 task card lists and
# v1.1's VM had (vlc 3.0.16-1build7, LibreOffice 7.3.7 with its GTK 3 front end), for agents
# that work in the GUI. LibreOffice is not pinned: Ubuntu's update pocket keeps only its latest
# security release.
RUN apt-get update \
    && apt-get install -y --no-install-recommends vlc=3.0.16-1build7 libreoffice-calc libreoffice-gtk3 \
    && rm -rf /var/lib/apt/lists/*

# Their first-start dialogs, as the applications' own answers leave them: VLC's privacy and
# network access question answered with metadata lookups off; LibreOffice's first run done, its
# tip of the day off and its what's-new notice seen for 7.3.
RUN install -d -o user -g user /home/user/.config /home/user/.config/vlc /home/user/.config/libreoffice \
        /home/user/.config/libreoffice/4 /home/user/.config/libreoffice/4/user \
    && printf '%s\n' '[qt]' 'qt-privacy-ask=0' '' '[core]' 'metadata-network-access=0' \
        > /home/user/.config/vlc/vlcrc \
    && printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">' \
        '<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="FirstRun" oor:op="fuse"><value>false</value></prop></item>' \
        '<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="ShowTipOfTheDay" oor:op="fuse"><value>false</value></prop></item>' \
        '<item oor:path="/org.openoffice.Setup/Product"><prop oor:name="ooSetupLastVersion" oor:op="fuse"><value>7.3</value></prop></item>' \
        '</oor:items>' > /home/user/.config/libreoffice/4/user/registrymodifications.xcu \
    && chown user:user /home/user/.config/vlc/vlcrc /home/user/.config/libreoffice/4/user/registrymodifications.xcu

# The v1.1 task directory: the routine video and the Code of Points from the v1.1 data release,
# and an empty output directory, owned by the agent. v1.1's software/ READMEs, which described
# VLC, LibreOffice, Python and xdg-open links the release never had, are left out.
ARG BASE=/media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring/variant_1
COPY --chown=user:user assets/variant_1/input/ ${BASE}/input/
RUN install -d -o user -g user ${BASE}/output \
    && chmod -R u+rwX,go+rX,go-w ${BASE} \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/other \
        /media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring

# Smoke test, as the agent: ffmpeg decodes an upright frame of the HEVC video, ImageMagick and
# OpenCV read it, poppler and PyMuPDF read the Code of Points, VLC plays the video headless and
# LibreOffice converts a table to XLSX that openpyxl reads, and the build fails otherwise.
# Their GUI windows are checked on the desktop by the env-gui-check calibration case.
COPY --chmod=0755 smoke.sh /tmp/smoke.sh
RUN su user -s /bin/bash -c "/tmp/smoke.sh ${BASE}" && rm /tmp/smoke.sh \
    && test -z "$(find /home/user ! -user user)"
