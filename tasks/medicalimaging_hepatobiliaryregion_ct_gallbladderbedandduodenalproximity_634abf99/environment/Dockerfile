FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libglu1-mesa libpulse-mainloop-glib0 libnss3 libasound2 libxss1 libxtst6 libxkbcommon-x11-0 libxcb-xinerama0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-xinput0 libopengl0 libegl1 libgl1-mesa-dri libqt5gui5 libqt5widgets5 libqt5svg5 libqt5xml5 libqt5xmlpatterns5 libqt5multimedia5 libqt5multimediawidgets5 libqt5opengl5 libqt5network5 libqt5printsupport5 xvfb xauth && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN mkdir -p /opt/slicer && tar -xzf /opt/slicer.tar.gz --strip-components=1 -C /opt/slicer && rm /opt/slicer.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.14.1 nibabel==5.3.2 pynrrd==1.1.3
RUN XDG_CACHE_HOME=/opt/build-cache XDG_CONFIG_HOME=/opt/build-config LIBGL_ALWAYS_SOFTWARE=1 timeout 90 xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-code "import slicer; slicer.app.exit(0 if slicer.app.applicationVersion == '5.12.4' else 1)" && rm -rf /opt/build-cache /opt/build-config
COPY assets/input/ /home/user/input/
RUN chmod -R a-w /home/user/input && mkdir -p /home/user/output /home/user/work && chown user:user /home/user/output /home/user/work
ENV OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1
