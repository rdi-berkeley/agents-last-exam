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

# The Task's runtime in the system Python: v1.1's input/runtime_env/uv.lock (NumPy 2.4.4,
# SciPy 1.17.1, pandas 2.3.3, scikit-learn 1.8.0, statsmodels 0.14.6, networkx 3.6.1 and their
# dependencies), which v1.1's wrapper installed with uv over the network on first use;
# Matplotlib 3.10.9, which v1.1's VM had; and the causal-discovery toolkits causal-learn 0.1.4.8
# and lingam 1.13.0, which v1.1's runs installed. lingam and its pygam declare SciPy caps
# (<= 1.13.1, < 1.17) that would replace the lock's SciPy, so those two install without their
# dependency metadata; smoke_test.py runs them on SciPy 1.17.1. g++ is in the base image.
RUN python -m pip install --no-cache-dir \
        numpy==2.4.4 scipy==1.17.1 pandas==2.3.3 scikit-learn==1.8.0 statsmodels==0.14.6 networkx==3.6.1 \
        joblib==1.5.3 threadpoolctl==3.6.0 patsy==1.0.2 packaging==26.1 python-dateutil==2.9.0.post0 \
        pytz==2026.1.post1 tzdata==2026.1 six==1.17.0 \
        matplotlib==3.10.9 contourpy==1.3.3 cycler==0.12.1 fonttools==4.62.1 kiwisolver==1.5.0 pyparsing==3.3.2 \
        causal-learn==0.1.4.8 graphviz==0.21 pydot==4.0.1 tqdm==4.70.1 momentchi2==0.1.8 \
        psy==0.0.1 semopy==2.3.11 autograd==1.9.1 progressbar2==4.7.1 python-utils==4.2.2 \
        numdifftools==0.11.2 sympy==1.14.0 mpmath==1.3.0 typing-extensions==4.16.0 \
    && python -m pip install --no-cache-dir --no-deps lingam==1.13.0 pygam==0.12.0

# The v1.1 task directory: input/ with the relabelled datasets and manifest (environment/assets,
# made by the rebuild from v1.1's release) and v1.1's runtime_env/, the corrected prompt, brief
# and wrapper (overrides/), and an empty output/, all owned by the agent.
ARG BASE=/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
COPY --chown=user:user overrides/ ${BASE}/
RUN chmod -R u=rwX,go=rX ${BASE} \
    && chmod 0755 ${BASE}/software/python_causal_env.sh \
    && install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/computing_math \
        /media/user/data/agenthle/computing_math/synthetic_causal_structure_inference ${BASE}

COPY smoke_test.py /tmp/smoke_test.py
RUN HOME=/tmp/smoke-home MPLCONFIGDIR=/tmp/smoke-home/mpl python /tmp/smoke_test.py ${BASE} \
    && rm -rf /tmp/smoke_test.py /tmp/smoke-home
