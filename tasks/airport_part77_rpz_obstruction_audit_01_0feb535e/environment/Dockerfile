FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
COPY install.sh /opt/airport-install.sh
RUN bash /opt/airport-install.sh && rm /opt/airport-install.sh
COPY assets/input/ /home/user/input/
RUN chown -R root:root /home/user/input && chmod 555 /home/user/input      && chmod 444 /home/user/input/*      && install -d -o user -g user /home/user/output
