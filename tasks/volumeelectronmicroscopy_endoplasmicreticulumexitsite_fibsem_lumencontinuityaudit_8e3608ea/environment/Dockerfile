FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libglu1-mesa libpulse-mainloop-glib0 libnss3 qt5dxcb-plugin libpcre2-16-0 libsm6 libasound2 libxrender1 libxt6 libxcomposite1 libxcursor1 libxi6 libxrandr2 libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-xinerama0 libxcb-xfixes0 libxcb-shape0 libxcb-cursor0 xvfb xauth && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN echo '311a3d2a52046b344c44c160a7232d977d7b73cd4961dd5295eea1879c6aa370  /opt/slicer.tar.gz' | sha256sum -c - && mkdir /opt/slicer && tar -xzf /opt/slicer.tar.gz -C /opt/slicer --strip-components=1 && rm /opt/slicer.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
COPY smoke.py /opt/slicer-smoke.py
COPY smoke_views.py /opt/smoke_views.py
COPY NativeScaleSlices.py /opt/slicer/lib/Slicer-5.12/qt-scripted-modules/NativeScaleSlices.py
COPY assets/workspace/ /home/user/workspace/
COPY ["assets/ENVIRONMENT.txt", "/home/user/workspace/ENVIRONMENT.txt"]
COPY ["assets/slicer.desktop", "/home/user/Desktop/slicer.desktop"]
RUN mkdir -p /home/user/workspace/work /home/user/workspace/output && chown -R user:user /home/user/workspace/work /home/user/workspace/output /home/user/Desktop && chmod -R a-w /home/user/workspace/input && chmod +x /home/user/Desktop/slicer.desktop
ENV OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=4
WORKDIR /home/user/workspace
USER user
RUN timeout 180 xvfb-run -a Slicer --no-splash --disable-settings --ignore-slicerrc --python-script /opt/slicer-smoke.py
USER root
