FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
COPY assets/input /home/user/input
COPY assets/software /home/user/software
RUN python3 -m pip install --no-cache-dir --no-index --find-links=/home/user/software/annotator/vendor flask numpy opencv-python-headless      && python3 -c 'import sys, flask, numpy, cv2, PIL; assert sys.version_info >= (3, 12)'
RUN curl -fsSL https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o /tmp/pnid-chrome.deb      && apt-get update      && apt-get install -y --no-install-recommends /tmp/pnid-chrome.deb      && rm /tmp/pnid-chrome.deb      && rm -rf /var/lib/apt/lists/*      && google-chrome --version
RUN install -d -o user -g user /home/user/output /home/user/software/sessions      && chown -R user:user /home/user/input /home/user/software
ENV PNID_MANUAL_ONLY=1
ENV PNID_OUTPUT_DIR=/home/user/output
ENV PNID_UPLOAD_DIR=/home/user/software/sessions
ENV FLASK_DEBUG=0
ENV OPENBLAS_NUM_THREADS=1
ENV OMP_NUM_THREADS=1
WORKDIR /home/user
