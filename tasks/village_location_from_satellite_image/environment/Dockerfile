FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright

RUN python3 -m pip install --no-cache-dir playwright==1.55.0      && python3 -m playwright install --with-deps chromium      && chmod -R a+rX /opt/playwright      && ln -s /opt/playwright/chromium-*/chrome-linux/chrome /usr/local/lib/chromium-bin      && rm -rf /var/lib/apt/lists/*

COPY chromium /usr/local/bin/chromium
COPY ["assets/chromium.desktop", "/usr/share/applications/chromium.desktop"]
COPY assets/OSINT_map.png /home/user/input/OSINT_map.png

RUN chmod 755 /usr/local/bin/chromium      && chmod 644 /home/user/input/OSINT_map.png      && python3 -c 'import sys; from PIL import Image; assert sys.version_info >= (3, 12); Image.open("/home/user/input/OSINT_map.png").verify()'      && chromium --version
