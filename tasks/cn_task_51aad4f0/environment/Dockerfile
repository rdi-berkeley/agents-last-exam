FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
COPY --from=ghcr.io/astral-sh/uv:0.8.22 /uv /usr/local/bin/uv
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends fonts-noto-cjk poppler-utils && rm -rf /var/lib/apt/lists/*
RUN UV_PYTHON_INSTALL_DIR=/opt/python uv python install 3.12.11
RUN ln -sf /opt/python/cpython-3.12.11-linux-x86_64-gnu/bin/python3.12 /usr/local/bin/python3 && ln -sf /usr/local/bin/python3 /usr/local/bin/python
RUN uv pip install --system --break-system-packages --python /usr/local/bin/python3 ezdxf==1.4.2 matplotlib==3.9.4 PyMuPDF==1.25.5 pillow==11.2.1 numpy==2.2.6
ENV MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
COPY assets/source.dxf /home/user/input/给水管道穿越高速施工图.dxf
RUN mkdir -p /home/user/output && chown -R user:user /home/user/input /home/user/output && fc-cache -f
