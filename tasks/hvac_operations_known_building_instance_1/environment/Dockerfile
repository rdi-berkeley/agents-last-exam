FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN python3 -m pip install --no-cache-dir uv==0.8.22 &&      /opt/python/bin/uv python install --install-dir /opt/hvac-python 3.11.11 &&      /opt/python/bin/uv venv --seed --python /opt/hvac-python/cpython-3.11.11-linux-x86_64-gnu/bin/python3.11 /opt/hvac-venv &&      /opt/hvac-venv/bin/pip install --no-cache-dir poetry==2.1.2
COPY assets/materials.zip /opt/hvac-materials.zip
RUN mkdir -p /opt/hvac-engine &&      python3 -m zipfile -e /opt/hvac-materials.zip /opt/hvac-engine &&      rm /opt/hvac-materials.zip
WORKDIR /opt/hvac-engine
RUN VIRTUAL_ENV=/opt/hvac-venv PATH="/opt/hvac-venv/bin:$PATH"      POETRY_VIRTUALENVS_CREATE=false /opt/hvac-venv/bin/poetry install --only main --no-root --no-interaction &&      /opt/hvac-venv/bin/python -c "import sys; sys.path.insert(0, 'ale_benchmark'); import harness, run_evaluation; import tensorflow, tf_agents; assert sys.version_info[:2] == (3, 11)"
RUN useradd --create-home --shell /usr/sbin/nologin hvac &&      chmod 755 /home/hvac &&      mkdir -p /home/user/hvac/ale_benchmark/task1/incumbent        /home/user/hvac/smart_control/configs/resources/sb1/weather_data /opt/hvac-service &&      cp ale_benchmark/task1/BUILDING.md /home/user/hvac/ale_benchmark/task1/ &&      cp ale_benchmark/task1/incumbent/results.json /home/user/hvac/ale_benchmark/task1/incumbent/ &&      cp smart_control/configs/resources/sb1/weather_data/2023.csv /home/user/hvac/smart_control/configs/resources/sb1/weather_data/ &&      chown -R root:hvac /opt/hvac-engine &&      chmod -R o-rwx /opt/hvac-engine &&      chmod -R g+rX /opt/hvac-engine
COPY client.py /home/user/hvac/ale_benchmark/run_evaluation.py
COPY ["assets/OPERATING.md", "/home/user/hvac/OPERATING.md"]
COPY broker.py /opt/hvac-service/broker.py
RUN chown -R root:root /home/user/hvac /opt/hvac-service &&      chmod -R a+rX /home/user/hvac /opt/hvac-service &&      chown user:user /home/user/hvac
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 TF_NUM_INTRAOP_THREADS=1 TF_NUM_INTEROP_THREADS=1 TF_CPP_MIN_LOG_LEVEL=3
WORKDIR /home/user
