FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3.10 python3.10-venv ffmpeg sox fluidsynth musescore-general-soundfont libsndfile1 && rm -rf /var/lib/apt/lists/*
RUN /usr/bin/python3.10 -m venv /opt/audio && /opt/audio/bin/pip install --no-cache-dir pip==24.3.1 setuptools==75.8.0 wheel==0.45.1 && /opt/audio/bin/pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.2.2+cpu torchaudio==2.2.2+cpu
COPY requirements.txt /opt/audio/requirements.txt
RUN /opt/audio/bin/pip install --no-cache-dir -r /opt/audio/requirements.txt && /opt/audio/bin/pip install --no-cache-dir --no-deps basic-pitch==0.4.0
ENV TORCH_HOME=/opt/torch
RUN /opt/audio/bin/python -c "from demucs.pretrained import get_model; get_model('htdemucs')" && chmod -R a+rX /opt/torch
ENV SOUNDFONT=/usr/share/sounds/sf3/MuseScore_General.sf3
RUN mkdir -p /opt/audio-tools/bin && ln -s /opt/audio/bin/python /opt/audio-tools/bin/audio-python && ln -s /opt/audio/bin/basic-pitch /opt/audio-tools/bin/basic-pitch && ln -s /opt/audio/bin/demucs /opt/audio-tools/bin/demucs
ENV PATH="/opt/audio-tools/bin:${PATH}"
ENV NUMBA_CACHE_DIR=/home/user/.cache/numba
ENV MPLCONFIGDIR=/home/user/.cache/matplotlib
ENV OMP_NUM_THREADS=8
ENV OPENBLAS_NUM_THREADS=8
COPY smoke.py /opt/audio/smoke.py
COPY assets/input /home/user/input
RUN install -d -o user -g user /home/user/output /home/user/.cache/numba /home/user/.cache/matplotlib && chown -R user:user /home/user/input && runuser -u user -- /opt/audio/bin/python /opt/audio/smoke.py
WORKDIR /home/user
