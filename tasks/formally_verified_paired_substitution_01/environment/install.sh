#!/usr/bin/env bash
set -euo pipefail
mkdir -p /opt/lean /opt/python /opt/build
cd /opt/build
curl --fail --location --retry 5 https://www.python.org/ftp/python/3.13.12/Python-3.13.12.tar.xz -o python.tar.xz
tar -xf python.tar.xz
cd Python-3.13.12
./configure --prefix=/opt/python --with-ensurepip=install
make -j4
make install
ln -sf /opt/python/bin/python3 /usr/local/bin/python3
ln -sf /opt/python/bin/python3 /usr/local/bin/python
cd /opt/build
curl --fail --location --retry 5 https://github.com/leanprover/lean4/releases/download/v4.19.0/lean-4.19.0-linux.tar.zst -o lean.tar.zst
tar --zstd -xf lean.tar.zst --strip-components=1 -C /opt/lean
export PATH="/opt/lean/bin:/opt/python/bin:$PATH"
git clone https://github.com/leanprover-community/mathlib4.git /opt/mathlib
cd /opt/mathlib
git checkout c44e0c8ee63ca166450922a373c7409c5d26b00b
lake exe cache get
lake env printenv LEAN_PATH | tr ':' '\n' | while read -r item; do realpath -m "$item"; done | paste -sd ':' > /opt/mathlib-path
python3 --version
lean --version
rm -rf /opt/build
