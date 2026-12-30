FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      libglu1-mesa libxt6 libxrender1 libxkbcommon-x11-0 libxcb-xinerama0      libxcb-cursor0 libnss3 libasound2 libpulse0 libfontconfig1 libdbus-1-3      libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0      libpulse-mainloop-glib0 qt5dxcb-plugin libsm6      libgomp1 xvfb xauth && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir      numpy==1.26.4 scipy==1.17.1 nibabel==5.4.2 pynrrd==1.1.3
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN echo 'ac76c5061a8fff20d4e59732855f74360930fd4891450085bcbc6a8eb1a1f4ade9a1ca4fc633142661b714dbe8c4604306079f9546e52053faa5e6f99410cf76  /opt/slicer.tar.gz' | sha512sum -c -      && mkdir /opt/slicer && tar -xzf /opt/slicer.tar.gz --strip-components=1 -C /opt/slicer      && chown -R user:user /opt/slicer      && rm /opt/slicer.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=4
COPY assets/input/ /home/user/input/
COPY ["assets/LICENSE_DATA.txt", "/home/user/LICENSE_DATA.txt"]
COPY ["assets/SOURCES.txt", "/home/user/SOURCES.txt"]
COPY ["assets/TASK.txt", "/home/user/TASK.txt"]
RUN mkdir -p /home/user/output      && chown -R user:user /home/user/input /home/user/output /home/user/TASK.txt      && python3 -c 'import sys,numpy,scipy,nibabel,nrrd; assert sys.version_info >= (3,12)'
RUN mkdir -p /home/user/.cache/slicer.org /home/user/.config/slicer.org      && chown -R user:user /home/user/.cache/slicer.org /home/user/.config/slicer.org
COPY smoke.py /opt/slicer/image-smoke.py
USER user
RUN xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings      --ignore-slicerrc --python-script /opt/slicer/image-smoke.py      && rm /opt/slicer/image-smoke.py
USER root
COPY ["assets/slicer.desktop", "/usr/share/applications/slicer.desktop"]
