#!/usr/bin/env bash
# Linux VM image of engineering/inner_support_elevation_optimization on vm-ubuntu24-base. Runs as
# root in the build VM with environment/ as cwd and the network open (task-authoring.md).
#
# Offline software in assets/softwares/ (g2 only, mirrored to the Task's asset dataset):
#   cpython_3_10_22/cpython-3.10.22+20261009-x86_64-unknown-linux-gnu-install_only.tar.gz
#     python-build-standalone release 20261009 (github.com/astral-sh/python-build-standalone),
#     the last 3.10 build; a self-contained interpreter, since Ubuntu 24.04 has no 3.10.
#   kratos_10_4_3_source/Kratos-10.4.3.tar.gz
#     github.com/KratosMultiphysics/Kratos/archive/refs/tags/v10.4.3.tar.gz, the sources and
#     tests of the installed Kratos, which eleven v1.1 runs fetched online.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
BASE=/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base
KRATOS=/opt/ale-kratos
CPYTHON=assets/softwares/cpython_3_10_22/cpython-3.10.22+20261009-x86_64-unknown-linux-gnu-install_only.tar.gz
SOURCES=assets/softwares/kratos_10_4_3_source/Kratos-10.4.3.tar.gz

# ---- common tools: the set every v1.1 Linux Task gets ----
# /usr/local goes back to root: the base unpacks Node there with the tarball's uid 1000, the
# agent account, and root's PATH finds python3 there (AgentsLastExam/ale#135).
apt-get update
apt-get install -y --no-install-recommends \
    file unzip zip p7zip-full xz-utils bzip2 jq bc ripgrep tree sqlite3 poppler-utils \
    xdotool wmctrl xxd
# ---- end of the common tools ----
# binutils: strings, which 11 v1.1 configs ran on native files. libglu1-mesa and the X client
# libraries: what the gmsh 4.15.2 wheel's libgmsh links against beyond the desktop base.
apt-get install -y --no-install-recommends \
    binutils libglu1-mesa libxcursor1 libxft2 libxinerama1 libxrender1 libxfixes3 libfontconfig1
rm -rf /var/lib/apt/lists/*
chown -R root:root /usr/local

# ---- the Kratos runtime: one Python 3.10 at /opt/ale-kratos, as v1.1's ----
echo "1780de9ddda04e956d2a4a0ad09b7f5667d92f4f12cd0881ec939de5d542903f  $CPYTHON" | sha256sum -c -
install -d -m 0755 "$KRATOS"
tar -xzf "$CPYTHON" -C "$KRATOS" --strip-components=1 --no-same-owner
PIP_DISABLE_PIP_VERSION_CHECK=1 "$KRATOS/bin/python3" -m pip install --no-cache-dir --no-deps \
    -r kratos-requirements.txt
PIP_DISABLE_PIP_VERSION_CHECK=1 "$KRATOS/bin/python3" -m pip check
# The agent's single interpreter: python, python3 and pip are this one. Ubuntu's own python3.12
# stays at /usr/bin for the desktop.
for name in python python3 pip pip3; do
    ln -sfn "$KRATOS/bin/$name" "/usr/local/bin/$name"
done
# libgmsh where ctypes.util.find_library looks too, so a gmsh.py copied elsewhere still loads
# it (five v1.1 runs that vendored gmsh got "undefined symbol: gmshInitialize").
gmshlib=$(cd "$KRATOS/lib" && ls libgmsh.so.* | head -n 1)
ln -sfn "$KRATOS/lib/$gmshlib" "/usr/local/lib/$gmshlib"
ln -sfn "$gmshlib" /usr/local/lib/libgmsh.so
ldconfig

echo "fd6b1b5495e40540b73b3ef2a44e3d0aade0fc98d3543005b07cd497121c9984  $SOURCES" | sha256sum -c -
install -d -m 0755 "$KRATOS/src"
tar -xzf "$SOURCES" -C "$KRATOS/src" --no-same-owner
chown -R root:root "$KRATOS"
chmod -R u+rwX,go+rX,go-w "$KRATOS"

# ---- the v1.1 task directory ----
# input/ and software/ from the v1.1 data release, then this rebuild's changed documents and
# scripts (overrides/, see task.toml), all owned by the agent; output/ starts empty.
install -d -m 0755 /media/user /media/user/data
install -d -o user -g user -m 0755 /media/user/data/agenthle \
    /media/user/data/agenthle/engineering \
    /media/user/data/agenthle/engineering/inner_support_elevation_optimization "$BASE"
cp -r assets/base/input assets/base/software "$BASE/"
cp -r overrides/. "$BASE/"
install -d "$BASE/output"
chown -R user:user "$BASE"
find "$BASE" -type d -exec chmod 0755 {} +
find "$BASE" -type f -exec chmod 0644 {} +

# ---- smoke tests, as the agent with a scratch HOME ----
scratch=$(runuser -u user -- mktemp -d)
runuser -u user -- env HOME="$scratch" MPLCONFIGDIR="$scratch/mpl" OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 \
    python - "$BASE/software/scripts" <<'PY'
import importlib.metadata as metadata
import sys

import KratosMultiphysics as Kratos
import KratosMultiphysics.GeoMechanicsApplication  # noqa: F401
import KratosMultiphysics.LinearSolversApplication  # noqa: F401
import KratosMultiphysics.StructuralMechanicsApplication  # noqa: F401
from KratosMultiphysics.GeoMechanicsApplication.geomechanics_U_Pw_solver import UPwSolver  # noqa: F401

assert sys.prefix == "/opt/ale-kratos", sys.prefix
assert sys.version_info[:2] == (3, 10), sys.version
assert metadata.version("KratosMultiphysics") == "10.4.3"
model = Kratos.Model()
part = model.CreateModelPart("Smoke")
part.CreateNewNode(1, 0.0, 0.0, 0.0)

import gmsh

gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 0)
gmsh.model.add("smoke")
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.model.mesh.generate(3)
assert len(gmsh.model.mesh.getNodes()[0]) > 8
gmsh.finalize()

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy, psutil, scipy.sparse, shapely.geometry, triangle  # noqa: E401,F401
from PIL import Image  # noqa: F401

plt.plot([0, 1], [0, 1])
plt.savefig(io.BytesIO(), format="png")
sys.path.insert(0, sys.argv[1])
import native_family_runner, native_model_contract, native_result_adapter  # noqa: E401,F401

print("smoke ok", metadata.version("gmsh"), numpy.__version__, scipy.__version__)
PY
rm -rf "$scratch"
find "$BASE" -name __pycache__ -prune -exec rm -rf {} +
stray=$(find /home/user ! -user user -print)
if [ -n "$stray" ]; then
    echo "files in /home/user not owned by user:" >&2
    echo "$stray" >&2
    exit 1
fi
