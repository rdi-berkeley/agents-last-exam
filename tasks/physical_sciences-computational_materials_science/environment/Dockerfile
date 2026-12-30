FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ---- common tools: identical in every v1.1 Linux Task, so Docker builds them once ----
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        file unzip zip p7zip-full xz-utils bzip2 jq bc ripgrep tree sqlite3 poppler-utils \
        xdotool wmctrl xxd time \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /opt/python/bin/python3 /usr/local/bin/python \
    && ln -s /opt/python/bin/pip3 /usr/local/bin/pip \
    && chown -R root:root /usr/local
# ---- end of the common tools ----

# ---- standard Python packages: identical wherever a Task brings no runtime of its own ----
RUN python -m pip install --no-cache-dir \
        numpy==2.5.4 scipy==1.18.1 pandas==3.1.1 matplotlib==3.11.2 openpyxl==3.1.5 pyyaml==6.0.3
# ---- end of the standard Python packages ----

# Pillow 11.3.0, six 1.17.0 and python-xlib 0.33 came with the base image's /opt/python up to
# 0.1.1, where the accepted runs had them; 0.1.3 no longer ships them, so they are pinned here.
RUN python -m pip install --no-cache-dir pillow==11.3.0 six==1.17.0 python-xlib==0.33 \
    && python -m pip check

# ---- Quantum ESPRESSO + BerkeleyGW runtime: identical in the silicon Tasks, so Docker builds it once ----
# v1.1's release archive, unchanged (assets/runtime, sha256 checked): Quantum ESPRESSO 6.7MaX
# (conda-forge qe 6.7.0: pw.x, pw2bgw.x, bands.x, pp.x, projwfc.x), Open MPI 4.1.6, OpenBLAS
# 0.3.32, ScaLAPACK 2.2.0, FFTW 3.3.10, GCC/gfortran 14.3 and the BerkeleyGW 4.0 complex build
# (no HDF5) with its source tree and documentation, in /opt/qe-bgw-6.7.0-4.0, plus kgrid.x
# built from that tree. BerkeleyGW's examples are not in the tree (examples/ holds only their
# download script). make builds BerkeleyGW utilities from the tree.
COPY install_qe_bgw_runtime.sh /tmp/install_qe_bgw_runtime.sh
RUN --mount=type=bind,source=assets/runtime/qe-bgw-6.7.0-4.0-linux-x86_64.tar.zst,target=/tmp/qe-bgw.tar.zst \
    apt-get update \
    && apt-get install -y --no-install-recommends zstd make \
    && rm -rf /var/lib/apt/lists/* \
    && bash /tmp/install_qe_bgw_runtime.sh /tmp/qe-bgw.tar.zst \
    && rm /tmp/install_qe_bgw_runtime.sh
# ---- end of the Quantum ESPRESSO + BerkeleyGW runtime ----

# mpirun on PATH outside the Task's own wrappers too: the runtime's, with its prefix and libraries.
RUN printf '%s\n' '#!/usr/bin/env bash' 'export OMPI_MCA_btl="^openib"' \
        'export OPAL_PREFIX=/opt/qe-bgw-6.7.0-4.0/envs/qe-bgw' \
        'export LD_LIBRARY_PATH="$OPAL_PREFIX/lib:${LD_LIBRARY_PATH:-}"' \
        'exec "$OPAL_PREFIX/bin/mpirun" "$@"' > /usr/local/bin/mpirun \
    && chmod 0755 /usr/local/bin/mpirun

# The machine has 8 CPUs: mpirun without -np starts 8 ranks, not one per host core.
RUN echo 'orte_set_default_slots = 8' >> /opt/qe-bgw-6.7.0-4.0/envs/qe-bgw/etc/openmpi-mca-params.conf

# v1.1's input files and its launcher (unchanged: it names /opt/qe-bgw-6.7.0-4.0 and puts the
# runtime's bin directories first on PATH, which no longer hold a Python of their own).
ARG BASE=/media/user/data/agenthle/physical_sciences/computational_materials_science/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
# COPY --chmod would create the missing parent without the x bit on newer BuildKit.
RUN install -d -m 0755 -o user -g user ${BASE}/software
COPY --chown=user:user --chmod=0755 assets/base/software/launch_qe_bgw.sh ${BASE}/software/launch_qe_bgw.sh
RUN chmod -R u=rwX,go=rX ${BASE}/input ${BASE}/software \
    && install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/physical_sciences \
        /media/user/data/agenthle/physical_sciences/computational_materials_science ${BASE}

# Smoke test as the agent user with a scratch HOME: versions, kgrid.x, Python, and a four-rank
# pw.x SCF on the staged structure and pseudopotential followed by pw2bgw.x, all through the
# launcher.
COPY smoke_test.sh /tmp/smoke_test.sh
RUN su user -s /bin/bash -c "HOME=/tmp/smoke-home OMP_NUM_THREADS=1 bash /tmp/smoke_test.sh ${BASE}" \
    && rm -rf /tmp/smoke_test.sh /tmp/smoke-home
