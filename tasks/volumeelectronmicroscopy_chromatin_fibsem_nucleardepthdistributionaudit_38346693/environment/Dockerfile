FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      xvfb xauth libglu1-mesa libgl1-mesa-dri libopengl0 libpulse-mainloop-glib0      libnss3 libxss1 libasound2 libxt6 libxrender1 libxcomposite1 libxcursor1      libxkbcommon-x11-0 libxcb-xinerama0 libxcb-cursor0 libsm6 libice6      libxcb-icccm4 libxcb-keysyms1 libxcb-image0 libxcb-render-util0      libxcb-shape0 libxcb-xfixes0 libxcb-xkb1 libxcb-randr0 libpcre2-16-0      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 nibabel==5.3.2 pynrrd==1.1.3
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer-package.tar.gz
RUN echo 'ac76c5061a8fff20d4e59732855f74360930fd4891450085bcbc6a8eb1a1f4ade9a1ca4fc633142661b714dbe8c4604306079f9546e52053faa5e6f99410cf76  /opt/slicer-package.tar.gz' | sha512sum -c -      && mkdir -p /opt/slicer      && tar -xzf /opt/slicer-package.tar.gz -C /opt/slicer --strip-components=1      && rm /opt/slicer-package.tar.gz
RUN ldd /opt/slicer/Slicer > /opt/slicer/linkage.txt      && if grep 'not found' /opt/slicer/linkage.txt; then exit 1; fi
COPY slicer-headless /usr/local/bin/slicer-headless
COPY assets/workspace/ /home/user/workspace/
COPY ["assets/ENVIRONMENT.txt", "/home/user/workspace/ENVIRONMENT.txt"]
RUN chmod 755 /usr/local/bin/slicer-headless      && mkdir -p /home/user/workspace/output /home/user/workspace/work      && rm -f /home/user/workspace/package_manifest.json      && chown -R user:user /home/user/workspace
RUN runuser -u user -- timeout 180s slicer-headless --python-code      "import slicer, sys, numpy, scipy, vtk, SimpleITK; assert slicer.util.loadScene('/home/user/workspace/input/start.mrb'); print('NATIVE_SMOKE', slicer.app.applicationVersion, sys.version); slicer.util.exit(0)"
RUN printf 'native-build-attempt-2\n' > /opt/vem-image-build.txt
