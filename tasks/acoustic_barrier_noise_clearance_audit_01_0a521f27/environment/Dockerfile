FROM ghcr.io/astral-sh/uv:0.9.18 AS uv
FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl gnupg      && curl -fsSL https://download.qgis.org/downloads/qgis-archive-keyring.gpg -o /usr/share/keyrings/qgis-archive-keyring.gpg      && echo 'deb [signed-by=/usr/share/keyrings/qgis-archive-keyring.gpg] https://qgis.org/ubuntu-ltr jammy main' > /etc/apt/sources.list.d/qgis.list      && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends qgis python3-qgis gdal-bin python3-gdal python3-numpy python3-scipy      && rm -rf /var/lib/apt/lists/*
ENV UV_PYTHON_INSTALL_DIR=/opt/python
RUN uv python install 3.12.12      && ln -sf /opt/python/cpython-3.12.12-linux-x86_64-gnu/bin/python3.12 /usr/local/bin/python3      && uv pip install --python /usr/local/bin/python3 --system --break-system-packages numpy==2.2.6 shapely==2.1.2 rasterio==1.4.3 Pillow==11.3.0 scipy==1.15.3      && python3 -c 'import sys, shapely, rasterio; assert sys.version_info >= (3,12); print(shapely.__version__, rasterio.__gdal_version__)'      && QT_QPA_PLATFORM=offscreen /usr/bin/python3 -c 'from qgis.core import Qgis; assert Qgis.QGIS_VERSION_INT >= 34400; print(Qgis.QGIS_VERSION)'
COPY assets/input/ /home/user/input/
RUN chown -R root:root /home/user/input && chmod 0555 /home/user/input && chmod 0444 /home/user/input/*      && install -d -o user -g user /home/user/output /home/user/work
