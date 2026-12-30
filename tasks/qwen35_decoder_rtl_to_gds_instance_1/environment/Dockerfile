FROM openroad/orfs@sha256:3ec2759c9be0fe43556ac2ce6894a7a7dfb44006c6211bbdc5beb3e0f09d494f AS eda
USER root
COPY assets/lock/ /opt/qwendec-toolchain/
RUN cd /opt/qwendec-toolchain && sha256sum -c SHA256SUMS      && DEBIAN_FRONTEND=noninteractive dpkg -i debs/*.deb      && dpkg-query -W -f='${binary:Package}\t${Version}\n' > /tmp/packages.tsv      && diff -u packages.tsv /tmp/packages.tsv      && rm -rf debs /tmp/packages.tsv
COPY overlay.py /opt/qwendec-overlay.py
RUN python3 /opt/qwendec-overlay.py inventory /opt/qwendec-overlay.json

FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
COPY --from=eda /opt/qwendec-overlay.py /opt/qwendec-overlay.py
COPY --from=eda /opt/qwendec-overlay.json /opt/qwendec-overlay.json
RUN python3 /opt/qwendec-overlay.py prepare /opt/qwendec-overlay.json
COPY --from=eda / /
ENV PATH="/opt/orfs-python/bin:/OpenROAD-flow-scripts/tools/install/OpenROAD/bin:/OpenROAD-flow-scripts/tools/install/yosys/bin:${PATH}"
ENV NUM_CORES=8 OMP_NUM_THREADS=8 OPENBLAS_NUM_THREADS=1
COPY assets/input/ /opt/qwendec-input/
COPY assets/env/ /opt/qwendec-environment/
RUN if ! id user >/dev/null 2>&1; then useradd --create-home --shell /bin/bash user; fi      && mkdir -p /home/user/qwendec /home/user/output      && cp -a /opt/qwendec-input/. /home/user/qwendec/      && cp -a /opt/qwendec-environment /home/user/qwendec/env      && chown -R user:user /home/user      && su user -c 'mkdir -p ~/.local/probe && rmdir ~/.local/probe && printf "ALE home-write check: ~/.local PASS\n"'      && su user -c 'mkdir -p ~/.cache/probe && rmdir ~/.cache/probe && printf "ALE home-write check: ~/.cache PASS\n"'      && python3 /opt/qwendec-overlay.py profiles /      && verilator --version && yosys -V && openroad -version      && cd /opt/qwendec-input/wm && sha256sum -c wm.sha256
USER user
RUN python3 -c 'import sys,numpy,yaml; assert sys.executable.startswith("/opt/orfs-python/bin/"); assert sys.version_info >= (3,12); assert numpy.__version__ == "2.2.6"'      && bash -lc 'python3 -c '\''import sys,numpy,yaml; assert sys.executable.startswith("/opt/orfs-python/bin/"); assert sys.version_info >= (3,12); assert numpy.__version__ == "2.2.6"'\'''
USER root
# Headless image: the base sets DISPLAY=:1, and Orbit waits for a desktop whenever DISPLAY is set.
# This image never starts one (CMD below), so clear it; ale.gui="false" alone is not read by Orbit.
ENV DISPLAY=
LABEL ale.user="user" ale.home="/home/user" ale.gui="false"
WORKDIR /home/user/qwendec
ENTRYPOINT []
CMD ["sleep", "infinity"]
