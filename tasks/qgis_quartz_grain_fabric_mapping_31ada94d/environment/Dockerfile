FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      qgis python3-qgis qgis-providers gdal-bin python3-gdal python3-numpy python3-scipy      python3-fiona python3-rasterio python3-shapely python3-skimage python3-opencv      ffmpeg sqlite3 poppler-utils      && rm -rf /var/lib/apt/lists/*
COPY assets/case /case
RUN mkdir -p /home/user/results      && chown -R user:user /case /home/user/results      && /usr/bin/python3 -c "import qgis.core, osgeo.gdal, numpy, scipy, fiona, rasterio, shapely, skimage, cv2"      && python3 -c "import sys; assert sys.version_info >= (3, 12), sys.version"
