FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

ENV OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=4 NUMBA_NUM_THREADS=4
RUN ln -sf /opt/python/bin/python3 /usr/local/bin/python
RUN python3 -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.14.0
RUN python3 -m pip install --no-cache-dir      numpy==2.0.2 scipy==1.15.3 scikit-image==0.25.2 zarr==3.3.0      tifffile==2025.5.10 imagecodecs==2025.3.30 pandas==2.2.3 dask==2025.5.1      numba==0.61.2 opencv-python-headless==4.11.0.86 cellpose==3.1.1.3
COPY assets/input/ /home/user/
RUN cd /home/user/models && sha256sum -c SHA256SUMS      && mkdir -p /home/user/results      && chown -R user:user /home/user
RUN python3 -c "import sys, torch, numpy, scipy, skimage, zarr, tifffile, pandas, dask; from cellpose import models; assert sys.version_info[:2] == (3, 12); assert torch.version.cuda is None"
WORKDIR /home/user
