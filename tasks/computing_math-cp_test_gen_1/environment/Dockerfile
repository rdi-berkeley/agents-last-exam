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

# Numerical libraries use the 4 CPUs the Task declares, not the Host's cores.
ENV OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4

# The compiler is the base image's Ubuntu 22.04 build-essential: g++ 11.4.0 (as on v1.1's VM) with
# libasan6 and libubsan1, libstdc++6 12.3.0. The separate verifier runs on this image, compiles
# gen.cpp and the hidden submissions with the same g++ and runs them on the same libstdc++, and
# runs the agent's compiler call and generator as this account (tests/isolation.py): no home,
# no login shell, no group but its own.
RUN useradd --system --user-group --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin cpgen

# The v1.1 task directory: input/ from the v1.1 data release (assets/, unchanged) and an empty
# output/, owned by the agent; directories 0755, files 0644. No reference archive. Every input
# gets one fixed modification time.
ARG BASE=/media/user/data/agenthle/computing_math/cp_test_gen_1/default
COPY --chown=user:user assets/default/input/ ${BASE}/input/
RUN cd ${BASE} \
    && printf '%s\n' \
        "0663f8f608f9dd964e3aa0a364801bd8f20d72d93bfc1e5905b1c3ab9abcd0c6  input/Binary String Copying Inputs.xlsx" \
        "7adfa7580639d0bd338d9f15dafe2b809a91e23ce4e1d873162ba0040c3c374c  input/Binary String Copying Problem Statement.pdf" \
        | sha256sum -c --quiet - \
    && install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/computing_math \
        /media/user/data/agenthle/computing_math/cp_test_gen_1 ${BASE} \
    && chmod 0755 /media/user /media/user/data /media/user/data/agenthle \
        /media/user/data/agenthle/computing_math /media/user/data/agenthle/computing_math/cp_test_gen_1 \
    && find ${BASE} -type d -exec chmod 0755 {} + \
    && find ${BASE} -type f -exec chmod 0644 {} + \
    && find ${BASE}/input -exec touch -h -d @1777248000 {} +

# Build check, as the agent with a scratch HOME: g++ 11.4.0 compiles and runs C++17 with -O2 and
# with -fsanitize=address,undefined; pdftotext reads the statement; openpyxl and unzip read the
# submission list; GNU time and bc work; the inputs share one modification time; the verifier's
# account exists; nothing in /home/user belongs to another account.
COPY smoke_test.sh /tmp/smoke_test.sh
RUN smoke=$(mktemp -d) && chown user:user "$smoke" \
    && runuser -u user -- env HOME="$smoke" bash /tmp/smoke_test.sh ${BASE} "$smoke" \
    && rm -rf "$smoke" /tmp/smoke_test.sh \
    && test "$(find ${BASE}/input -printf '%T@\n' | sort -u)" = "1777248000.0000000000" \
    && id cpgen \
    && test -z "$(find /home/user ! -user user)"
