FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      libglu1-mesa libpulse-mainloop-glib0 libnss3 libasound2 qt5dxcb-plugin libsm6      libxrender1 libxt6 libxkbcommon-x11-0 libxcb-xinerama0 libxcb-cursor0 xvfb xauth      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 nibabel==5.3.2
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN mkdir -p /opt/slicer && tar -xzf /opt/slicer.tar.gz -C /opt/slicer --strip-components=1      && rm /opt/slicer.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
COPY assets/input/ /home/user/workspace/input/
COPY helper/ /home/user/workspace/helper/
COPY assets/LICENSE_DATA.txt /home/user/workspace/LICENSE_DATA.txt
RUN mkdir -p /home/user/workspace/output /home/user/workspace/work      && chown -R user:user /home/user/workspace      && python3 -c 'import sys; assert sys.version_info >= (3,12)'
