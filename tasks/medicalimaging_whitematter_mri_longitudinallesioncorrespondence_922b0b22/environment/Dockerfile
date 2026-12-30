FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && apt-get install -y --no-install-recommends      libglu1-mesa libopengl0 libegl1 libgl1-mesa-dri libpulse0 libnss3      libxrender1 libxtst6 libxi6 libxkbcommon-x11-0 libxcb-xinerama0      libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1      libxcb-render-util0 libxcb-shape0 libxcb-randr0 libxcb-xfixes0      libasound2 libgomp1 libx11-xcb1 libfontconfig1 libpcre2-16-0 xvfb xauth      && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer-5.12.4-linux.tar.gz /opt/slicer.tar.gz
RUN echo '311a3d2a52046b344c44c160a7232d977d7b73cd4961dd5295eea1879c6aa370  /opt/slicer.tar.gz' | sha256sum -c -      && mkdir -p /opt/slicer && tar -xzf /opt/slicer.tar.gz -C /opt/slicer --strip-components=1      && rm /opt/slicer.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 nibabel==5.4.2 pynrrd==1.1.3
COPY assets/input/ /home/user/workspace/input/
COPY ["assets/ATTRIBUTION.txt", "/home/user/workspace/ATTRIBUTION.txt"]
RUN chown -R root:root /home/user/workspace      && chmod -R a+rX /home/user/workspace && chmod -R a-w /home/user/workspace/input      && install -d -o user -g user /home/user/workspace/work /home/user/workspace/output
ENV OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2
RUN runuser -u user -- env QTWEBENGINE_DISABLE_SANDBOX=1 LIBGL_ALWAYS_SOFTWARE=1      xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc      --python-code 'import slicer; assert slicer.app.applicationVersion == "5.12.4"; assert slicer.util.loadScene("/home/user/workspace/input/start.mrb"); assert slicer.util.getNode("BaselineFLAIR"); slicer.app.exit(0)'
