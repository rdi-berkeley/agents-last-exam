FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends unzip libgtk-3-0 libnss3 libasound2 libgbm1 libxss1 libatk-bridge2.0-0 libxkbcommon0 libnotify4 libsecret-1-0 libfuse2 && rm -rf /var/lib/apt/lists/*
RUN python3 -c 'import sys; assert sys.version_info >= (3, 12)' && python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 shapely==2.1.2 networkx==3.4.2 Pillow==11.3.0 PyMuPDF==1.26.5
COPY assets/lceda-pro-linux-x64-4.1.105.zip /opt/lceda-install.zip
RUN mkdir -p /opt/apps && LC_ALL=C.UTF-8 unzip -q /opt/lceda-install.zip 'lceda-pro/*' -d /opt/apps && rm /opt/lceda-install.zip
RUN chmod +x /opt/apps/lceda-pro/lceda-pro /opt/apps/lceda-pro/chrome_crashpad_handler
RUN chmod 4755 /opt/apps/lceda-pro/chrome-sandbox
COPY lceda-pro /usr/local/bin/lceda-pro
COPY import-project.py /opt/lceda-task/import-project.py
COPY ["assets/lceda-pro.desktop", "/usr/share/applications/lceda-pro.desktop"]
COPY ["assets/config.json", "/home/user/Documents/LCEDA-Pro/config.json"]
COPY assets/.ale-credentials/lceda.pro-activation/lceda-pro-activation.json /home/user/Documents/LCEDA-Pro/lceda-pro-activation.txt
COPY assets/Assembly.epro2 assets/Acceptance_Conditions.html assets/Service_fixture.json /home/user/input/
RUN chmod 755 /usr/local/bin/lceda-pro && chmod 600 /home/user/Documents/LCEDA-Pro/lceda-pro-activation.txt && mkdir -p /home/user/output /home/user/Desktop && cp /usr/share/applications/lceda-pro.desktop /home/user/Desktop/ && chmod +x /home/user/Desktop/lceda-pro.desktop && chown -R user:user /home/user/Documents/LCEDA-Pro /home/user/input /home/user/output /home/user/Desktop/lceda-pro.desktop
