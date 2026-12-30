FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jdk      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 pillow==11.3.0      tifffile==2025.5.10 opencv-python-headless==4.11.0.86 shapely==2.1.1 imagecodecs==2025.3.30
COPY assets/public/ /home/user/case/
COPY imagej /usr/local/bin/imagej
RUN chmod 755 /usr/local/bin/imagej      && mkdir -p /home/user/output      && chown -R user:user /home/user/output      && chmod -R a+rX /home/user/case      && python3 -c 'import sys, numpy, PIL, tifffile, cv2, shapely, imagecodecs; assert sys.version_info >= (3,12)'      && java -version
