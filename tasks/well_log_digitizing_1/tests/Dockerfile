FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update      && apt-get install -y --no-install-recommends software-properties-common gnupg      && add-apt-repository -y ppa:deadsnakes/ppa      && apt-get update      && apt-get install -y --no-install-recommends python3.12 python3.12-venv      && python3.12 -m venv /opt/welllog-verify      && /opt/welllog-verify/bin/pip install --no-cache-dir numpy==1.26.4 lasio==0.31      && rm -rf /var/lib/apt/lists/*
ENV PATH="/opt/welllog-verify/bin:${PATH}"      OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
