FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest AS builder

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      build-essential autoconf automake libtool bison flex libreadline-dev      && rm -rf /var/lib/apt/lists/*
COPY assets/ngspice_42+ds.orig.tar.gz /opt/build/ngspice.tar.gz
RUN echo 'cae144ba1d28a56a867e09b9d7665fdf71182e568300e379803786fb0c3165b7  /opt/build/ngspice.tar.gz' | sha256sum -c -      && mkdir /opt/build/source      && tar -xzf /opt/build/ngspice.tar.gz -C /opt/build/source --strip-components=1      && cd /opt/build/source      && ./autogen.sh      && ./configure --prefix=/opt/ngspice --with-x=no --with-readline=yes --enable-xspice --enable-cider --disable-debug      && make -j4      && make install

FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends libreadline8      && rm -rf /var/lib/apt/lists/*
COPY --from=builder /opt/ngspice /opt/ngspice
RUN ln -s /opt/ngspice/bin/ngspice /usr/local/bin/ngspice      && python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.13.1      && python3 -c 'import sys, numpy, scipy; assert sys.version_info[:2] == (3, 12)'      && ngspice --version | grep 'ngspice-42'
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
COPY assets/input /home/user/input
RUN chown -R root:root /home/user/input      && chmod -R a-w /home/user/input      && install -d -o user -g user /home/user/output
WORKDIR /home/user
