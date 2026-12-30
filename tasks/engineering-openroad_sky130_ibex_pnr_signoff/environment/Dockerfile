FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ---- common tools: identical in every v1.1 Linux Task, so Docker builds them once ----
# One Python for the agent: python, python3 and pip are the base's /opt/python 3.12.
# /usr/local goes back to root: the base leaves it to the agent account, and root's PATH
# finds python3 there (AgentsLastExam/ale#135).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        file unzip zip p7zip-full xz-utils bzip2 jq bc ripgrep tree sqlite3 poppler-utils \
        xdotool wmctrl xxd time \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /opt/python/bin/python3 /usr/local/bin/python \
    && ln -s /opt/python/bin/pip3 /usr/local/bin/pip \
    && chown -R root:root /usr/local
# ---- end of the common tools ----

RUN python -m pip install --no-cache-dir \
        numpy==2.5.4 scipy==1.18.1 pandas==3.1.1 matplotlib==3.11.2 openpyxl==3.1.5 pyyaml==6.0.3

# OpenROAD-flow-scripts runs natively here, as it does inside the pinned ORFS image
# openroad/orfs@sha256:fd7751659f97... (ORFS source 3adda8b9, Ubuntu 22.04.5 like this base),
# which v1.1 ran through Docker. This layer and the next are the same in tests/Dockerfile.
# The runtime libraries its OpenROAD, Yosys and kepler-formal link against (ldd in that image),
# Tcl 8.6, and KLayout 0.30.7 from the same Debian package that image installed (GNU time
# comes with the common tools).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl ca-certificates tcl8.6 tcl-tclreadline \
        libbrotli1 libbsd0 libbz2-1.0 libcapnp-0.8.0 libdouble-conversion3 libexpat1 libffi8 \
        libfreetype6 libgl1 libglib2.0-0 libglvnd0 libglx0 libgomp1 libgraphite2-3 libharfbuzz0b \
        libicu70 libmd0 libmd4c0 libpcre2-16-0 libpcre3 libpng16-16 libpython3.10 libqt5charts5 \
        libqt5core5a libqt5gui5 libqt5widgets5 libreadline8 libtbb12 libtbbmalloc2 libtcl8.6 \
        libtinfo6 libx11-6 libxau6 libxcb1 libxdmcp6 libyaml-cpp0.7 libzstd1 zlib1g \
    && curl -fsSL -o /tmp/klayout.deb https://www.klayout.org/downloads/Ubuntu-22/klayout_0.30.7-1_amd64.deb \
    && echo "98ebbf50dd9ddb7c871647bdcc2fe8da365af9a5077a207b9005b2e8ba023f25  /tmp/klayout.deb" | sha256sum -c - \
    && apt-get install -y --no-install-recommends /tmp/klayout.deb \
    && rm -rf /tmp/klayout.deb /var/lib/apt/lists/*

# The ORFS tree (flow, docs, tools/install: OpenROAD 26Q2-209-g0d9d73ffba with OpenSTA, Yosys
# 0.64+post with the slang plugin, kepler-formal) and the OR-Tools libraries OpenROAD's RUNPATH
# names. Every platform's ibex example (flow/designs/*/ibex: the upstream tuning of this very
# design, which all 8 of v1.1's full scores copied) is removed, keeping each platform
# directory's mtime; the other designs, the docs and variables.yaml stay. The tools go on PATH.
COPY --from=openroad/orfs@sha256:fd7751659f976aec05129d3272186aa9112ba1a790a7f184449910af4ec4c475 /opt/or-tools /opt/or-tools
COPY --from=openroad/orfs@sha256:fd7751659f976aec05129d3272186aa9112ba1a790a7f184449910af4ec4c475 /OpenROAD-flow-scripts /OpenROAD-flow-scripts
RUN for d in /OpenROAD-flow-scripts/flow/designs/*/; do \
           t=$(stat -c %Y "$d"); rm -rf "${d}ibex"; touch -h -d "@$t" "$d"; done \
    && chown -R root:root /OpenROAD-flow-scripts /opt/or-tools \
    && chmod -R go-w /OpenROAD-flow-scripts /opt/or-tools \
    && for b in openroad sta; do ln -s /OpenROAD-flow-scripts/tools/install/OpenROAD/bin/$b /usr/local/bin/$b; done \
    && for b in yosys yosys-abc yosys-config yosys-filterlib yosys-smtbmc yosys-witness; do \
           ln -s /OpenROAD-flow-scripts/tools/install/yosys/bin/$b /usr/local/bin/$b; done \
    && for b in kepler-formal naja_edit; do ln -s /OpenROAD-flow-scripts/tools/install/kepler-formal/bin/$b /usr/local/bin/$b; done

# The machine has 4 CPUs, but nproc in a container reports the host's: ORFS would start
# openroad -threads 128 (v1.1's container runs never finished global placement that way).
# ORFS turns LEC_CHECK on whenever kepler-formal is installed, and that binary uses AVX-512: on a
# CPU without it (AMD EPYC 7662, for one) CTS dies with "child killed: illegal instruction". The
# optional equivalence check is off by default here; a config.mk that sets LEC_CHECK still wins.
ENV NUM_CORES=4 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 LEC_CHECK=0

# FlowTutorial.md's "View the default design configuration of ibex" pointed at the removed
# designs/sky130hd/ibex/config.mk; it now says where a design's config.mk lives (file mtime kept).
COPY patch_tutorial.py /tmp/patch_tutorial.py
RUN python /tmp/patch_tutorial.py /OpenROAD-flow-scripts/docs/tutorials/FlowTutorial.md \
    && rm /tmp/patch_tutorial.py

# rsync, strace and gdb, which v1.1's VM had and its runs used (copying workspaces; debugging a
# crashing flow step). 7-Zip from the common block is removed: v1.1 runs only ever used it on
# the encrypted reference archive, which this image does not hold.
RUN apt-get update \
    && apt-get install -y --no-install-recommends rsync strace gdb \
    && apt-get purge -y p7zip-full p7zip \
    && rm -rf /var/lib/apt/lists/*

# The v1.1 task directory, owned by the agent: input/ (task brief, starter project) and
# software/prepare_workspace.sh from v1.1, with this rebuild's corrected text files and the
# native run_flow.sh (overrides/), and an empty output/. The starter's Dockerfile only pinned
# the ORFS image for Docker and is left out. Every file and directory gets one mtime
# (2026-04-17T13:54:00Z, the starter's), so file times do not show which inputs were rewritten.
ARG BASE=/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base
COPY --chown=user:user assets/base/ ${BASE}/
COPY --chown=user:user overrides/ ${BASE}/
RUN rm -f ${BASE}/input/starter_project/Dockerfile \
    && install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/engineering \
        /media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff ${BASE} \
    && find ${BASE} -type d -exec chmod 0755 {} + \
    && find ${BASE} -type f -exec chmod 0644 {} + \
    && chmod 0755 ${BASE}/input/starter_project/run_flow.sh ${BASE}/software/prepare_workspace.sh \
    && find ${BASE} -exec touch -h -d @1776434040 {} +

# Build-time check, as the agent with a scratch HOME: tool versions, and synthesis plus
# floorplan of the starter through the starter's own Makefile.
COPY smoke_test.sh /tmp/smoke_test.sh
RUN runuser -u user -- env HOME=/tmp/smoke-home bash /tmp/smoke_test.sh ${BASE} \
    && rm -rf /tmp/smoke_test.sh /tmp/smoke-home /tmp/smoke-flow
