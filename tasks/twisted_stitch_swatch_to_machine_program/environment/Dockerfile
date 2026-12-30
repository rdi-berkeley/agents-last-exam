FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
COPY assets/input/runtime_env /home/user/input/runtime_env
RUN python3 -m pip install --no-cache-dir uv==0.12.17      && UV_PROJECT_ENVIRONMENT=/opt/knit-env python3 -m uv sync --frozen --no-cache         --python /usr/local/bin/python3 --project /home/user/input/runtime_env      && /opt/knit-env/bin/python -c "import numpy, scipy, cv2; assert (numpy.__version__, scipy.__version__, cv2.__version__) == ('2.5.4', '1.18.1', '5.0.0')"
COPY assets/input/photos /home/user/input/photos
COPY software /home/user/software
RUN chmod -R a-w /home/user/input /home/user/software /opt/knit-env      && install -d -m 0755 -o user -g user /home/user/output
WORKDIR /home/user
