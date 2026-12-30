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

# ffmpeg and ffprobe on PATH (v1.1 had none and runs went without; 22 runs installed
# imageio-ffmpeg's to encode their previews).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# The image, video and graph libraries v1.1 runs used beside Blender: Pillow, OpenCV (headless;
# 21 runs), imageio with its ffmpeg (22 runs installed it), networkx; their dependencies pinned.
RUN python -m pip install --no-cache-dir \
        pillow==13.0.0 opencv-python-headless==5.1.0.95 imageio==2.38.2 imageio-ffmpeg==0.8.1 \
        networkx==3.7

# CPU-only PyTorch 2.11.0 (v1.1's VM had it in its system Python; six runs used it) and the
# matching torchvision.
RUN python -m pip install --no-cache-dir \
        --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple \
        torch==2.11.0+cpu torchvision==0.26.0+cpu jinja2==3.1.6 markupsafe==3.0.4 filelock==4.2.12 \
        fsspec==2026.9.0 mpmath==1.3.0 setuptools==81.0.0 sympy==1.14.0 typing-extensions==4.16.0

# MediaPipe 1.1.1, the 2D/3D pose estimator 15 of 29 v1.1 runs used, every run at or above 0.82
# among them, with its pose landmarker models (lite, full, heavy; float16, version 1), which those
# runs downloaded while they worked, in /opt/mediapipe/models. Its metadata asks for
# opencv-contrib-python, which would overwrite the headless OpenCV's cv2 with a second copy, so it
# goes in without dependencies and its other dependencies are listed here.
ARG MP_MODELS=https://storage.googleapis.com/mediapipe-models/pose_landmarker
RUN python -m pip install --no-cache-dir \
        absl-py==2.5.1 certifi==2026.10.23 sounddevice==0.5.6 flatbuffers==25.12.19 cffi==2.1.1 \
        pycparser==3.12 \
    && python -m pip install --no-cache-dir --no-deps mediapipe==1.1.1 \
    && install -d -m 0755 /opt/mediapipe/models \
    && cd /opt/mediapipe/models \
    && curl -fsSL --retry 5 -o pose_landmarker_lite.task  "$MP_MODELS/pose_landmarker_lite/float16/1/pose_landmarker_lite.task" \
    && curl -fsSL --retry 5 -o pose_landmarker_full.task  "$MP_MODELS/pose_landmarker_full/float16/1/pose_landmarker_full.task" \
    && curl -fsSL --retry 5 -o pose_landmarker_heavy.task "$MP_MODELS/pose_landmarker_heavy/float16/1/pose_landmarker_heavy.task" \
    && printf '%s\n' \
        '59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a  pose_landmarker_lite.task' \
        '5134a3aad27a58b93da0088d431f366da362b44e3ccfbe3462b3827a839011b1  pose_landmarker_full.task' \
        '64437af838a65d18e5ba7a0d39b465540069bc8aae8308de3e318aad31fcbc7b  pose_landmarker_heavy.task' \
        | sha256sum -c - \
    && chmod 0644 /opt/mediapipe/models/*.task

# Blender 5.0.1, the version v1.1 had, from its official Linux release, on PATH as `blender`. Its
# OpenGL is the base's Mesa software renderer (llvmpipe), for the GUI and for background renders.
ARG BLENDER_URL=https://download.blender.org/release/Blender5.0/blender-5.0.1-linux-x64.tar.xz
ARG BLENDER_SHA256=8019580ee1b7262e505f4196a00237ccf743c88d205b38d34201510676e60b09
RUN curl -fsSL --retry 5 -o /tmp/blender.tar.xz "$BLENDER_URL" \
    && echo "$BLENDER_SHA256  /tmp/blender.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/blender.tar.xz -C /opt \
    && rm /tmp/blender.tar.xz \
    && chown -R root:root /opt/blender-5.0.1-linux-x64 \
    && chmod -R u+rwX,go+rX,go-w /opt/blender-5.0.1-linux-x64 \
    && ln -s /opt/blender-5.0.1-linux-x64/blender /usr/local/bin/blender

# The task directory: v1.1's mesh, its material and textures, and the watermarked reference video;
# an empty output directory. v1.1's brief (stale: "not evaluated in v1", no bone list), its
# Windows launcher and the encrypted reference archive are not shipped.
ARG BASE=/media/user/data/agenthle/visual_media/skeletal_animation_reproduction/skeletal_animation_reproduction_singing_anime_character
COPY --chown=user:user assets/skeletal_animation_reproduction_singing_anime_character/input/ ${BASE}/input/
RUN install -d -o user -g user ${BASE}/output ${BASE}/output/submission \
    && chmod -R u+rwX,go+rX,go-w ${BASE} \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/visual_media \
        /media/user/data/agenthle/visual_media/skeletal_animation_reproduction

# Smoke test, as the agent with a scratch HOME: every library imports; MediaPipe's pose landmarker
# runs each of the three models on a frame of the reference video; Blender imports the mesh, binds
# it to an armature with automatic weights, renders a frame with EEVEE and Workbench, and writes an
# H.264 MP4. Then Blender's preferences are saved once with the splash screen off, so its first
# start shows no setup dialog.
# Create the parent directories of the COPY --chmod targets first: newer BuildKit (Docker 29)
# gives directories that COPY --chmod creates the file mode (0644, not enterable), older
# builders 0755 (AgentsLastExam/orbit#275); listing them makes both builders agree.
RUN install -d -m 0755 /tmp/smoke
COPY --chmod=0644 smoke_test.py smoke_blender.py /tmp/smoke/
USER user
RUN scratch=$(mktemp -d) && cd "$scratch" \
    && HOME="$scratch" python /tmp/smoke/smoke_test.py "${BASE}/input/reference.mp4" \
    && HOME="$scratch" blender -b --factory-startup -noaudio --python /tmp/smoke/smoke_blender.py -- \
        "${BASE}/input/Singing.obj" "$scratch" \
    && test -s "$scratch/eevee.png" && test -s "$scratch/workbench.png" \
    && ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 "$scratch/clip.mp4" | grep -qx h264 \
    && cd / && rm -rf "$scratch" \
    && blender -b -noaudio --python-expr "import bpy; bpy.context.preferences.view.show_splash = False; \
bpy.ops.wm.save_userpref()" \
    && test -f /home/user/.config/blender/5.0/config/userpref.blend
USER root
RUN rm -rf /tmp/smoke
