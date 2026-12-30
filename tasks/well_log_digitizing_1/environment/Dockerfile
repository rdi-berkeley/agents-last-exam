FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update      && apt-get install -y --no-install-recommends software-properties-common gnupg      && add-apt-repository -y ppa:deadsnakes/ppa      && apt-get update      && apt-get install -y --no-install-recommends python3.11 python3.11-venv      && python3.11 -m venv /opt/welllog      && /opt/welllog/bin/pip install --no-cache-dir         numpy==1.26.4 scipy==1.13.1 scikit-image==0.24.0 pillow==11.1.0 lasio==0.31      && rm -rf /var/lib/apt/lists/*
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MPLBACKEND=Agg
COPY assets/input/ /home/user/input/
RUN install -d -o user -g user /home/user/output      && chmod -R a+rX /home/user/input
WORKDIR /home/user
