FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 shapely==2.1.2 rasterio==1.4.3
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
