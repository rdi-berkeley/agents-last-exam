FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      libglu1-mesa libgl1-mesa-dri libopengl0 libxcb-xinerama0 libxcb-cursor0      libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 qt5dxcb-plugin      libxkbcommon-x11-0 libnss3 libpulse0 libpulse-mainloop-glib0 libsm6      libasound2 libxss1 libxtst6 xvfb xauth      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 pynrrd==1.1.3 nibabel==5.3.2
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer-package.tar.gz
RUN mkdir -p /opt/slicer && tar -xzf /opt/slicer-package.tar.gz -C /opt/slicer --strip-components=1      && rm /opt/slicer-package.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
USER user
RUN timeout 180s xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window      --disable-settings --ignore-slicerrc --python-code      "import numpy, scipy, vtk, slicer; print(slicer.app.applicationVersion); slicer.util.exit(0)"
USER root
COPY assets/workspace /home/user/workspace
COPY ["assets/ENVIRONMENT.txt", "/home/user/workspace/ENVIRONMENT.txt"]
COPY ["assets/OUTPUT_CONTRACT.txt", "/home/user/workspace/OUTPUT_CONTRACT.txt"]
RUN mkdir -p /home/user/workspace/output /home/user/workspace/work /home/user/Desktop      && printf '[Desktop Entry]\nType=Application\nName=3D Slicer\nExec=/opt/slicer/Slicer --ignore-slicerrc /home/user/workspace/input/start.mrb\nTerminal=false\n' > /home/user/Desktop/Slicer.desktop      && chmod +x /home/user/Desktop/Slicer.desktop      && chown -R user:user /home/user/workspace /home/user/Desktop/Slicer.desktop
