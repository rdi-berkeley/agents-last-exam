FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      xvfb xauth libglu1-mesa libopengl0 libpulse-mainloop-glib0 libnss3      libxkbcommon-x11-0 libxcb-xinerama0 libxcb-cursor0 libxcb-icccm4      libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxtst6      libpcre2-16-0 libdouble-conversion3 libgomp1 libasound2 libsm6 libxrender1 libice6      && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN echo '311a3d2a52046b344c44c160a7232d977d7b73cd4961dd5295eea1879c6aa370  /opt/slicer.tar.gz' | sha256sum -c -      && mkdir -p /opt/Slicer && tar -xzf /opt/slicer.tar.gz -C /opt/Slicer --strip-components=1      && rm /opt/slicer.tar.gz && ln -s /opt/Slicer/Slicer /usr/local/bin/Slicer
RUN /opt/Slicer/bin/PythonSlicer -m pip install --no-cache-dir nibabel==5.3.2      && python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 nibabel==5.3.2 pynrrd==1.1.3 scikit-image==0.25.2      && python3 -c 'import sys; assert sys.version_info >= (3,12)'      && /opt/Slicer/bin/PythonSlicer -c 'import sys,numpy,scipy,vtk; assert sys.version_info[:3] == (3,12,10)'
COPY assets/workspace /home/user/workspace
COPY ["assets/ENVIRONMENT.txt", "/home/user/workspace/ENVIRONMENT.txt"]
RUN mkdir -p /home/user/workspace/output /home/user/workspace/work      && chown -R user:user /home/user/workspace
