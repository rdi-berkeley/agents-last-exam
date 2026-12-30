FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libnss3 libatk-bridge2.0-0 libgtk-3-0 libgbm1 libasound2 xvfb xdotool unzip poppler-utils tesseract-ocr fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir playwright==1.56.0 pymupdf==1.26.6 shapely==2.1.2 reportlab==4.4.5 weasyprint==66.0
COPY assets/lceda-pro.zip /opt/lceda-pro.zip
RUN (unzip -q /opt/lceda-pro.zip -d /opt/lceda || test "$?" = 1) && test -f /opt/lceda/lceda-pro/resources/app/app.js && rm /opt/lceda-pro.zip && chmod +x /opt/lceda/lceda-pro/lceda-pro && chown -R user:user /opt/lceda
COPY assets/.ale-credentials/lceda.pro-activation/lceda-pro-activation.json /home/user/Documents/LCEDA-Pro/lceda-pro-activation.txt
COPY assets/Interface_Board.epro2 assets/START_HERE.txt /home/user/input/
COPY lceda-pro /usr/local/bin/lceda-pro
RUN mkdir -p /home/user/output /home/user/Desktop && printf '%s\n' '{"type":"OFFLINE","lang":"en","logEnable":false}' > /home/user/Documents/LCEDA-Pro/config.json && chmod 600 /home/user/Documents/LCEDA-Pro/lceda-pro-activation.txt && chmod 755 /usr/local/bin/lceda-pro && chown -R user:user /home/user/input /home/user/output /home/user/Documents/LCEDA-Pro && printf '%s\n' '[Desktop Entry]' 'Type=Application' 'Name=LCEDA Professional' 'Exec=/usr/local/bin/lceda-pro' 'Terminal=false' 'Icon=/opt/lceda/lceda-pro/icon/icon_128x128.png' > /home/user/Desktop/LCEDA.desktop && chmod 755 /home/user/Desktop/LCEDA.desktop && chown user:user /home/user/Desktop/LCEDA.desktop
COPY activate.py /opt/activate.py
RUN python3 /opt/activate.py && rm /opt/activate.py && chown -R user:user /home/user/Documents/LCEDA-Pro
