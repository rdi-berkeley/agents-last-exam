FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
COPY ["requirements.txt", "/tmp/requirements.txt"]
COPY ["assets/highs-requirements.txt", "/tmp/highs-requirements.txt"]
RUN python3 -m pip install --no-cache-dir -r /tmp/requirements.txt      && python3 -m venv /opt/highs      && /opt/highs/bin/python -m pip install --no-cache-dir -r /tmp/highs-requirements.txt      && rm /tmp/requirements.txt /tmp/highs-requirements.txt
COPY smoke.py /tmp/smoke.py
RUN python3 /tmp/smoke.py && rm /tmp/smoke.py

COPY assets/input/ /home/user/input/
COPY ["assets/RULES.md", "/home/user/input/RULES.md"]
COPY ["assets/NOTICE.md", "/home/user/input/NOTICE.md"]
COPY ["evaluate.py", "/home/user/input/evaluate.py"]
COPY ["rules.py", "/home/user/input/rules.py"]
RUN mkdir -p /home/user/output      && chown -R user:user /home/user/input /home/user/output
