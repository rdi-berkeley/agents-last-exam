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

# The task's runtime in the system Python: CPU-only PyTorch 2.11.0, which v1.1's VM had, and
# v1.1's input/runtime_env/uv.lock (NumPy 1.26.4, diffusers 0.37.1, huggingface-hub 0.34.4,
# safetensors 0.6.2 and the rest of the lock), with SciPy and scikit-image for NumPy 1.26, and
# Matplotlib, which v1.1's VM also had and 9 of its 34 configurations imported to inspect images.
# v1.1's bootstrap built this overlay with uv over the network on first use.
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.11.0+cpu \
    && python -m pip install --no-cache-dir \
        numpy==1.26.4 diffusers==0.37.1 huggingface-hub==0.34.4 safetensors==0.6.2 \
        anyio==4.13.0 certifi==2026.4.22 charset-normalizer==3.4.7 filelock==3.29.0 fsspec==2026.3.0 \
        h11==0.16.0 hf-xet==1.4.3 httpcore==1.0.9 httpx==0.28.1 idna==3.13 importlib-metadata==9.0.0 \
        packaging==26.1 pillow==12.2.0 pyyaml==6.0.3 regex==2026.4.4 requests==2.33.1 tqdm==4.67.3 \
        typing-extensions==4.15.0 urllib3==2.6.3 zipp==3.23.1 \
        scipy==1.15.3 scikit-image==0.25.2 \
        matplotlib==3.10.8 contourpy==1.3.3 cycler==0.12.1 fonttools==4.62.1 kiwisolver==1.5.0 \
        pyparsing==3.3.2 python-dateutil==2.9.0.post0 six==1.17.0

# LEAP 1.26's CPU build: libleapct.so and its Python wrappers, as v1.1 vendored them
# (env/packages-linux/leap-cpu-torch), since upstream publishes only a CUDA build.
COPY --chown=root:root assets/leap/ /opt/python/lib/python3.12/site-packages/

# The v1.1 task directory: input/ with this rebuild's noisy sinogram and v1.1's checkpoint,
# owned by the agent, with the corrected text files (overrides/). v1.1's runtime_env/ and
# software/ described the uv bootstrap, which needs the network, and are left out.
ARG BASE=/media/user/data/agenthle/health_medicine/limited_angle_ct_dps_reconstruction/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
COPY --chown=user:user overrides/ ${BASE}/
RUN install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/health_medicine \
        /media/user/data/agenthle/health_medicine/limited_angle_ct_dps_reconstruction ${BASE}

COPY smoke_test.py /tmp/smoke_test.py
RUN HOME=/tmp/smoke-home python /tmp/smoke_test.py ${BASE} && rm -rf /tmp/smoke_test.py /tmp/smoke-home
