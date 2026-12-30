FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      unzip ngspice poppler-utils libgtk-3-0 libnss3 libasound2 libgbm1      libxss1 libatk-bridge2.0-0 libxkbcommon0 libxshmfence1 xvfb      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3      matplotlib==3.10.3 shapely==2.1.1 PyMuPDF==1.26.3 openpyxl==3.1.5
COPY assets/easyeda-pro-linux-x64-4.1.105.zip /opt/easyeda-client.zip
RUN mkdir -p /opt/easyeda-unpack      && unzip -q /opt/easyeda-client.zip -d /opt/easyeda-unpack      && mv /opt/easyeda-unpack/easyeda-pro /opt/easyeda-pro      && rm -rf /opt/easyeda-unpack /opt/easyeda-client.zip      && chmod 755 /opt/easyeda-pro/easyeda-pro /opt/easyeda-pro/chrome-sandbox
COPY easyeda-pro /usr/local/bin/easyeda-pro
RUN chmod 755 /usr/local/bin/easyeda-pro      && install -d -o user -g user /home/user/Documents/EasyEDA-Pro /home/user/output /home/user/work
COPY assets/.ale-credentials/lceda.pro-activation/lceda-pro-activation.json /home/user/Documents/EasyEDA-Pro/lceda-pro-activation.txt
COPY ["assets/config.json", "/home/user/Documents/EasyEDA-Pro/config.json"]
RUN chown user:user /home/user/Documents/EasyEDA-Pro/lceda-pro-activation.txt      && chmod 600 /home/user/Documents/EasyEDA-Pro/lceda-pro-activation.txt      && chown user:user /home/user/Documents/EasyEDA-Pro/config.json
COPY assets/public/ /home/user/input/
RUN chown -R user:user /home/user/input /home/user/output /home/user/work
