FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends mysql-server mysql-client graphviz python3-tk xterm xfonts-base fonts-dejavu-core scrot ffmpeg && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir PyMySQL==1.1.2 cryptography==46.0.3 lxml==6.0.2 Pillow==12.0.0 sqlparse==0.5.3
COPY assets/input /home/user/input
COPY curate_inputs.py /opt/edu/curate_inputs.py
COPY modeltool.py /opt/edu/modeltool.py
COPY mysql_service.py /opt/edu/mysql_service.py
COPY ["assets/platform_contract.md", "/home/user/input/platform_contract.md"]
RUN python3 /opt/edu/curate_inputs.py /home/user/input && mkdir -p /home/user/output /home/user/work && chown -R user:user /home/user/work /home/user/output && chmod -R a+rX /home/user/input /opt/edu
