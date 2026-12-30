FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
COPY assets/lceda-pro-linux-x64-4.1.78.zip /opt/lceda-client.zip
RUN echo 'd437f7ae3541d16885430dd6480ac2f59dcad8df68307175f3fc17b2176bf60e  /opt/lceda-client.zip' | sha256sum -c -      && mkdir -p /opt/apps && python3 -c "import zipfile; archive=zipfile.ZipFile('/opt/lceda-client.zip'); archive.extractall('/opt/apps', [name for name in archive.namelist() if name.startswith('lceda-pro/')])"      && rm /opt/lceda-client.zip      && chmod +x /opt/apps/lceda-pro/lceda-pro /opt/apps/lceda-pro/chrome_crashpad_handler
COPY assets/wheels/ /opt/controller-wheels/
COPY requirements.txt /opt/controller-requirements.txt
RUN python3 -m pip install --no-index --no-cache-dir --find-links=/opt/controller-wheels -r /opt/controller-requirements.txt      && rm -rf /opt/controller-wheels
COPY lceda-pro /usr/local/bin/lceda-pro
COPY ["assets/app-config.json", "/home/user/Documents/LCEDA-Pro/config.json"]
COPY assets/.ale-credentials/lceda.pro-activation/lceda-pro-activation.json /home/user/Documents/LCEDA-Pro/lceda-pro-activation.txt
COPY assets/input/ /home/user/input/
COPY ["assets/lceda-pro.desktop", "/home/user/Desktop/lceda-pro.desktop"]
RUN chmod 755 /usr/local/bin/lceda-pro /home/user/Desktop/lceda-pro.desktop      && chmod 600 /home/user/Documents/LCEDA-Pro/lceda-pro-activation.txt      && mkdir -p /home/user/output /home/user/.cache/controller      && chown -R user:user /home/user/input /home/user/output /home/user/Desktop /home/user/Documents/LCEDA-Pro /home/user/.cache/controller
