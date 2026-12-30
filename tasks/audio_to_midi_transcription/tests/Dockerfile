FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.13.1 mido==1.3.3 mir_eval==0.8.2
ENV OPENBLAS_NUM_THREADS=1
ENV OMP_NUM_THREADS=1
