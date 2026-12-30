FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl gnupg      && curl --fail --location --retry 3 https://download.qgis.org/downloads/qgis-archive-keyring.gpg -o /usr/share/keyrings/qgis-archive-keyring.gpg      && printf 'deb [signed-by=/usr/share/keyrings/qgis-archive-keyring.gpg] https://qgis.org/ubuntu-ltr jammy main\n' > /etc/apt/sources.list.d/qgis.list      && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends         qgis python3-qgis gdal-bin python3-gdal python3-numpy python3-scipy python3-shapely python3-rasterio python3-pil      && rm -rf /var/lib/apt/lists/*
COPY assets/input/ /home/user/input/
RUN chown -R root:root /home/user/input && chmod 0555 /home/user/input && chmod 0444 /home/user/input/*      && install -d -o user -g user -m 0755 /home/user/output /home/user/work
