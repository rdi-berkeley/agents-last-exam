FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jdk      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3      shapely==2.1.1 opencv-python-headless==4.11.0.86 onnxruntime==1.23.2      roifile==2025.5.10
COPY assets/case /case
COPY probability.py /case/tools/probability.py
COPY ["assets/TOOLS.md", "/case/TOOLS.md"]
COPY imagej /usr/local/bin/imagej
COPY smoke.py /opt/case-smoke.py
RUN chmod 755 /usr/local/bin/imagej      && mkdir -p /home/user/output      && chown user:user /home/user/output      && chmod -R a+rX /case      && python3 /opt/case-smoke.py      && java -version
