FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.11.4
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
COPY ["assets/input/TASK.md", "/home/user/input/TASK.md"]
COPY ["assets/input/calculus.md", "/home/user/input/calculus.md"]
COPY ["input/check.py", "/home/user/input/check.py"]
COPY ["assets/input/scenarios.json", "/home/user/input/scenarios.json"]
RUN chown -R root:root /home/user/input && chmod 0755 /home/user/input      && chmod 0444 /home/user/input/*      && install -d -o user -g user -m 0755 /home/user/output
WORKDIR /home/user
