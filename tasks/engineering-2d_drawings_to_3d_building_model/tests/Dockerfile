FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# The libraries Blender 4.5 loads, headless (no GPU, no display).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libx11-6 libx11-xcb1 libxcb1 libxext6 libxfixes3 libxi6 libxrender1 libxxf86vm1 \
        libxkbcommon0 libxkbcommon-x11-0 libxinerama1 libxrandr2 libxcursor1 libsm6 libice6 \
        libgl1 libegl1 libglx-mesa0 libegl-mesa0 libgl1-mesa-dri libglu1-mesa \
        libfreetype6 libfontconfig1 libdbus-1-3 \
    && rm -rf /var/lib/apt/lists/*

# The verifier's own Blender 4.5.1 (the solver's release), which validates and renders.
ARG BLENDER_URL=https://download.blender.org/release/Blender4.5/blender-4.5.1-linux-x64.tar.xz
ARG BLENDER_SHA256=085a7ed4ed80c3cb66783bad76f236f39897de5d33884abd133e0c6db94c0f14
RUN curl -fsSL --retry 5 -o /tmp/blender.tar.xz "$BLENDER_URL" \
    && echo "$BLENDER_SHA256  /tmp/blender.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/blender.tar.xz -C /opt \
    && mv /opt/blender-4.5.1-linux-x64 /opt/blender-4.5.1 \
    && rm /tmp/blender.tar.xz \
    && chown -R root:root /opt/blender-4.5.1 \
    && /opt/blender-4.5.1/blender --version | grep -q 'Blender 4.5.1'

# The scorer: OBJ parsing for the units gate and image staging for the Judge.
RUN python3 -m pip install --no-cache-dir numpy==2.5.4 pillow==13.0.0
