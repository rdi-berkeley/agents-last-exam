FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

ENV UV_PYTHON_INSTALL_DIR=/opt/mof-python      UV_CACHE_DIR=/tmp/mof-uv-cache      OPENBLAS_NUM_THREADS=4      OMP_NUM_THREADS=4      MKL_NUM_THREADS=4

COPY requirements.txt /opt/mof-requirements.txt
RUN python3 -c 'import sys; assert sys.version_info >= (3, 12)'      && python3 -m pip install --no-cache-dir uv==0.8.15      && python3 -m uv python install 3.11.13      && python3 -m uv venv --python 3.11.13 /opt/mof-env      && python3 -m uv pip install --no-cache --python /opt/mof-env/bin/python -r /opt/mof-requirements.txt      && rm -rf /tmp/mof-uv-cache

COPY assets/cifs/ /home/user/cifs/
COPY assets/ATTRIBUTION.md /home/user/ATTRIBUTION.md
COPY assets/predictions_template.csv /home/user/output/predictions_template.csv
COPY smoke.py /opt/mof-smoke.py
RUN cp /home/user/output/predictions_template.csv /home/user/output/predictions.csv      && chown -R user:user /home/user/output      && /opt/mof-env/bin/python /opt/mof-smoke.py
