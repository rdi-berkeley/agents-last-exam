FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

COPY build-revision /opt/pnid-image-revision

RUN curl -fsSLo /tmp/pnid-chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb      && apt-get update      && apt-get install -y --no-install-recommends /tmp/pnid-chrome.deb      && rm -f /tmp/pnid-chrome.deb      && rm -rf /var/lib/apt/lists/*

COPY assets/software /home/user/software
COPY assets/input /home/user/input
RUN python3 -m pip install --no-cache-dir --no-index        --find-links=/home/user/software/annotator/vendor        Flask==3.1.3 numpy==2.2.6 opencv-python-headless==5.0.0.93      && python3 -c 'import sys, flask, numpy, cv2, PIL; assert sys.version_info >= (3, 12)'      && command -v google-chrome      && mkdir -p /home/user/output /home/user/software/sessions      && chown -R user:user /home/user/input /home/user/software /home/user/output

ENV PNID_MANUAL_ONLY=1
ENV PNID_OUTPUT_DIR=/home/user/output
ENV PNID_UPLOAD_DIR=/home/user/software/sessions
ENV FLASK_DEBUG=0
ENV OPENBLAS_NUM_THREADS=1
ENV OMP_NUM_THREADS=1
