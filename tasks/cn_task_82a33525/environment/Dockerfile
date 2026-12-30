FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      librecad libreoffice-calc fonts-noto-cjk      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir      ezdxf==1.4.2 openpyxl==3.1.5 matplotlib==3.10.8 Pillow==12.0.0      && python3 -c 'import sys, ezdxf, openpyxl; assert sys.version_info >= (3, 12)'
COPY assets/input/ /home/user/input/
RUN chown -R root:root /home/user/input && chmod -R a-w /home/user/input      && install -d -o user -g user /home/user/output
