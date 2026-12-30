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

# The task's runtime in the system Python: every package of v1.1's input/runtime_env/uv.lock
# at its locked version (tzdata is locked for Windows only). The lock targets Python 3.11;
# on 3.12 these versions give the same simulation, episode for episode. gym 0.9.4 has only
# an sdist, built here. v1.1 left this to the agent, with uv and the network.
RUN python -m pip install --no-cache-dir \
        simglucose==0.2.11 numpy==2.4.4 scipy==1.17.1 pandas==3.0.2 matplotlib==3.10.8 \
        pyyaml==6.0.3 setuptools==81.0.0 gym==0.9.4 gymnasium==0.29.1 \
        certifi==2026.2.25 charset-normalizer==3.4.7 cloudpickle==3.1.2 contourpy==1.3.3 \
        cycler==0.12.1 dill==0.4.1 farama-notifications==0.0.4 fonttools==4.62.1 idna==3.11 \
        kiwisolver==1.5.0 multiprocess==0.70.19 packaging==26.0 pathos==0.3.5 pillow==12.2.0 \
        pox==0.3.7 ppft==1.7.8 pyglet==2.1.14 pyparsing==3.3.2 python-dateutil==2.9.0.post0 \
        requests==2.33.1 six==1.17.0 typing-extensions==4.15.0 urllib3==2.6.3 \
    && python -m pip check

# The hidden evaluation's patients are SimGlucose's adult, adolescent and child #009 and #010:
# this SimGlucose keeps only the public #001-#008 (the verifier simulates with its own full
# table). The verifier, which runs on this image, runs 8 episodes at a time, each worker's
# controllers as an account of its own, `controller0` to `controller7`.
COPY strip_holdout.py /tmp/strip_holdout.py
RUN python /tmp/strip_holdout.py && rm /tmp/strip_holdout.py \
    && for slot in 0 1 2 3 4 5 6 7; do \
        useradd --system --user-group --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin "controller$slot"; \
    done

# The v1.1 task directory: input/ from the v1.1 data release, owned by the agent, with this
# rebuild's isolated runner and corrected text (overrides/). Left out: v1.1's public/runtime/
# (a Dockerfile and requirements.txt that install over the network), runtime_env/uv.lock (a
# Python 3.11 lock of what is preinstalled here) and software/ (a README about both).
ARG BASE=/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
COPY --chown=user:user overrides/ ${BASE}/
RUN rm -rf ${BASE}/input/public/runtime ${BASE}/input/runtime_env/uv.lock \
    && install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/health_medicine \
        /media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1 ${BASE} \
    && find ${BASE} -type d -exec chmod 0755 {} + \
    && find ${BASE} -type f -exec chmod 0644 {} +

COPY smoke_test.py /tmp/smoke_test.py
RUN su user -s /bin/bash -c "cd /tmp && HOME=/tmp/smoke-home PYTHONDONTWRITEBYTECODE=1 python /tmp/smoke_test.py ${BASE}" \
    && rm -rf /tmp/smoke_test.py /tmp/smoke-home \
    && find ${BASE} -name __pycache__ -prune -exec rm -rf {} +
