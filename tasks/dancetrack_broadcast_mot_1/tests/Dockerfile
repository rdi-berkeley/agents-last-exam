FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.14.1      && python3 -c 'import sys, numpy, scipy; assert sys.version_info >= (3, 12)'
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
