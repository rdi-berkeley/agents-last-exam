FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      libglu1-mesa libpulse0 libnss3 libxkbcommon-x11-0 libxcb-xinerama0      libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-randr0      libxcb-shape0 libxcb-xfixes0 libxcb-cursor0 libxtst6 libxrender1 libxi6      libfontconfig1 libasound2 libpcre2-16-0 libpulse-mainloop-glib0 qt5dxcb-plugin libsm6 xvfb xauth      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 nibabel==5.3.2 pynrrd==1.1.3
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
COPY assets/slicer.sha256 /opt/slicer.sha256
RUN cd /opt && sha256sum -c slicer.sha256 && mkdir /opt/slicer      && tar -xzf slicer.tar.gz -C /opt/slicer --strip-components=1      && rm slicer.tar.gz slicer.sha256      && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
COPY assets/input/ /home/user/input/
COPY assets/LICENSE_DATA.txt assets/DATA_SOURCES.txt /home/user/
RUN chmod -R a-w /home/user/input      && install -d -o user -g user /home/user/output /home/user/work      && printf '[Desktop Entry]\nType=Application\nName=3D Slicer\nExec=/opt/slicer/Slicer\nTerminal=false\nCategories=Science;\n' > /usr/share/applications/slicer.desktop
ENV OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 QTWEBENGINE_DISABLE_SANDBOX=1
COPY smoke.py /opt/slicer-smoke.py
RUN runuser -u user -- env XDG_CACHE_HOME=/tmp/slicer-build-cache      timeout 180 xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window      --disable-settings --ignore-slicerrc --python-script /opt/slicer-smoke.py      && rm /opt/slicer-smoke.py && rm -rf /tmp/slicer-build-cache
