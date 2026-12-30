FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg      && mkdir -p /etc/apt/keyrings      && curl -fsSL https://download.qgis.org/downloads/qgis-archive-keyring.gpg -o /etc/apt/keyrings/qgis-archive-keyring.gpg      && echo 'deb [signed-by=/etc/apt/keyrings/qgis-archive-keyring.gpg] https://qgis.org/ubuntu-ltr jammy main' > /etc/apt/sources.list.d/qgis.list      && apt-get update      && apt-get install -y --no-install-recommends qgis python3-qgis gdal-bin python3-gdal python3-numpy python3-scipy python3-shapely python3-rasterio python3-pil python3-matplotlib sqlite3      && rm -rf /var/lib/apt/lists/*
COPY assets/input/ /home/user/input/
RUN chown -R root:root /home/user/input && chmod 755 /home/user/input      && chmod 444 /home/user/input/*      && install -d -o user -g user /home/user/output /home/user/work
WORKDIR /home/user
