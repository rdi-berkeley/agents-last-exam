FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

RUN apt-get update && apt-get install -y --no-install-recommends      libglu1-mesa libpulse-mainloop-glib0 libnss3 libasound2 libsm6      libxrender1 libxtst6 libxi6 libxkbcommon-x11-0 libxcb-icccm4      libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0      libxcb-xinerama0 libxcb-xfixes0 libxcb-shape0 libxcb-util1 libx11-xcb1      libpcre2-16-0 libxcb-cursor0 libxcb-xinput0 libopengl0      xvfb xauth && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /tmp/slicer.tar.gz
RUN echo '311a3d2a52046b344c44c160a7232d977d7b73cd4961dd5295eea1879c6aa370  /tmp/slicer.tar.gz' | sha256sum -c -      && mkdir -p /opt/slicer      && tar -xzf /tmp/slicer.tar.gz -C /opt/slicer --strip-components=1      && rm /tmp/slicer.tar.gz      && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.14.1 nibabel==5.3.2 pynrrd==1.1.3      && /opt/slicer/bin/PythonSlicer -m pip install --no-cache-dir pynrrd==1.1.3
COPY assets/public/ /home/user/
RUN mkdir -p /home/user/output      && install -d -o user -g user /home/user/.cache /home/user/.cache/slicer.org      && chown -R user:user /home/user/input /home/user/output      && chmod -R a+rX /opt/slicer /home/user/input      && printf '[Desktop Entry]\nType=Application\nName=3D Slicer\nExec=/opt/slicer/Slicer\nTerminal=false\nCategories=Science;\n' > /usr/share/applications/slicer.desktop
ENV OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2 LIBGL_ALWAYS_SOFTWARE=1
RUN runuser -u user -- timeout 90 xvfb-run -a Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc      --python-code 'import slicer; assert slicer.util.loadScene("/home/user/input/start.mrb"); print(slicer.app.applicationVersion); slicer.app.exit(0)'
