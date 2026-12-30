FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.0

COPY assets/pypinyin-0.55.0-py2.py3-none-any.whl /opt/wu-verify/
RUN python3 -m pip install --no-cache-dir --no-index /opt/wu-verify/pypinyin-0.55.0-py2.py3-none-any.whl      && python3 -c 'import pypinyin; assert pypinyin.__version__ == "0.55.0"'
