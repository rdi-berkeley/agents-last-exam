FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libpcre2-16-0 libglu1-mesa libnss3 libxcomposite1 libxcursor1 libxi6 libxtst6 libxrandr2 libasound2 libpulse-mainloop-glib0 libxkbcommon-x11-0 libxcb-xinerama0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libopengl0 xvfb && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer.tar.gz /opt/Slicer.tar.gz
RUN mkdir -p /opt/slicer && tar -xzf /opt/Slicer.tar.gz -C /opt/slicer --strip-components=1 && rm /opt/Slicer.tar.gz && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
RUN /opt/slicer/bin/PythonSlicer -m pip install --no-cache-dir numpy==2.4.6 scipy==1.17.1 scikit-image==0.25.2
COPY assets/workspace /home/user/workspace
COPY helper /home/user/workspace/helper
COPY ["assets/OUTPUT_CONTRACT.txt", "/home/user/workspace/OUTPUT_CONTRACT.txt"]
COPY ["assets/INPUT_SHA256.json", "/home/user/workspace/INPUT_SHA256.json"]
COPY environment.py /opt/vif-environment.py
COPY initialize.sh /opt/initialize-vif.sh
RUN bash /opt/initialize-vif.sh
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=4
WORKDIR /home/user/workspace
