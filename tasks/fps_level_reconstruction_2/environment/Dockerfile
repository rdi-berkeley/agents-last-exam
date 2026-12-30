FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
COPY install.sh /opt/install-fps-tools.sh
RUN bash /opt/install-fps-tools.sh && rm /opt/install-fps-tools.sh
COPY assets/input/ /home/user/input/
RUN chown -R root:root /home/user/input      && find /home/user/input -type d -exec chmod 755 {} +      && find /home/user/input -type f -exec chmod 644 {} +      && install -d -o user -g user /home/user/output
ENV OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4
