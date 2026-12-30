FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 TF_NUM_INTRAOP_THREADS=1 TF_NUM_INTEROP_THREADS=1 TF_CPP_MIN_LOG_LEVEL=3 MPLBACKEND=Agg
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 ffmpeg protobuf-compiler      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir uv==0.8.22      && UV_PYTHON_INSTALL_DIR=/opt/hvac-python /opt/python/bin/uv python install 3.11.11      && UV_PYTHON_INSTALL_DIR=/opt/hvac-python /opt/python/bin/uv venv --python 3.11.11 --seed /opt/hvac-env      && /opt/hvac-env/bin/python -m pip install --no-cache-dir poetry==2.1.2
COPY assets/input/ /home/user/hvac/
WORKDIR /home/user/hvac
RUN VIRTUAL_ENV=/opt/hvac-env /opt/hvac-env/bin/poetry install --only main --no-root --no-interaction      && /opt/hvac-env/bin/python -c "import sys; sys.path.insert(0, 'ale_benchmark'); import harness, run_evaluation; import tensorflow, tf_agents; print(sys.version, tensorflow.__version__, tf_agents.__version__)"      && chown -R root:root /home/user/hvac /opt/hvac-env /opt/hvac-python      && chmod -R a+rX /home/user/hvac /opt/hvac-env /opt/hvac-python      && install -d -o user -g user /home/user/submission /home/user/controllers
WORKDIR /home/user
