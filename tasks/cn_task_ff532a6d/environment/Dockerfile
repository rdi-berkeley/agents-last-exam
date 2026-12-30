FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

RUN python3 -m pip install --no-cache-dir mujoco==3.16.0 numpy==1.26.4 scipy==1.14.1      && python3 -c "import sys,mujoco,numpy; assert sys.version_info >= (3,12); assert mujoco.__version__ == '3.16.0'; assert numpy.__version__ == '1.26.4'"
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
COPY assets/case /home/user/case
RUN chmod -R a+rX /home/user/case      && chown -R user:user /home/user/case      && install -d -o user -g user /home/user/output /home/user/submission
