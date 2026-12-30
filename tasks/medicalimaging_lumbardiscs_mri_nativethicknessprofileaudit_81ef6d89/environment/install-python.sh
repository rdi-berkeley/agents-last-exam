#!/usr/bin/env bash
set -euo pipefail
uv python install 3.12
python_path=$(uv python find --managed-python 3.12)
uv pip install --python "$python_path" --system --break-system-packages numpy==1.26.4 scipy==1.15.3 nibabel==5.4.2 pynrrd==1.1.3 SimpleITK==2.5.3 pillow==11.3.0 matplotlib==3.10.8
ln -sf "$python_path" /usr/local/bin/python3
chmod -R a+rX /opt/python
python3 -c 'import sys, numpy, scipy, nibabel, nrrd, SimpleITK, PIL, matplotlib; print(sys.version); print(sys.prefix)'
