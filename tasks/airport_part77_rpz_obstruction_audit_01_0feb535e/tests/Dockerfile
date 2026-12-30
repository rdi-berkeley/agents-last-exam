FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN python3 -c 'import sys; assert sys.version_info >= (3, 12)'      && python3 -m pip install --no-cache-dir numpy==2.2.6 shapely==2.1.2 rasterio==1.4.3
