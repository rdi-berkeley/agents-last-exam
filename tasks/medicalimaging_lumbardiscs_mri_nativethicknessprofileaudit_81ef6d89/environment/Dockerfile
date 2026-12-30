FROM ghcr.io/astral-sh/uv:0.9.18 AS uv
FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libopengl0 libglu1-mesa libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-xinerama0 libxcb-randr0 libxcb-shape0 libxcb-sync1 libxcb-xfixes0 libxcb-xkb1 libnss3 libasound2 libfontconfig1 libdbus-1-3 xvfb xdotool && rm -rf /var/lib/apt/lists/*
ENV UV_PYTHON_INSTALL_DIR=/opt/python UV_NATIVE_TLS=true
COPY install-python.sh /opt/install-python.sh
RUN bash /opt/install-python.sh
COPY assets/itksnap.tar.gz /opt/itksnap.tar.gz
RUN mkdir /opt/itksnap && tar -xzf /opt/itksnap.tar.gz -C /opt/itksnap --strip-components=1 && rm /opt/itksnap.tar.gz
COPY install-launchers.sh /opt/install-launchers.sh
RUN bash /opt/install-launchers.sh
COPY assets/input/ /home/user/input/
COPY initialize.py /opt/task-initialize.py
RUN python3 /opt/task-initialize.py && mkdir -p /home/user/work /home/user/output && chown -R user:user /home/user/input /home/user/work /home/user/output && chmod -R a+rX /opt/python
ENV ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
RUN c3d /home/user/input/mri.nii.gz -info && itksnap-wt -i /home/user/input/start.itksnap -layers-list
COPY launcher-smoke.py /opt/launcher-smoke.py
RUN runuser -u user -- xvfb-run -a python3 /opt/launcher-smoke.py /home/user/work/itksnap-path-smoke.json && mv /home/user/work/itksnap-path-smoke.json /opt/itksnap-path-smoke.json
WORKDIR /home/user
