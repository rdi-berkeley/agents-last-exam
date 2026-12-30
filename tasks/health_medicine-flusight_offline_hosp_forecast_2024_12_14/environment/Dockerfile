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

# The task's runtime in the system Python: every package of v1.1's input/runtime_env/uv.lock at
# its locked version (numpy 2.2.6, pandas 2.3.3, python-dateutil, pytz, six, tzdata), which v1.1's
# software/ wrappers built with uv over the network. scipy, statsmodels and scikit-learn (with
# patsy, packaging, joblib and threadpoolctl) are at the versions v1.1's VM had in /usr/bin/python3,
# where R03 fitted Ridge, Huber and WLS models and 12 runs looked for scipy in their default Python.
RUN python -m pip install --no-cache-dir \
        numpy==2.2.6 pandas==2.3.3 python-dateutil==2.9.0.post0 pytz==2026.1.post1 six==1.17.0 \
        tzdata==2026.1 \
        scipy==1.15.3 statsmodels==0.14.6 patsy==1.0.2 packaging==26.2 \
        scikit-learn==1.7.2 joblib==1.5.3 threadpoolctl==3.6.0 \
    && python -m pip check

# Numerical libraries and joblib's process pools use the 4 CPUs the Task declares, not the
# Host's cores that os.cpu_count() reports.
ENV OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 LOKY_MAX_CPU_COUNT=4

# The v1.1 task directory: input/ from the v1.1 data release (assets/), this rebuild's
# task_prompt.md and source_provenance.md and the two offline software/ wrappers (overrides/),
# and an empty output/. No reference archive. The agent can read, but not edit, the inputs.
ARG BASE=/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
COPY --chown=user:user overrides/ ${BASE}/
RUN printf '%s\n' \
        "61c165879482bb0c8b77865006037db442198752542c9ecf08753a5cb9d54d30  ${BASE}/input/historical_weekly_hospital_admissions_asof_2024-12-14.csv" \
        "3cad56c9f3ac6c8c5e91c3bb80b8a865f25fc0a21f9f45b9af0a76c0a6836c55  ${BASE}/input/forecast_output_template.csv" \
        "543793b7d945ba0ddf25b244f2e2a026c6583f64fe5f0f4f1e0f5acf193d92bf  ${BASE}/input/locations.csv" \
        "a25b247767e6efcfd4e53e82112828a68917f7a3f79c40c8c7b755926f7852c0  ${BASE}/input/output_contract.json" \
        "1dee62f556e998206241d6e121a8b10f6aa3e4c556f2c7587a114ba8da5f86ed  ${BASE}/input/forecast_output_schema.md" \
        "7592d2158cfa17367ce5f49828f16bb1509b57b69d0672cec32dcb699f978d03  ${BASE}/input/TASK_INSTRUCTIONS.md" \
        "f921e1aadc3aa426350b06842f514f5399e7a2082b60ca9453d954822fa07ede  ${BASE}/input/runtime_env/pyproject.toml" \
        "d4159664810509220f138cba391641e75d4fc4c95a7be5f96587cf06a1f6df76  ${BASE}/input/runtime_env/uv.lock" \
        | sha256sum -c - \
    && grep -qx '## Evaluation' ${BASE}/input/task_prompt.md \
    && printf '\n' >> ${BASE}/input/TASK_INSTRUCTIONS.md \
    && sed -n '/^## Evaluation$/,$p' ${BASE}/input/task_prompt.md >> ${BASE}/input/TASK_INSTRUCTIONS.md \
    && test -z "$(find /media/user/data -iname 'reference*')" \
    && install -d -o user -g user ${BASE}/output \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/health_medicine \
        /media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14 ${BASE} \
    && chmod 0755 /media/user /media/user/data /media/user/data/agenthle \
        /media/user/data/agenthle/health_medicine \
        /media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14 \
    && find ${BASE} -type d -exec chmod 0755 {} + \
    && find ${BASE} -type f -exec chmod 0644 {} + \
    && chown -R root:root ${BASE}/input \
    && chmod 0755 ${BASE}/software/bootstrap_runtime.sh ${BASE}/software/python_with_task_deps.sh

# Build check, as the agent with a scratch HOME: the packages import at their versions through
# python3 and the wrapper, the bootstrap exits 0, joblib sees 4 CPUs, and pandas, statsmodels,
# scikit-learn and scipy fit small models on the snapshot. It leaves nothing behind.
COPY smoke_test.sh /tmp/smoke_test.sh
RUN smoke=$(mktemp -d) && chown user:user "$smoke" \
    && runuser -u user -- env HOME="$smoke" bash /tmp/smoke_test.sh ${BASE} \
    && rm -rf "$smoke" /tmp/smoke_test.sh \
    && find ${BASE} -name __pycache__ -prune -exec rm -rf {} + \
    && test -z "$(find ${BASE}/output -mindepth 1)" \
    && test -z "$(find /home/user ! -user user)"
