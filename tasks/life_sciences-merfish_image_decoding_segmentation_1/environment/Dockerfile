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

# The Task's runtime in the system Python: v1.1's input/runtime_env/uv.lock (starfish 0.3.4,
# Cellpose 3.1.1, NumPy 1.26.4, SciPy 1.12.0, scikit-image 0.23.2, pandas 2.2.3 and the rest, 69
# packages), made for Python 3.11, installed at the same versions on this Python 3.12 with
# CPU-only PyTorch 2.3.1: the lock's CUDA build of torch 2.3.1, its 13 NVIDIA wheels and triton are
# left out, as there is no GPU. v1.1's runs built this environment with uv over the network on
# first use. python-xlib 0.33 came with the base image's /opt/python up to 0.1.1 (the accepted runs
# had it); 0.1.3 no longer ships it, so it is pinned here. The console scripts the install adds
# (cellpose, starfish, tifffile, f2py, ...) are linked into /usr/local/bin, since /opt/python/bin
# is not on the agent's PATH.
COPY requirements.txt /tmp/requirements.txt
RUN ls /opt/python/bin | sort > /tmp/bin-before \
    && python -m pip install --no-cache-dir --no-deps --index-url https://download.pytorch.org/whl/cpu \
        torch==2.3.1+cpu \
    && python -m pip install --no-cache-dir -r /tmp/requirements.txt python-xlib==0.33 \
    && ls /opt/python/bin | sort > /tmp/bin-after \
    && for f in $(comm -13 /tmp/bin-before /tmp/bin-after); do \
        if [ -f "/opt/python/bin/$f" ] && [ -x "/opt/python/bin/$f" ]; then ln -s "/opt/python/bin/$f" "/usr/local/bin/$f"; fi; \
    done \
    && rm /tmp/requirements.txt /tmp/bin-before /tmp/bin-after \
    && chown -R root:root /usr/local

# Numerical libraries and PyTorch use the 4 CPUs the Task declares, not the host's cores.
ENV OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 NUMBA_NUM_THREADS=4

# Cellpose's nuclei and cyto3 weights with their size models, in Cellpose 3.1.1's default model
# directory (~/.cellpose/models; CELLPOSE_LOCAL_MODELS_PATH is unset), so the models load offline.
# v1.1's runs downloaded them, and the Cellpose host answered HTTP 500 in four of them.
COPY --chown=user:user assets/cellpose/models/ /home/user/.cellpose/models/

# starfish 0.3.4's documentation sources, notebooks and example pipelines (GitHub tag 0.3.4),
# which about 20 v1.1 runs read online.
COPY assets/starfish-0.3.4/ /usr/share/doc/starfish-0.3.4/

# The v1.1 task directory: input/ from the v1.1 data release, with this rebuild's
# task_description.txt and output_contract.json from overrides/, and an empty output/. v1.1's
# runtime_env/, software/ (the uv wrapper) and reference.7z are left out. Owned by the agent,
# directories 0755 and files 0644, every entry at one fixed time (2026-10-27 00:00 UTC) so no
# edited input stands out by its date.
ARG BASE=/media/user/data/agenthle/life_sciences/merfish_image_decoding_segmentation_1/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
COPY --chown=user:user overrides/ ${BASE}/
RUN chmod -R u=rwX,go=rX ${BASE} /home/user/.cellpose \
    && install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/life_sciences \
        /media/user/data/agenthle/life_sciences/merfish_image_decoding_segmentation_1 ${BASE} \
        /home/user/.cellpose \
    && chown -R root:root /usr/share/doc/starfish-0.3.4 \
    && chmod -R u=rwX,go=rX /usr/share/doc/starfish-0.3.4 \
    && find /media/user/data/agenthle -exec touch -h -d @1793059200 {} +

# Build check, offline and as the agent (caches in a scratch directory): the pinned versions,
# the console scripts on PATH, the Cellpose weights' hashes, starfish's MERFISH recipe on a crop
# of the inputs, and Cellpose nuclei (automatic diameter) and cyto3 loading from the default
# model directory without a download.
COPY smoke_test.py /tmp/smoke_test.py
RUN --network=none smoke=$(mktemp -d) && chown user:user "$smoke" \
    && runuser -u user -- env HOME=/home/user MPLCONFIGDIR="$smoke/mpl" XDG_CACHE_HOME="$smoke/cache" \
        PATH="/usr/local/bin:/usr/bin:/bin" python3 /tmp/smoke_test.py ${BASE} \
    && rm -rf "$smoke" /tmp/smoke_test.py \
    && test -z "$(find /home/user ! -user user)"
