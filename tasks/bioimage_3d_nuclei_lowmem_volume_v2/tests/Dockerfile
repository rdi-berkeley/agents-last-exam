FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
RUN python3 -m pip install --no-cache-dir      numpy==2.0.2 scipy==1.15.3 scikit-image==0.25.2 zarr==3.3.0      tifffile==2025.5.10 imagecodecs==2025.3.30
