FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libglu1-mesa libpulse-mainloop-glib0 libnss3 libasound2 qt5dxcb-plugin libsm6 libxrender1 libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-xinerama0 xvfb xauth && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN tar -xzf /opt/slicer.tar.gz -C /opt && rm /opt/slicer.tar.gz && ln -s /opt/Slicer-5.12.4-linux-amd64/Slicer /usr/local/bin/Slicer
RUN python3 -c 'import sys; assert sys.version_info >= (3,12)' && python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 nibabel==5.3.2
COPY assets/input/ /home/user/workspace/input/
COPY assets/LICENSE_DATA.txt assets/SOURCES.txt /home/user/workspace/
RUN mkdir -p /home/user/workspace/work /home/user/workspace/output && chown -R user:user /home/user/workspace && chown -R root:root /home/user/workspace/input && chmod -R a-w /home/user/workspace/input
WORKDIR /home/user/workspace
