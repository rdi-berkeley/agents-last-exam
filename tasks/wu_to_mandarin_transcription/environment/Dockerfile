FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.0

COPY assets/public/input/ /home/user/input/
COPY assets/public/software/ /home/user/software/
COPY smoke.py /opt/wu/smoke.py

RUN chmod +x /home/user/software/setup_env.sh      && /home/user/software/setup_env.sh      && mkdir -p /home/user/output /home/user/work      && chown -R root:root /home/user/input      && find /home/user/input -type d -exec chmod 0555 {} +      && find /home/user/input -type f -exec chmod 0444 {} +      && chown -R user:user /home/user/software /home/user/output /home/user/work

ENV OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 MKL_NUM_THREADS=4 NUMBA_NUM_THREADS=4

RUN su user -s /bin/bash -c '/home/user/software/venv/bin/python /opt/wu/smoke.py'
