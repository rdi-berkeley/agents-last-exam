FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
COPY ["assets/requirements.lock", "/opt/ctmc-build/requirements.lock"]
COPY ["setup_env.sh", "/opt/ctmc-build/setup_env.sh"]
COPY ["assets/ENVIRONMENT.md", "/opt/ctmc-build/ENVIRONMENT.md"]
RUN mkdir -p /home/user/ctmc /home/user/output      && PYTHON=python3 bash /opt/ctmc-build/setup_env.sh /home/user/ctmc      && cp /opt/ctmc-build/requirements.lock /home/user/ctmc/requirements.lock      && rm -rf /opt/ctmc-build
COPY assets/inputs/ /home/user/ctmc/
COPY smoke.py /home/user/ctmc/smoke.py
RUN chown -R user:user /home/user/ctmc /home/user/output      && bash -c 'source /home/user/ctmc/env.sh; OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python /home/user/ctmc/smoke.py'
