FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

ENV DEBIAN_FRONTEND=noninteractive ALE_BIM_JOBS=4
COPY assets/stack /opt/bimanual-install
RUN bash /opt/bimanual-install/install.sh && rm -rf /opt/bimanual-install
COPY assets/input /home/user/bimanual/input
COPY assets/software /home/user/bimanual/software
RUN chmod -R a+rX,go-w /home/user/bimanual/input /home/user/bimanual/software      && chmod 755 /home/user/bimanual/software/python      && install -d -o user -g user /home/user/bimanual/output /home/user/bimanual/output/submission /home/user/bimanual/work      && python3 -c 'import sys; assert sys.version_info >= (3, 12)'      && /home/user/bimanual/software/python -c 'import mujoco, numpy, scipy, yaml; assert (mujoco.__version__, numpy.__version__, scipy.__version__, yaml.__version__) == ("3.15.0", "2.2.6", "1.15.3", "6.0.3")'
