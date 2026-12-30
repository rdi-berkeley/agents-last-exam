FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      unzip gerbv libnss3 libatk-bridge2.0-0 libdrm2 libgbm1 libasound2 libxss1      libgtk-3-0 libxshmfence1 fonts-noto-cjk      && rm -rf /var/lib/apt/lists/*
RUN curl -fL --retry 3 --max-time 600      https://image.easyeda.com/files/easyeda-pro-linux-x64-4.1.105.zip      -o /tmp/easyeda-pro.zip      && echo '6d5bd29f97dddc693f3a019c270965dec9a6cb96b7c605c7d7bd807f34dce64c  /tmp/easyeda-pro.zip' | sha256sum -c -      && unzip -q /tmp/easyeda-pro.zip 'easyeda-pro/*' -d /opt      && chmod 755 /opt/easyeda-pro/easyeda-pro /opt/easyeda-pro/chrome_crashpad_handler      && rm /tmp/easyeda-pro.zip
COPY configure-easyeda.py /tmp/configure-easyeda.py
RUN python3 /tmp/configure-easyeda.py /opt/easyeda-pro/resources/app/app.js      && rm /tmp/configure-easyeda.py
COPY easyeda-pro /usr/local/bin/easyeda-pro
COPY ["assets/easyeda-pro.desktop", "/usr/share/applications/easyeda-pro.desktop"]
RUN chmod 755 /usr/local/bin/easyeda-pro      && python3 -c 'import sys; import PIL; assert sys.version_info >= (3, 12)'      && ! ldd /opt/easyeda-pro/easyeda-pro | grep 'not found'
RUN install -d -o user -g user -m 700 /home/user/Documents/EasyEDA-Pro
COPY --chown=user:user assets/licence/lceda-pro-activation.json /home/user/Documents/EasyEDA-Pro/lceda-pro-activation.txt
RUN chmod 600 /home/user/Documents/EasyEDA-Pro/lceda-pro-activation.txt
COPY assets/public/ /home/user/input/
RUN mkdir -p /home/user/output      && chown -R user:user /home/user/input /home/user/output
