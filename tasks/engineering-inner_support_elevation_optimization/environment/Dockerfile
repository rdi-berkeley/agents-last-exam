# Container image of engineering/inner_support_elevation_optimization.
#
# Offline software in assets/softwares/ (g2 only, mirrored to the Task's asset dataset):
#   cpython_3_10_22/cpython-3.10.22+20261009-x86_64-unknown-linux-gnu-install_only.tar.gz
#     python-build-standalone release 20261009 (github.com/astral-sh/python-build-standalone),
#     the last 3.10 build; a self-contained interpreter with the version v1.1's runtime had.
#   kratos_10_4_3_source/Kratos-10.4.3.tar.gz
#     github.com/KratosMultiphysics/Kratos/archive/refs/tags/v10.4.3.tar.gz, the sources and
#     tests of the installed Kratos, which eleven v1.1 runs fetched online.
FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ---- common tools: the set every v1.1 Linux Task gets ----
# /usr/local goes back to root: root's PATH finds python3 there (AgentsLastExam/ale#135).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        file unzip zip p7zip-full xz-utils bzip2 jq bc ripgrep tree sqlite3 poppler-utils \
        xdotool wmctrl xxd time \
    && rm -rf /var/lib/apt/lists/* \
    && chown -R root:root /usr/local
# ---- end of the common tools ----

# binutils: strings, which 11 v1.1 configs ran on native files. libglu1-mesa and the X client
# libraries: what the gmsh 4.15.2 wheel's libgmsh links against beyond the desktop base.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        binutils libglu1-mesa libxcursor1 libxft2 libxinerama1 libxrender1 libxfixes3 libfontconfig1 \
    && rm -rf /var/lib/apt/lists/*

# ---- the Kratos runtime: one Python 3.10 at /opt/ale-kratos, as v1.1's ----
# python, python3 and pip are this one for the agent. The base's Python 3.12 stays in /opt/python,
# where the verifier's own process finds it (tests/test.sh). libgmsh is linked where
# ctypes.util.find_library looks too, so a gmsh.py copied elsewhere still loads it (five v1.1 runs
# that vendored gmsh got "undefined symbol: gmshInitialize").
ARG KRATOS=/opt/ale-kratos
COPY kratos-requirements.txt /tmp/kratos-requirements.txt
RUN --mount=type=bind,source=assets/softwares,target=/tmp/softwares \
    set -eu; \
    cpython="/tmp/softwares/cpython_3_10_22/cpython-3.10.22+20261009-x86_64-unknown-linux-gnu-install_only.tar.gz"; \
    sources=/tmp/softwares/kratos_10_4_3_source/Kratos-10.4.3.tar.gz; \
    echo "1780de9ddda04e956d2a4a0ad09b7f5667d92f4f12cd0881ec939de5d542903f  $cpython" | sha256sum -c -; \
    echo "fd6b1b5495e40540b73b3ef2a44e3d0aade0fc98d3543005b07cd497121c9984  $sources" | sha256sum -c -; \
    install -d -m 0755 "$KRATOS"; \
    tar -xzf "$cpython" -C "$KRATOS" --strip-components=1 --no-same-owner; \
    export PIP_DISABLE_PIP_VERSION_CHECK=1; \
    "$KRATOS/bin/python3" -m pip install --no-cache-dir --no-deps -r /tmp/kratos-requirements.txt; \
    "$KRATOS/bin/python3" -m pip check; \
    rm /tmp/kratos-requirements.txt; \
    for name in python python3 pip pip3; do ln -sfn "$KRATOS/bin/$name" "/usr/local/bin/$name"; done; \
    gmshlib=$(cd "$KRATOS/lib" && ls libgmsh.so.* | head -n 1); \
    ln -sfn "$KRATOS/lib/$gmshlib" "/usr/local/lib/$gmshlib"; \
    ln -sfn "$gmshlib" /usr/local/lib/libgmsh.so; \
    ldconfig; \
    install -d -m 0755 "$KRATOS/src"; \
    tar -xzf "$sources" -C "$KRATOS/src" --no-same-owner; \
    chown -R root:root "$KRATOS"; \
    chmod -R u+rwX,go+rX,go-w "$KRATOS"

# The account that runs the verifier's native replay and every step that reads a submission.
RUN useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin isareplay

# ---- the v1.1 task directory ----
# input/ and software/ from the v1.1 data release, then this rebuild's changed documents and
# scripts (overrides/, see task.toml), all owned by the agent; output/ starts empty.
ARG BASE=/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base
COPY --chown=user:user assets/base/input ${BASE}/input
COPY --chown=user:user assets/base/software ${BASE}/software
COPY --chown=user:user overrides/ ${BASE}/
RUN install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/engineering \
        /media/user/data/agenthle/engineering/inner_support_elevation_optimization ${BASE} \
    && find ${BASE} -type d -exec chmod 0755 {} + \
    && find ${BASE} -type f -exec chmod 0644 {} +

# ---- build-time check, as the agent with a scratch HOME ----
COPY smoke_test.py /tmp/smoke_test.py
RUN runuser -u user -- env HOME=/tmp/smoke-home MPLCONFIGDIR=/tmp/smoke-home/mpl OMP_NUM_THREADS=1 \
        PYTHONDONTWRITEBYTECODE=1 python /tmp/smoke_test.py ${BASE}/software/scripts \
    && rm -rf /tmp/smoke_test.py /tmp/smoke-home \
    && test -z "$(find ${BASE} -name __pycache__)" \
    && test -z "$(find /home/user ! -user user -print)"
