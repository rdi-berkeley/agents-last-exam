#!/usr/bin/env bash
set -euo pipefail
python3 -m pip install --no-cache-dir uv==0.9.5
UV_PYTHON_INSTALL_DIR=/opt/chem-python python3 -m uv python install 3.11.14
UV_PYTHON_INSTALL_DIR=/opt/chem-python python3 -m uv venv --python 3.11.14 /opt/chem
python3 -m uv pip install --no-cache --python /opt/chem/bin/python -r /opt/chem-requirements.txt
rm -f /usr/local/bin/python /usr/local/bin/python3.11
install -m 755 /opt/chem-python-wrapper /usr/local/bin/python
ln -s /usr/local/bin/python /usr/local/bin/python3.11
python /opt/chem-smoke.py > /opt/chem-environment.json
python3 -c 'import sys; assert sys.version_info >= (3, 12)'
