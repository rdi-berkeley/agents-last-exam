FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN python3 -c 'import sys; assert sys.version_info >= (3, 12)' && python3 -m pip install --no-cache-dir shapely==2.1.2 Pillow==11.3.0 PyMuPDF==1.26.5 numpy==2.2.6
