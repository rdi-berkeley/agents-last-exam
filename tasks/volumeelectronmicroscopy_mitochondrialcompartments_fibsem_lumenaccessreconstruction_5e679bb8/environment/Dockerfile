FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      xvfb xauth libglu1-mesa libgl1-mesa-dri libopengl0 libpulse-mainloop-glib0      libnss3 libasound2 libxkbcommon-x11-0 libxcb-xinerama0 libxcb-icccm4      libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-cursor0      libpcre2-16-0 qt5dxcb-plugin libsm6 g++      && rm -rf /var/lib/apt/lists/*
ADD assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/
RUN ln -s /opt/Slicer-5.12.4-linux-amd64 /opt/slicer
ENV QTWEBENGINE_DISABLE_SANDBOX=1 LIBGL_ALWAYS_SOFTWARE=1      OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=8 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=8      PYTHONDONTWRITEBYTECODE=1
RUN /opt/slicer/bin/PythonSlicer -m pip install --no-cache-dir      numpy==2.4.6 scipy==1.17.1 scikit-image==0.25.2      && python3 -m pip install --no-cache-dir      numpy==2.4.6 scipy==1.17.1 scikit-image==0.25.2 pynrrd==1.1.3
COPY assets/input/ /home/user/workspace/input/
COPY helper/ /home/user/workspace/helper/
COPY ["assets/docs/OUTPUT_CONTRACT.txt", "/home/user/workspace/OUTPUT_CONTRACT.txt"]
COPY ["assets/docs/SOURCES_AND_LICENSE_EN.txt", "/home/user/workspace/SOURCES_AND_LICENSE_EN.txt"]
COPY ["assets/docs/START_HERE_EN.txt", "/home/user/workspace/START_HERE_EN.txt"]
COPY runtime_probe.py make_manifest.py /opt/vem/
RUN mkdir -p /home/user/workspace/work /home/user/workspace/output      && python3 /opt/vem/make_manifest.py      && install -d -o user -g user -m 0755 /home/user/.cache/slicer.org         /home/user/.cache/slicer.org/Slicer-tmp /home/user/.cache/slicer.org/Slicer-tmp/Slicer-tmpIO      && chown -R user:user /home/user/workspace      && runuser -u user -- env HOME=/home/user VEM_RUNTIME_REPORT=/home/user/workspace/work/runtime.json         xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings         --ignore-slicerrc --disable-cli-modules --python-script /opt/vem/runtime_probe.py      && mv /home/user/workspace/work/runtime.json /opt/vem/runtime.json      && chmod -R a-w /home/user/workspace/input /home/user/workspace/helper      && chmod a-w /home/user/workspace/*.txt /home/user/workspace/package_manifest.json
