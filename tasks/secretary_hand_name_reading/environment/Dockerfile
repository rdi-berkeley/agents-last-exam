FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update      && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends          python3.10-venv imagemagick      && rm -rf /var/lib/apt/lists/*      && /usr/bin/python3.10 -m venv /opt/transcription      && /opt/transcription/bin/python -m pip install --no-cache-dir          numpy==1.26.4 scipy==1.13.1 Pillow==10.4.0          opencv-python-headless==4.10.0.84 scikit-image==0.24.0

COPY assets/input/ /home/user/input/
COPY check_environment.py /opt/transcription/check_environment.py
RUN mkdir -p /home/user/output      && chown -R user:user /home/user/output      && chmod -R a+rX /home/user/input      && /opt/transcription/bin/python /opt/transcription/check_environment.py      && python3 -c 'import sys; assert sys.version_info >= (3, 12)'

WORKDIR /home/user
