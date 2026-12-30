FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends unzip libnss3 libatk-bridge2.0-0 libdrm2 libgbm1 libasound2 libxss1 libgtk-3-0 libsecret-1-0 libgconf-2-4 fonts-noto-cjk python3-pip ca-certificates && rm -rf /var/lib/apt/lists/*
RUN /usr/bin/python3 -m pip install --no-cache-dir uv==0.9.9 && UV_PYTHON_INSTALL_DIR=/opt/python /usr/bin/python3 -m uv python install 3.12 && ln -sf "$(find /opt/python -path '*/bin/python3.12' -type f | head -1)" /usr/local/bin/python3
RUN /usr/bin/python3 -m uv pip install --python /usr/local/bin/python3 --no-cache pymupdf==1.26.6 openpyxl==3.1.5 pillow==12.0.0 gerbonara==1.5.0 cairosvg==2.8.2 cryptography==46.0.3
COPY assets/easyeda-pro-linux-x64-4.1.105.zip /opt/easyeda-client.zip
RUN unzip -q /opt/easyeda-client.zip -d /opt && rm /opt/easyeda-client.zip && chmod +x /opt/easyeda-pro/easyeda-pro && chmod 4755 /opt/easyeda-pro/chrome-sandbox
COPY easyeda-pro /usr/local/bin/easyeda-pro
RUN chmod +x /usr/local/bin/easyeda-pro && mkdir -p /home/user/input /home/user/output && chown -R user:user /home/user/input /home/user/output
COPY assets/input/ /home/user/input/
RUN chmod -R a+rX /home/user/input && chown -R user:user /home/user/input
COPY --chown=user:user --chmod=0600 assets/.ale-credentials/lceda.pro-activation/lceda-pro-activation.json /home/user/Documents/EasyEDA-Pro/lceda-pro-activation.txt
COPY --chown=user:user ["assets/easyeda-config.json", "/home/user/Documents/EasyEDA-Pro/config.json"]
RUN chown -R user:user /home/user/Documents/EasyEDA-Pro && chmod 0700 /home/user/Documents/EasyEDA-Pro
