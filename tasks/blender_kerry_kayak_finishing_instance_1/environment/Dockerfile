FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
COPY assets/vosk-model-small-en-us-0.15.zip /tmp/kerry-vosk.zip
COPY install.sh /tmp/kerry-install.sh
RUN bash /tmp/kerry-install.sh && rm /tmp/kerry-install.sh
COPY assets/input/ /home/user/base/input/
RUN mkdir -p /home/user/base/output      && chown user:user /home/user/base/output      && chmod 755 /home/user/base /home/user/base/output      && chmod 555 /home/user/base/input      && chmod 444 /home/user/base/input/*
ENV OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
WORKDIR /home/user/base
