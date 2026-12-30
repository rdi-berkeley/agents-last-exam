FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends openjdk-17-jdk      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 Pillow==11.2.1 tifffile==2025.5.10 scikit-image==0.25.2 roifile==2025.5.10
COPY assets/inputs/ /home/user/inputs/
COPY assets/tools/ /opt/grain-tools/
COPY ["assets/USAGE.md", "/opt/grain-tools/USAGE.md"]
COPY ["assets/NOTICE.md", "/opt/grain-tools/NOTICE.md"]
COPY assets/MLOgraphyPlusPlus-MIT.txt /opt/grain-tools/MLOgraphyPlusPlus-MIT.txt
COPY imagej /usr/local/bin/imagej
RUN javac -cp /opt/grain-tools/ij.jar /opt/grain-tools/ExportGrains.java      && chmod 755 /usr/local/bin/imagej      && mkdir -p /home/user/submission      && chown -R user:user /home/user/inputs /home/user/submission      && python3 -c 'import sys; assert sys.version_info >= (3,12)'
