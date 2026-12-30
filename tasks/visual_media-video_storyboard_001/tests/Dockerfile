FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# The scorer reads the shot log with python-docx 1.2.0 and lxml 6.0.2, the solver's versions.
RUN python3 -m pip install --no-cache-dir python-docx==1.2.0 lxml==6.0.2 \
    && python3 -m pip check \
    && chown -R root:root /usr/local
