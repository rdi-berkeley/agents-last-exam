FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends      qgis python3-qgis grass-core gdal-bin python3-gdal python3.10      python3-scipy python3-numpy python3-pil python3-matplotlib python3-rasterio      python3-shapely python3-requests xvfb xauth libgl1-mesa-dri libopengl0      libxcb-xinerama0 libxcb-cursor0 libxkbcommon-x11-0 libegl1 libxt6      fonts-dejavu-core poppler-utils && rm -rf /var/lib/apt/lists/*
ADD assets/paraview-5.13.3.tar.gz /
COPY sitecustomize.py /usr/lib/python3/dist-packages/sitecustomize.py
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.13.1 Pillow==10.4.0      && python3 -c 'import sys; assert sys.version_info >= (3,12)'      && /opt/paraview/bin/pvpython --version
COPY assets/input/ /workspace/input/
COPY assets/ETALAB_OPEN_LICENSE_2.0.md /workspace/input/ETALAB_OPEN_LICENSE_2.0.md
RUN mkdir -p /workspace/output && chown user:user /workspace/output      && chmod -R a+rX /workspace/input
ENV LIBGL_ALWAYS_SOFTWARE=1 VTK_SMP_MAX_THREADS=8
ENV PATH=/opt/paraview/bin:${PATH}
WORKDIR /workspace
