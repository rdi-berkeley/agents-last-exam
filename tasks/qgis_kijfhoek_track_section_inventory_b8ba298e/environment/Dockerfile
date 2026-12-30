FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      qgis python3-qgis python3-gdal gdal-bin python3-pip python3-numpy python3-pil      && /usr/bin/python3 -m pip install --no-cache-dir numpy==1.24.4 scipy==1.10.1 shapely==2.0.6      && rm -rf /var/lib/apt/lists/*
RUN python3 -c 'import sys; assert sys.version_info >= (3, 12)'      && QT_QPA_PLATFORM=offscreen /usr/bin/python3 -c 'from qgis.core import QgsApplication; from scipy.optimize import milp; import shapely; app=QgsApplication([],False); app.initQgis(); app.exitQgis()'
COPY assets/public/ /home/user/input/
RUN chown -R root:root /home/user/input && chmod -R a-w /home/user/input      && install -d -o user -g user /home/user/output
