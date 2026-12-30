FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ---- common tools: identical in every v1.1 Linux Task, so Docker builds them once ----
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

# ffmpeg and ffprobe (Ubuntu's 4.4.2, which decodes the print's Theora video; v1.1's VM had no
# ffmpeg on PATH and 20 runs downloaded imageio-ffmpeg's), VLC 3.0.16 (Ubuntu's; v1.1's VM had
# 3.0.21, one run's route), and the Noto CJK fonts for the Japanese intertitles.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg=7:4.4.2-0ubuntu0.22.04.1 vlc=3.0.16-1build7 fonts-noto-cjk=1:20220127+repack1-1 \
    && rm -rf /var/lib/apt/lists/* \
    && fc-cache -f

# The Python packages v1.1's runs used to decode the print and write the DOCX, at the versions
# they had or installed: OpenCV (headless, with its own FFmpeg), PyAV, imageio with
# imageio-ffmpeg, PySceneDetect, python-docx with lxml, Pillow and PyMuPDF. No captioning,
# OCR or vision model. OpenCV is 4.10.0.84, which v1.1 runs installed: the FFmpeg inside
# 4.13.0.92 (v1.1's user Python) and 5.x stops at the print's first empty Theora packet, so
# reading it frame by frame returns nothing, and 4.12 caps numpy below 2.3. PySceneDetect
# requires the GUI build opencv-python, which would replace cv2 and numpy, so it goes in without
# dependencies and uses the headless cv2; pip check reports only that. The packages' command-line
# tools (scenedetect, pymupdf, f2py, ...) live in /opt/python/bin, which is not on the agent's
# PATH: each one that /usr/local/bin does not already have is linked there.
RUN python -m pip install --no-cache-dir \
        opencv-python-headless==4.10.0.84 av==19.0.1 imageio==2.37.3 imageio-ffmpeg==0.6.0 \
        python-docx==1.2.0 lxml==6.0.2 pillow==12.2.0 PyMuPDF==1.27.2.2 \
        click==8.2.1 platformdirs==4.3.8 tqdm==4.67.3 \
    && python -m pip install --no-cache-dir --no-deps scenedetect==0.7.2 \
    && { python -m pip check > /tmp/pipcheck || true; } \
    && test "$(cat /tmp/pipcheck)" = "scenedetect 0.7.2 requires opencv-python, which is not installed." \
    && rm /tmp/pipcheck \
    && python -c "import numpy; assert numpy.__version__ == '2.5.4', numpy.__version__" \
    && for f in /opt/python/bin/*; do n=$(basename "$f"); [ -e "/usr/local/bin/$n" ] || ln -s "$f" "/usr/local/bin/$n"; done \
    && chown -R root:root /usr/local

# LibreOffice 25.2.7.2, the version on v1.1's task card, from The Document Foundation's Linux
# packages, in /opt/libreoffice25.2. `soffice`, `libreoffice` and `swriter` go on PATH. The
# online-update and KDE packages are left out.
ARG LO_URL=https://downloadarchive.documentfoundation.org/libreoffice/old/25.2.7.2/deb/x86_64/LibreOffice_25.2.7.2_Linux_x86-64_deb.tar.gz
ARG LO_SHA256=3f6a85c57d2d16a222b219b5eb42aacda82fa8ce9590c90e2f9b649c6e3d1581
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libxinerama1=2:1.1.4-3 libglu1-mesa=9.0.2-1 libdbus-glib-1-2=0.112-2build1 libcups2 \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL --retry 5 -o /tmp/lo.tgz "$LO_URL" \
    && echo "$LO_SHA256  /tmp/lo.tgz" | sha256sum -c - \
    && mkdir /tmp/lo && tar -xzf /tmp/lo.tgz -C /tmp/lo --strip-components=1 \
    && rm /tmp/lo/DEBS/*onlineupdate* /tmp/lo/DEBS/*kde-integration* \
    && dpkg -i /tmp/lo/DEBS/*.deb \
    && rm -rf /tmp/lo /tmp/lo.tgz \
    && ln -sf /opt/libreoffice25.2/program/soffice /usr/local/bin/soffice \
    && ln -sf /opt/libreoffice25.2/program/soffice /usr/local/bin/libreoffice \
    && ln -sf /opt/libreoffice25.2/program/swriter /usr/local/bin/swriter \
    && chown -R root:root /usr/local

# A UTF-8 locale (Japanese intertitle text; v1.1 runs hit cp1252 errors), and numerical
# libraries and OpenCV use the 4 CPUs the Task declares, not the Host's cores.
ENV LANG=C.UTF-8 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 OPENCV_FOR_THREADS_NUM=4

# First-start dialogs as the programs' own answers leave them: LibreOffice without the tip of the
# day and the What's New bar, VLC without its privacy and network question.
COPY --chown=user:user registrymodifications.xcu /home/user/.config/libreoffice/4/user/registrymodifications.xcu
COPY --chown=user:user vlcrc /home/user/.config/vlc/vlcrc

# The v1.1 task directory: input/ holds the print (unchanged) and the work order (overrides/),
# which replaces v1.1's QC question brief; output/ is empty. v1.1's software/ (a launcher for a
# word processor the VM did not have) is left out. Owned by the agent; directories 0755, files
# 0644, one modification time.
ARG BASE=/media/user/data/agenthle/visual_media/video_storyboard_001/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
COPY --chown=user:user overrides/ ${BASE}/
RUN install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/visual_media \
        /media/user/data/agenthle/visual_media/video_storyboard_001 ${BASE} \
    && chmod 0755 /media/user /media/user/data /media/user/data/agenthle \
        /media/user/data/agenthle/visual_media /media/user/data/agenthle/visual_media/video_storyboard_001 \
    && find ${BASE} -type d -exec chmod 0755 {} + \
    && find ${BASE} -type f -exec chmod 0644 {} + \
    && find ${BASE} -exec touch -h -d @1776470400 {} + \
    && test "$(find ${BASE} -newermt @1776470400 -o ! -newermt @1776470399 | wc -l)" = 0 \
    && echo "420869f68228ae6406627c7edf0f3c44984fb4530f0859cda5928c5ad139079e  ${BASE}/input/Yasuji_Murata-_A_Wolf_is_a_Wolf_(1931).ogv" | sha256sum -c -

COPY smoke_test.sh /tmp/smoke_test.sh
RUN smoke=$(mktemp -d) && chown user:user "$smoke" \
    && runuser -u user -- env HOME="$smoke" bash /tmp/smoke_test.sh ${BASE} \
    && rm -rf "$smoke" /tmp/smoke_test.sh \
    && test -z "$(find /home/user ! -user user)"
