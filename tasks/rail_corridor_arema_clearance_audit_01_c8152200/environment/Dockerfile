FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg      && curl -fsSL https://download.qgis.org/downloads/qgis-archive-keyring.gpg -o /usr/share/keyrings/qgis-archive-keyring.gpg      && printf 'deb [signed-by=/usr/share/keyrings/qgis-archive-keyring.gpg] https://qgis.org/ubuntu-ltr jammy main\n' > /etc/apt/sources.list.d/qgis.list      && apt-get update && apt-get install -y --no-install-recommends qgis python3-qgis gdal-bin python3-gdal python3-numpy      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 shapely==2.1.2 rasterio==1.4.3      && QT_QPA_PLATFORM=offscreen /usr/bin/python3 -c 'from qgis.core import Qgis; assert Qgis.QGIS_VERSION_INT >= 34400, Qgis.QGIS_VERSION'
COPY assets/input/ /home/user/input/
RUN chmod -R a+rX /home/user/input      && chown -R user:user /home/user/input      && chmod 0444 /home/user/input/* && chmod 0555 /home/user/input      && install -d -o user -g user /home/user/output /home/user/work
LABEL org.agentslastexam.validation-revision="boundary-audit-20261127"
