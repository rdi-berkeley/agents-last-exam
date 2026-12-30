FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends      build-essential autoconf automake libtool bison flex libreadline-dev      curl ca-certificates python3-pip      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.11.4 volare==0.20.6      && /usr/bin/python3.10 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.11.4

ARG NGSPICE_VER=47
RUN curl --retry 3 -fsSL -o /usr/src/ng.tgz https://sourceforge.net/projects/ngspice/files/ng-spice-rework/${NGSPICE_VER}/ngspice-${NGSPICE_VER}.tar.gz/download      && cd /usr/src && tar xzf ng.tgz && rm ng.tgz      && cd ngspice-${NGSPICE_VER} && mkdir rel && cd rel      && ../configure --prefix=/usr/local --with-readline=yes --enable-openmp --disable-debug --without-x      && make -j4 && make install      && cd / && rm -rf /usr/src/ngspice-${NGSPICE_VER}

ARG OPEN_PDKS=0fe599b2afb6708d281543108caf8310912f54af
ENV PDK_ROOT=/opt/pdk
ENV SKY130A=/opt/pdk/sky130A
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
RUN /opt/python/bin/volare enable --pdk sky130 --pdk-root ${PDK_ROOT} -l sky130_fd_pr ${OPEN_PDKS}      && rm -rf ${PDK_ROOT}/sky130B ${PDK_ROOT}/volare/sky130/versions/*/sky130B      && test -f ${SKY130A}/libs.tech/ngspice/sky130.lib.spice

COPY ["assets/vga/interface.md", "/opt/ale/vga/interface.md"]
COPY vga/tools/check_netlist.py vga/tools/tbgen.py vga/tools/measure.py vga/tools/.spiceinit /opt/ale/vga/tools/
RUN chmod 755 /opt/ale      && chmod -R a+rX /opt/ale/vga      && cp /opt/ale/vga/tools/.spiceinit /root/.spiceinit      && cp /opt/ale/vga/tools/.spiceinit /home/user/.spiceinit      && chown user:user /home/user/.spiceinit      && install -d -o user -g user /output /home/user/work      && python3 -c 'import sys; assert sys.version_info >= (3, 12)'      && ngspice --version
WORKDIR /home/user/work
