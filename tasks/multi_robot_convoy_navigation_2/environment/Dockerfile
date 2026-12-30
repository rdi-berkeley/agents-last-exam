FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends        ca-certificates curl gnupg build-essential cmake pkg-config        python3.10 python3-numpy python3-yaml python3-pil python3-setuptools      && rm -rf /var/lib/apt/lists/*
COPY install-ros.sh /opt/fleet/install-ros.sh
COPY assets/ros-snapshot.asc /opt/fleet/ros-snapshot.asc
RUN bash /opt/fleet/install-ros.sh
RUN mkdir -p /opt/fleet/bin && ln -s /usr/bin/python3.10 /opt/fleet/bin/python3
COPY env.sh /opt/fleet/env.sh
RUN bash -c 'source /opt/fleet/env.sh && python3 -c "import numpy, yaml, PIL, rclpy, tf2_ros; from nav_msgs.msg import Odometry"'      && /opt/python/bin/python3 -c 'import sys; assert sys.version_info >= (3,12)'
COPY assets/input /home/user/input
COPY assets/software /home/user/software
RUN chmod -R a+rX /home/user/input /home/user/software      && chmod -R a-w /home/user/input /home/user/software      && mkdir -p /home/user/output && chown user:user /home/user/output
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
