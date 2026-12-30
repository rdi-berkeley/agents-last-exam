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

# The verifier rebuilds the submitted config.mk with the same native ORFS install the agent
# has; these layers are the solver image's (environment/Dockerfile), so Docker shares them.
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

ENV NUM_CORES=4 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 LEC_CHECK=0

# The unprivileged account each rebuild runs as (verify.py drops to it with setpriv).
RUN useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin flowrun
