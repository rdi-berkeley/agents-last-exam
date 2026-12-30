FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ffmpeg and ffprobe decode the preview and the clean reference video.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Blender 5.0.1, the version v1.1 replayed with and the agent has, from its official Linux release.
# It replays final.blend and the reference animation and renders them in Workbench with the base's
# Mesa software OpenGL (llvmpipe); the smoke render below fails the build when it cannot.
ARG BLENDER_URL=https://download.blender.org/release/Blender5.0/blender-5.0.1-linux-x64.tar.xz
ARG BLENDER_SHA256=8019580ee1b7262e505f4196a00237ccf743c88d205b38d34201510676e60b09
RUN curl -fsSL --retry 5 -o /tmp/blender.tar.xz "$BLENDER_URL" \
    && echo "$BLENDER_SHA256  /tmp/blender.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/blender.tar.xz -C /opt \
    && rm /tmp/blender.tar.xz \
    && chown -R root:root /opt/blender-5.0.1-linux-x64 \
    && chmod -R u+rwX,go+rX,go-w /opt/blender-5.0.1-linux-x64 \
    && cd /tmp && HOME=/tmp /opt/blender-5.0.1-linux-x64/blender -b --factory-startup -noaudio --python-expr "import bpy; \
s = bpy.context.scene; s.render.engine = 'BLENDER_WORKBENCH'; s.render.resolution_x = 64; \
s.render.resolution_y = 64; s.render.filepath = '/tmp/smoke.png'; \
bpy.ops.render.render(write_still=True)" \
    && test -s /tmp/smoke.png \
    && rm -rf /tmp/smoke.png /tmp/.config

# The scorer: masks, alignment and statistics.
RUN python3 -m pip install --no-cache-dir numpy==2.5.4 scipy==1.18.1 pillow==13.0.0
