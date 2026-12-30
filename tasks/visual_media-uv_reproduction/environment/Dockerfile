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

# The image and geometry libraries v1.1 runs used beside Blender: Pillow and OpenCV (headless) for
# the layout and render images, scikit-image and scikit-learn, networkx (in v1.1's VM), and
# trimesh, xatlas and rectpack, which runs installed from the network; their dependencies at the
# versions pip resolves.
RUN python -m pip install --no-cache-dir \
        pillow==13.0.0 opencv-python-headless==5.1.0.95 scikit-image==0.26.0 scikit-learn==1.9.1 \
        networkx==3.7 trimesh==5.2.1 xatlas==0.0.11 rectpack==0.2.2 imageio==2.38.2 \
        tifffile==2026.11.16 lazy-loader==0.6 joblib==1.6.0 threadpoolctl==3.8.0

# CPU-only PyTorch 2.11.0: v1.1's VM had torch in its system Python, and a v1.1 run fitted the
# layout wireframe with it.
RUN python -m pip install --no-cache-dir \
        --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple \
        torch==2.11.0+cpu jinja2==3.1.6 markupsafe==3.0.4 filelock==4.2.12 fsspec==2026.9.0 \
        mpmath==1.3.0 setuptools==81.0.0 sympy==1.14.0 typing-extensions==4.16.0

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

# The task directory: v1.1's layout image; v1.1's model without the "# 760 texture coordinates"
# comment Cinema 4D left in it, which contradicted "no texture coordinates", the six reference
# views, rendered by the verifier's renderer (tests/uvrepro/render.py) from the reference with its
# fixed material, and the input manifest listing them (overrides/); an empty output directory.
# v1.1's material preview (a front view in another material) and its flat checker tile are not
# shipped.
ARG BASE=/media/user/data/agenthle/visual_media/uv_reproduction/uv_reproduction_anime_singing_girl
COPY --chown=user:user assets/uv_reproduction_anime_singing_girl/input/reference_images/target_uv_layout.png ${BASE}/input/reference_images/target_uv_layout.png
COPY --chown=user:user overrides/ ${BASE}/
RUN install -d -o user -g user ${BASE}/output \
    && chmod -R u+rwX,go+rX,go-w ${BASE} \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/visual_media \
        /media/user/data/agenthle/visual_media/uv_reproduction

# Smoke test, as the agent: every package imports, and Blender imports the model, unwraps it,
# renders the scene in Workbench and exports the model with its UVs. Blender's preferences are saved
# once with the splash screen off, so its first start shows no setup dialog.
USER user
RUN python -c "import numpy, scipy, pandas, matplotlib.pyplot, PIL.Image, cv2, skimage.io, \
sklearn.cluster, networkx, trimesh, xatlas, rectpack, torch; torch.zeros(1)" \
    && python -m pip check \
    && cd /tmp \
    && blender -b --factory-startup --python-expr "import bpy; \
bpy.ops.wm.obj_import(filepath='${BASE}/input/singing_raw.obj'); \
o = bpy.data.objects['s']; [x.select_set(x == o) for x in bpy.context.scene.objects]; \
bpy.context.view_layer.objects.active = o; \
bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='SELECT'); \
bpy.ops.uv.smart_project(); bpy.ops.object.mode_set(mode='OBJECT'); \
s = bpy.context.scene; s.render.engine = 'BLENDER_WORKBENCH'; s.render.resolution_x = 128; \
s.render.resolution_y = 128; s.render.filepath = '/tmp/smoke.png'; \
bpy.ops.render.render(write_still=True); bpy.ops.wm.obj_export(filepath='/tmp/smoke.obj')" \
    && test -s /tmp/smoke.png && grep -q '^vt ' /tmp/smoke.obj \
    && rm -f /tmp/smoke.png /tmp/smoke.obj /tmp/smoke.mtl \
    && blender -b --python-expr "import bpy; bpy.context.preferences.view.show_splash = False; \
bpy.ops.wm.save_userpref()" \
    && test -f /home/user/.config/blender/5.0/config/userpref.blend
USER root
