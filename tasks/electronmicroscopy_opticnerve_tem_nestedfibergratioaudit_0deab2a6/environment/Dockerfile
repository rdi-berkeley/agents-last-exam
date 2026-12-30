FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      curl ca-certificates libglu1-mesa libgl1-mesa-dri libopengl0 libnss3 libxss1      libasound2 libpulse-mainloop-glib0 libxkbcommon-x11-0 libxcb-xinerama0      libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-cursor0      libxcb-shape0 libxcb-xfixes0 libxrender1 libxi6 libxtst6 libxrandr2      libfontconfig1 libfreetype6 libdbus-1-3 libsm6 libice6 xvfb xauth      && rm -rf /var/lib/apt/lists/*
RUN curl -fL --retry 3 --max-time 900 https://download.slicer.org/bitstream/6aa1beb7ce9de556d3010204 -o /tmp/slicer.tar.gz      && echo 'ac76c5061a8fff20d4e59732855f74360930fd4891450085bcbc6a8eb1a1f4ade9a1ca4fc633142661b714dbe8c4604306079f9546e52053faa5e6f99410cf76  /tmp/slicer.tar.gz' | sha512sum -c -      && mkdir -p /opt/slicer && tar -xzf /tmp/slicer.tar.gz -C /opt/slicer --strip-components=1      && rm /tmp/slicer.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
RUN python3 -c 'import sys; assert sys.version_info >= (3, 12)'      && python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 nibabel==5.3.2 pynrrd==1.1.3 pillow==11.2.1
COPY assets/dependencies/ /tmp/slicer-dependencies/
RUN echo 'b997a34ed0e711292278e917683e604b95099952f6653aa093a6dcbffa9af09f  /tmp/slicer-dependencies/libpcre2-16-0_10.39-3ubuntu0.2_amd64.deb' | sha256sum -c -      && dpkg -i /tmp/slicer-dependencies/*.deb && rm -rf /tmp/slicer-dependencies      && install -d -o user -g user /opt/slicer/slicer.org/Extensions-34645
COPY assets/workspace/ /home/user/workspace/
COPY ["assets/workspace/ENVIRONMENT.txt", "/home/user/workspace/ENVIRONMENT.txt"]
COPY ["assets/workspace/OUTPUT_CONTRACT.txt", "/home/user/workspace/OUTPUT_CONTRACT.txt"]
COPY ["assets/workspace/START_HERE.txt", "/home/user/workspace/START_HERE.txt"]
COPY ["workspace/helper/ExportVEM.py", "/home/user/workspace/helper/ExportVEM.py"]
COPY ["workspace/helper/vem_core.py", "/home/user/workspace/helper/vem_core.py"]
RUN mkdir -p /home/user/workspace/output /home/user/workspace/work      && chown -R user:user /home/user/workspace
ENV OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2
