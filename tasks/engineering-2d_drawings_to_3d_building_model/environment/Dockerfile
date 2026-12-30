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

# The libraries Blender 4.5 loads on Linux, with Mesa's software OpenGL (llvmpipe) for its GUI,
# Workbench and EEVEE on the desktop; ImageMagick (convert, identify, montage) and Tesseract
# 4.1.1 with German data, which v1.1 runs used to read the German raster drawings
# (poppler-utils is in the common tools).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libx11-6 libx11-xcb1 libxcb1 libxext6 libxfixes3 libxi6 libxrender1 libxxf86vm1 \
        libxkbcommon0 libxkbcommon-x11-0 libxinerama1 libxrandr2 libxcursor1 libsm6 libice6 \
        libgl1 libegl1 libglx-mesa0 libegl-mesa0 libgl1-mesa-dri libglu1-mesa \
        libfreetype6 libfontconfig1 libdbus-1-3 \
        imagemagick=8:6.9.11.60+dfsg-1.3ubuntu0.22.04.5 \
        tesseract-ocr=4.1.1-2.1build1 tesseract-ocr-deu=1:4.00~git30-7274cfa-1.1 \
    && rm -rf /var/lib/apt/lists/*

# Blender 4.5.1 LTS, the official Linux build, at the path the instruction names and as `blender`
# on PATH (16 v1.1 runs called it so); owned by root (v1.1's copy belonged to the agent account).
ARG BLENDER_URL=https://download.blender.org/release/Blender4.5/blender-4.5.1-linux-x64.tar.xz
ARG BLENDER_SHA256=085a7ed4ed80c3cb66783bad76f236f39897de5d33884abd133e0c6db94c0f14
RUN curl -fsSL --retry 5 -o /tmp/blender.tar.xz "$BLENDER_URL" \
    && echo "$BLENDER_SHA256  /tmp/blender.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/blender.tar.xz -C /opt \
    && mv /opt/blender-4.5.1-linux-x64 /opt/blender-4.5.1 \
    && rm /tmp/blender.tar.xz \
    && chown -R root:root /opt/blender-4.5.1 \
    && chmod -R u+rwX,go+rX,go-w /opt/blender-4.5.1 \
    && ln -s /opt/blender-4.5.1/blender /usr/local/bin/blender

# The image and PDF libraries v1.1 runs used or installed from the network to read the drawings
# and register them to the anchor: Pillow, PyMuPDF, OpenCV (headless), scikit-image, Shapely;
# pypdf, pdfplumber, trimesh and ezdxf, which runs reached for and v1.1 lacked.
RUN python -m pip install --no-cache-dir \
        pillow==13.0.0 pymupdf==1.28.2 opencv-python-headless==5.1.0.95 scikit-image==0.26.0 \
        imageio==2.38.2 lazy-loader==0.6 networkx==3.7 tifffile==2026.11.16 shapely==2.2.0 \
        pypdf==7.1.1 pdfplumber==0.11.10 pdfminer.six==20260107 pypdfium2==5.15.2 \
        charset-normalizer==3.5.2 cryptography==50.0.2 cffi==2.1.1 pycparser==3.12 \
        trimesh==5.2.1 ezdxf==1.4.5 typing-extensions==4.16.0

# The task directory: v1.1's input (six drawings, the snapshot, the anchor in OBJ and 3DM, the
# brief and the output contract), the corrected brief (overrides/), an empty output directory,
# all owned by the agent.
ARG BASE=/media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
COPY --chown=user:user overrides/ ${BASE}/
RUN install -d -o user -g user ${BASE}/output \
    && chmod -R u+rwX,go+rX,go-w ${BASE} \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/engineering \
        /media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model

# Smoke test, as the agent with a scratch HOME: Blender's libraries resolve and it builds, saves
# and exports a mesh headless, reimporting the OBJ with +Y forward and +Z up; the Python
# packages import; Tesseract has German; ImageMagick and poppler read the drawings.
USER user
RUN set -e; export HOME=$(mktemp -d); cd "$HOME"; \
    if ldd /opt/blender-4.5.1/blender | grep 'not found'; then exit 1; fi; \
    blender --version | grep -q 'Blender 4.5.1'; \
    /opt/blender-4.5.1/blender -b --factory-startup --python-exit-code 1 --python-expr "\
import bpy; bpy.ops.mesh.primitive_cube_add(size=1000); \
bpy.ops.wm.save_as_mainfile(filepath='$HOME/t.blend'); \
bpy.ops.wm.obj_export(filepath='$HOME/t.obj', forward_axis='Y', up_axis='Z'); \
bpy.ops.wm.read_factory_settings(use_empty=True); \
bpy.ops.wm.obj_import(filepath='$HOME/t.obj', forward_axis='Y', up_axis='Z'); \
assert len(bpy.context.scene.objects[0].data.polygons) == 6" > blender.log 2>&1 \
        || { cat blender.log; exit 1; }; \
    python -c "import numpy, scipy, pandas, matplotlib.pyplot, PIL.Image, fitz, cv2, skimage.feature, \
shapely.geometry, pypdf, pdfplumber, trimesh, ezdxf"; \
    python -m pip check; \
    tesseract --list-langs 2>&1 | grep -qx deu; \
    pdftoppm -r 20 -png "${BASE}/input/architectural_drawings/Tower_Layout.pdf" tower; \
    identify tower-1.png; \
    rm -rf "$HOME"

# Blender's first start as its own Quick Setup leaves it once "Continue" is pressed: a saved
# userpref.blend with the default settings, here with the splash screen off.
RUN blender -b --python-exit-code 1 --python-expr "import bpy; \
bpy.context.preferences.view.show_splash = False; bpy.ops.wm.save_userpref()" > /dev/null \
    && test -f /home/user/.config/blender/4.5/config/userpref.blend
USER root
