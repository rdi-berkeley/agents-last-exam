FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends build-essential nasm pkg-config zlib1g-dev      && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /opt/ffmpeg-build      && curl -fL --retry 3 https://ffmpeg.org/releases/ffmpeg-6.1.1.tar.xz -o /opt/ffmpeg-build/source.tar.xz      && tar -xJf /opt/ffmpeg-build/source.tar.xz -C /opt/ffmpeg-build      && cd /opt/ffmpeg-build/ffmpeg-6.1.1      && ./configure --prefix=/opt/ffmpeg --disable-doc --disable-debug --disable-ffplay --disable-network      && make -j2      && make install      && ln -sf /opt/ffmpeg/bin/ffmpeg /usr/local/bin/ffmpeg      && ln -sf /opt/ffmpeg/bin/ffprobe /usr/local/bin/ffprobe      && rm -rf /opt/ffmpeg-build
RUN python3 -m pip install --no-cache-dir openpyxl==3.1.5 XlsxWriter==3.2.5      && python3 -c 'import sys; assert sys.version_info[:3] == (3, 12, 14); import openpyxl, xlsxwriter, PIL'      && ffmpeg -version      && ffprobe -version
RUN install -d -o user -g user /home/user/input /home/user/output
COPY --chown=user:user assets/clips.mp4 /home/user/input/clips.mp4
