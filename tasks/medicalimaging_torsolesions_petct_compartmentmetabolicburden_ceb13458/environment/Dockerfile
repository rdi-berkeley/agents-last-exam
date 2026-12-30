FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      libglu1-mesa libxkbcommon-x11-0 libxcb-xinerama0 libxcb-cursor0 libopengl0      libqt5widgets5 libqt5svg5 xvfb xauth xdotool      && rm -rf /var/lib/apt/lists/*
COPY assets/itksnap-linux.tar.gz /opt/itksnap-linux.tar.gz
RUN mkdir -p /opt/itksnap && tar -xzf /opt/itksnap-linux.tar.gz -C /opt/itksnap --strip-components=1      && rm /opt/itksnap-linux.tar.gz      && ln -s /opt/itksnap/bin/itksnap-wt /usr/local/bin/itksnap-wt      && ln -s /opt/itksnap/bin/c3d /usr/local/bin/c3d
COPY itksnap /usr/local/bin/itksnap
RUN chmod 755 /usr/local/bin/itksnap
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.14.1 nibabel==5.3.2 pynrrd==1.1.3      && python3 -c 'import sys; assert sys.version_info >= (3,12)'
COPY assets/input/ /home/user/input/
RUN mkdir -p /home/user/output /home/user/work      && chown -R user:user /home/user/input /home/user/output /home/user/work
ENV OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=4
