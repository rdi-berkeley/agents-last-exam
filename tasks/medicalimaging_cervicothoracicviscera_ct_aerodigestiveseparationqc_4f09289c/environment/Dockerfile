FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      libglu1-mesa libpulse-mainloop-glib0 libnss3 libasound2 qt5dxcb-plugin      libsm6 libxrender1 libxext6 libopengl0 libxcb-xinerama0 libxcb-cursor0 xvfb xauth      && rm -rf /var/lib/apt/lists/*
RUN curl -fL --retry 3 -o /tmp/slicer.tar.gz      https://slicer-packages.kitware.com/api/v1/item/6aa1beb7ce9de556d3010204/download      && echo 'ac76c5061a8fff20d4e59732855f74360930fd4891450085bcbc6a8eb1a1f4ade9a1ca4fc633142661b714dbe8c4604306079f9546e52053faa5e6f99410cf76  /tmp/slicer.tar.gz' | sha512sum -c -      && mkdir -p /opt/slicer      && tar -xzf /tmp/slicer.tar.gz -C /opt/slicer --strip-components=1      && rm /tmp/slicer.tar.gz      && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.17.1 nibabel==5.4.2      pynrrd==1.1.3 matplotlib==3.10.8      && python3 -c 'import sys,numpy,scipy,nibabel,nrrd; assert sys.version_info >= (3,12)'
COPY assets/input/ /home/user/input/
COPY assets/LICENSE_DATA.txt /home/user/input/LICENSE_DATA.txt
RUN echo '8140804759d882ae425c64227d9d2e74a1f4efa469a88a831f3c98704a7bfe72  /home/user/input/ct.nii.gz' | sha256sum -c -      && chmod -R a-w /home/user/input      && install -d -o user -g user /home/user/output /home/user/work
