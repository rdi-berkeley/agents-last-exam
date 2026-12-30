#!/usr/bin/env bash
set -euo pipefail
export UV_PYTHON_INSTALL_DIR=/opt/chemistry-python
export UV_NO_CACHE=1
python3 -m pip install --no-cache-dir uv==0.13.0
python3 -m uv python install 3.11.13
python3 -m uv venv --python /opt/chemistry-python/cpython-3.11.13-linux-x86_64-gnu/bin/python3.11 /opt/chemistry
python3 -m uv pip install --python /opt/chemistry/bin/python \
    rdkit==2026.3.6 numpy==2.3.5 pandas==2.3.3 networkx==3.4.2 \
    pillow==11.3.0 python-dateutil==2.9.0.post0 pytz==2025.2 tzdata==2025.2 six==1.17.0
ln -sf /opt/chemistry/bin/python /usr/local/bin/python3.11
mkdir -p /home/user/output
chown user:user /home/user/output
