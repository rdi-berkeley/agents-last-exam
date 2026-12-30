FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg bzip2      && curl -fsSL --retry 3 https://download.qgis.org/downloads/qgis-archive-keyring.gpg -o /usr/share/keyrings/qgis-archive-keyring.gpg      && printf 'deb [signed-by=/usr/share/keyrings/qgis-archive-keyring.gpg] https://qgis.org/ubuntugis-ltr jammy main\n' > /etc/apt/sources.list.d/qgis.list      && apt-get update      && apt-get install -y --no-install-recommends qgis python3-qgis gdal-bin python3-gdal python3-numpy python3-scipy python3-shapely python3-rasterio python3-pil      && /usr/bin/python3 -c 'from qgis.core import Qgis; from osgeo import gdal; assert Qgis.QGIS_VERSION_INT >= 34400; print(Qgis.QGIS_VERSION, gdal.VersionInfo())'      && rm -rf /var/lib/apt/lists/*
COPY assets/micromamba-2.3.3.tar.bz2 /opt/gdal-installer/micromamba.tar.bz2
RUN echo 'e7274528ceb9c20d048a428d6c22d7e02e268f8ffb762c4c365422347c8b8ba2  /opt/gdal-installer/micromamba.tar.bz2' | sha256sum -c -      && tar -xjf /opt/gdal-installer/micromamba.tar.bz2 -C /opt/gdal-installer bin/micromamba      && /opt/gdal-installer/bin/micromamba create -y -r /opt/gdal-build-cache -p /opt/gdal -c conda-forge --strict-channel-priority 'python=3.11' 'gdal=3.8.5'      && /opt/gdal/bin/python -c 'from osgeo import gdal; assert int(gdal.VersionInfo()) >= 3080000; print(gdal.VersionInfo())'      && mkdir /opt/gdal-cli      && for executable in /opt/gdal/bin/gdal* /opt/gdal/bin/ogr* /opt/gdal/bin/nearblack; do ln -s "$executable" "/opt/gdal-cli/$(basename "$executable")"; done      && rm -rf /opt/gdal-build-cache /opt/gdal-installer
ENV PATH=/opt/gdal-cli:${PATH}
COPY assets/input/ /home/user/input/
RUN chown -R root:root /home/user/input && chmod 0555 /home/user/input && chmod 0444 /home/user/input/*      && install -d -o user -g user /home/user/output /home/user/work
WORKDIR /home/user
