FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      libglu1-mesa libgl1 libopengl0 libxt6 libnss3 libxkbcommon-x11-0      libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0      libxcb-xinerama0 libxcb-xinput0 libxcb-cursor0 libpulse-mainloop-glib0      libasound2 libfreetype6 libpcre2-16-0 fontconfig xvfb xauth      && rm -rf /var/lib/apt/lists/*
COPY assets/Slicer-5.12.4-linux-amd64.tar.gz /opt/slicer.tar.gz
RUN echo 'ac76c5061a8fff20d4e59732855f74360930fd4891450085bcbc6a8eb1a1f4ade9a1ca4fc633142661b714dbe8c4604306079f9546e52053faa5e6f99410cf76  /opt/slicer.tar.gz' | sha512sum -c -      && mkdir -p /opt/slicer      && tar -xzf /opt/slicer.tar.gz --strip-components=1 -C /opt/slicer      && rm /opt/slicer.tar.gz      && ln -s /opt/slicer/Slicer /usr/local/bin/Slicer
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 nibabel==5.3.2
COPY assets/workspace/ /home/user/workspace/
RUN mkdir -p /home/user/workspace/work /home/user/workspace/output      && chown -R user:user /home/user/workspace
ENV QT_X11_NO_MITSHM=1
