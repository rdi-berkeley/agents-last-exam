FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends mpich libmpich-dev libgomp1 && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 lammps==2024.8.29.0.0 && python3 -c 'import sys; assert sys.version_info >= (3,12)'
RUN ln -s /opt/python/bin/lmp /usr/local/bin/lmp
ENV PATH="/opt/python/bin:${PATH}"
ENV UCX_TLS=sm,self UCX_NET_DEVICES=lo HYDRA_IFACE=lo
ENV FI_PROVIDER=tcp FI_TCP_IFACE=lo
RUN ln -s /usr/lib/x86_64-linux-gnu/libmpich.so.12 /usr/local/lib/libmpi.so.12 && ldconfig && lmp -help
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
RUN install -d -o user -g user /home/user/input /home/user/output /home/user/work
COPY assets/melt.data /home/user/input/melt.data
RUN chmod 444 /home/user/input/melt.data
WORKDIR /home/user
