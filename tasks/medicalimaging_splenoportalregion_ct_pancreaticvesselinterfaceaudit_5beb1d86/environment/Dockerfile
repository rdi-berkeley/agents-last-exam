FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      libglu1-mesa libpulse-mainloop-glib0 libnss3 libxss1 libasound2 libxtst6      libxrender1 libxi6 libxkbcommon-x11-0 libxcb-xinerama0 libxcb-icccm4      libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-cursor0      libopengl0 libegl1 libgl1-mesa-dri libpcre2-16-0 qt5dxcb-plugin libsm6 xvfb xauth      && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN echo '311a3d2a52046b344c44c160a7232d977d7b73cd4961dd5295eea1879c6aa370  /opt/slicer.tar.gz' | sha256sum -c -      && mkdir -p /opt/slicer && tar -xzf /opt/slicer.tar.gz -C /opt/slicer --strip-components=1      && rm /opt/slicer.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.17.1 nibabel==5.4.2      && python3 -c 'import sys; assert sys.version_info >= (3, 12)'
COPY assets/input/ /home/user/input/
COPY ["assets/LICENSE_DATA.txt", "/home/user/LICENSE_DATA.txt"]
COPY ["assets/SOURCES.txt", "/home/user/SOURCES.txt"]
RUN chmod -R a-w /home/user/input && mkdir -p /home/user/output /home/user/work      && chown user:user /home/user/output /home/user/work      && install -d -o user -g user /home/user/.cache /home/user/.config         /home/user/.cache/slicer.org /home/user/.config/slicer.org      && chown -R user:user /home/user/.cache/slicer.org /home/user/.config/slicer.org      && printf '[Desktop Entry]\nType=Application\nName=3D Slicer\nExec=/opt/slicer/Slicer\nTerminal=false\nCategories=Science;\n' > /usr/share/applications/slicer.desktop
COPY check_default_startup.py /opt/check_default_startup.py
RUN runuser -u user -- env HOME=/home/user QTWEBENGINE_DISABLE_SANDBOX=1 LIBGL_ALWAYS_SOFTWARE=1      OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2      timeout 240s xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window      --disable-cli-modules --python-script /opt/check_default_startup.py      && mv /home/user/work/slicer-default-startup.json /opt/slicer-default-startup.json      && rm /opt/check_default_startup.py
WORKDIR /home/user
