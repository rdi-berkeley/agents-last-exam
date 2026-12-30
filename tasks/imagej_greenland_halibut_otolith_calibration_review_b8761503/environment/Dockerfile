FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jdk unzip      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 matplotlib==3.10.3      && python3 -c 'import sys, PIL, numpy, scipy, matplotlib; assert sys.version_info >= (3, 12)'
COPY assets/inputs /home/user/otolith_inputs
COPY imagej /usr/local/bin/imagej
RUN chmod 0755 /usr/local/bin/imagej      && chmod -R a+rX /home/user/otolith_inputs      && install -d -o user -g user /home/user/output      && java -version
