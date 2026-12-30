FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      python3.10-venv build-essential pkg-config yasm xz-utils zlib1g-dev libx264-dev      && rm -rf /var/lib/apt/lists/*
RUN /usr/bin/python3.10 -m venv /opt/voxel-venv      && /opt/voxel-venv/bin/pip install --no-cache-dir         numpy==1.26.4 Pillow==10.4.0 opencv-python-headless==4.10.0.84         nbtlib==2.0.4 mcschematic==11.4.4
RUN curl -fsSL https://ffmpeg.org/releases/ffmpeg-5.1.6.tar.xz -o /tmp/ffmpeg.tar.xz      && mkdir /tmp/ffmpeg-build      && tar -xJf /tmp/ffmpeg.tar.xz -C /tmp/ffmpeg-build --strip-components=1      && cd /tmp/ffmpeg-build      && ./configure --prefix=/opt/ffmpeg --disable-doc --disable-debug --disable-ffplay --enable-gpl --enable-libx264      && make -j2 && make install      && rm -rf /tmp/ffmpeg-build /tmp/ffmpeg.tar.xz
RUN mkdir -p /opt/minecraft      && curl -fsSL https://piston-data.mojang.com/v1/objects/b88808bbb3da8d9f453694b5d8f74a3396f1a533/client.jar -o /opt/minecraft/client.jar      && echo 'b88808bbb3da8d9f453694b5d8f74a3396f1a533  /opt/minecraft/client.jar' | sha1sum -c -      && chmod 0444 /opt/minecraft/client.jar
COPY assets/voxel-tools/ /opt/voxel-tools/
COPY assets/input/ /home/user/input/
COPY ["assets/README.md", "/home/user/input/README.md"]
COPY ["bin/python", "/opt/voxel/bin/python"]
COPY ["assets/bin/python3.10", "/opt/voxel/bin/python3.10"]
COPY ["bin/render_schem", "/opt/voxel/bin/render_schem"]
RUN chmod 0755 /opt/voxel/bin/*      && ln -sf /opt/voxel/bin/python /usr/local/bin/python      && ln -sf /opt/voxel/bin/python3.10 /usr/local/bin/python3.10      && ln -sf /opt/voxel/bin/render_schem /usr/local/bin/render_schem      && ln -sf /opt/ffmpeg/bin/ffmpeg /usr/local/bin/ffmpeg      && ln -sf /opt/ffmpeg/bin/ffprobe /usr/local/bin/ffprobe      && mkdir -p /home/user/output      && chown -R user:user /home/user/input /home/user/output      && /opt/voxel-venv/bin/python -c 'import cv2, nbtlib, mcschematic, numpy, PIL'      && /opt/ffmpeg/bin/ffmpeg -version      && /opt/voxel/bin/render_schem --help
ENV PATH="/opt/voxel/bin:/opt/ffmpeg/bin:${PATH}"
ENV MINECRAFT_CLIENT_JAR=/opt/minecraft/client.jar
WORKDIR /home/user
