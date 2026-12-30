FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends      qgis python3-qgis gdal-bin python3-gdal python3-numpy      && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/landslide-requirements.txt
RUN python3 -m pip install --no-cache-dir -r /opt/landslide-requirements.txt      && python3 -c "import sys, fiona, rasterio, shapely, scipy, pyproj; assert sys.version_info >= (3, 12)"      && QT_QPA_PLATFORM=offscreen /usr/bin/python3 -c "from qgis.core import QgsApplication; from osgeo import gdal; app=QgsApplication([], False); app.initQgis(); assert gdal.VersionInfo()"
COPY assets/inputs/ /home/user/inputs/
COPY ["assets/SOURCES.md", "/home/user/SOURCES.md"]
RUN chown -R root:root /home/user/inputs /home/user/SOURCES.md      && find /home/user/inputs -type d -exec chmod 755 {} +      && find /home/user/inputs -type f -exec chmod 444 {} +      && chmod 444 /home/user/SOURCES.md      && install -d -o user -g user -m 755 /results
WORKDIR /home/user
