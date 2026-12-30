FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN python3 -c 'import sys; assert sys.version_info[:2] == (3, 12)'      && python3 -m pip install --no-cache-dir uv==0.12.17      && ln -sf /opt/python/bin/uv /usr/local/bin/uv

COPY assets/input/ /home/user/input/
COPY assets/NOTICE.md /home/user/NOTICE.md
COPY python.sh /home/user/software/python.sh
RUN chmod -R a-w /home/user/input      && chmod 755 /home/user/software/python.sh      && install -d -o user -g user /home/user/output /home/user/.local/share

USER user
RUN UV_PROJECT_ENVIRONMENT=/home/user/.local/share/he-nucleus-runtime      uv sync --frozen --python /opt/python/bin/python3 --project /home/user/input/runtime_env      && UV_PROJECT_ENVIRONMENT=/home/user/.cache/he-nucleus-offline-probe      /home/user/software/python.sh -c 'import sys, numpy, scipy, skimage, PIL; assert sys.version_info[:2] == (3, 12); assert (numpy.__version__, scipy.__version__, skimage.__version__, PIL.__version__) == ("2.2.6", "1.15.3", "0.25.2", "11.3.0")'      && rm -rf /home/user/.cache/he-nucleus-offline-probe
WORKDIR /home/user
USER root
