FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      libglu1-mesa libpulse-mainloop-glib0 libnss3 libxss1 libasound2      libxtst6 libxrender1 libxcb-xinerama0 libxcb-cursor0 libxkbcommon-x11-0      libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0      qt5dxcb-plugin libsm6 libpcre2-16-0 xvfb xauth      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.15.3 nibabel==5.3.2
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN echo 'ac76c5061a8fff20d4e59732855f74360930fd4891450085bcbc6a8eb1a1f4ade9a1ca4fc633142661b714dbe8c4604306079f9546e52053faa5e6f99410cf76  /opt/slicer.tar.gz' | sha512sum -c -      && mkdir -p /opt/slicer && tar -xzf /opt/slicer.tar.gz -C /opt/slicer --strip-components=1      && rm /opt/slicer.tar.gz
RUN ldd /opt/slicer/Slicer > /opt/slicer/launcher-libraries.txt      && ! grep -q 'not found' /opt/slicer/launcher-libraries.txt
COPY assets/input/ /home/user/input/
COPY assets/LICENSE_DATA.txt assets/SOURCES.txt /home/user/data-license/
RUN mkdir -p /home/user/output /home/user/work      && chown user:user /home/user/output /home/user/work      && chmod -R a+rX /home/user/input /home/user/data-license /opt/slicer
ENV OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=4
