FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

ADD assets/public.tar.gz /home/user/earthquake/
RUN python3 -c 'import sys; assert sys.version_info[:2] == (3, 12)'      && python3 -m pip install --no-cache-dir -r /home/user/earthquake/input/runtime/requirements.txt
COPY python.sh /home/user/earthquake/software/python.sh
COPY numerics.sh /home/user/earthquake/software/numerics.sh
COPY numerics.sh /etc/profile.d/earthquake-numerics.sh
RUN chmod -R a+rX /home/user/earthquake/input /home/user/earthquake/software      && chmod 755 /home/user/earthquake/software/python.sh      && chown -R root:root /home/user/earthquake/input /home/user/earthquake/software      && install -d -m 755 -o user -g user /home/user/earthquake/output
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 NUMBA_NUM_THREADS=1
WORKDIR /home/user/earthquake
