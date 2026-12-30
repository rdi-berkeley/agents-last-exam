"""Build check: the runtime imports at the pinned versions, the wrapper runs it, the staged
datasets agree with the manifest, and causal-learn's PC and FCI, lingam's DirectLiNGAM and
pygam's GAM run on one staged dataset; g++ compiles.

usage: python smoke_test.py <task base directory>
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

base = Path(sys.argv[1])
versions = {
    "numpy": "2.4.4", "scipy": "1.17.1", "pandas": "2.3.3", "sklearn": "1.8.0", "statsmodels": "0.14.6",
    "networkx": "3.6.1", "matplotlib": "3.10.9", "lingam": "1.13.0",
}
for module, version in versions.items():
    found = __import__(module).__version__
    assert found == version, (module, found)
from importlib.metadata import version as dist_version  # noqa: E402

for dist, version in {"causal-learn": "0.1.4.8", "pygam": "0.12.0"}.items():
    assert dist_version(dist) == version, (dist, dist_version(dist))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import lingam  # noqa: E402
from causallearn.search.ConstraintBased.FCI import fci  # noqa: E402
from causallearn.search.ConstraintBased.PC import pc  # noqa: E402
from causallearn.utils.cit import fisherz  # noqa: E402
from pygam import LinearGAM, s  # noqa: E402

wrapper = base / "software/python_causal_env.sh"
assert os.access(wrapper, os.X_OK), wrapper
out = subprocess.run([str(wrapper), "-c", "import causallearn, lingam, sklearn, statsmodels; print('ok')"],
                     capture_output=True, text=True, check=True).stdout
assert out.strip() == "ok", out

manifest = json.loads((base / "input/manifest.json").read_text())
ids = [d["dataset_id"] for d in manifest["datasets"]]
assert ids == [f"dataset_{i:03d}" for i in range(1, 41)], ids
assert sorted(p.name for p in (base / "input/public").iterdir()) == ids
for d in manifest["datasets"]:
    task = json.loads((base / "input/public" / d["dataset_id"] / "task.json").read_text())
    header = (base / "input/public" / d["dataset_id"] / "synthetic.csv").open().readline().strip().split(",")
    assert task["dataset_id"] == d["dataset_id"] and task["observed_columns"] == d["features"] == header

df = pd.read_csv(base / "input/public/dataset_001/synthetic.csv")
X = df.to_numpy(dtype=float)
cg = pc(X, 0.01, fisherz, show_progress=False)
graph, _ = fci(X, fisherz, 0.01, show_progress=False, verbose=False)
model = lingam.DirectLiNGAM().fit(X)
gam = LinearGAM(s(0)).fit(X[:, 1], X[:, -1])
assert cg.G.graph.shape == graph.graph.shape == model.adjacency_matrix_.shape == (X.shape[1],) * 2
with tempfile.TemporaryDirectory() as tmp:
    plt.plot(X[:, 1], X[:, -1], ".")
    plt.savefig(Path(tmp) / "plot.png")
    (Path(tmp) / "a.cpp").write_text("#include <cstdio>\nint main(){std::puts(\"ok\");}\n")
    subprocess.run(["g++", "-O2", "-o", str(Path(tmp) / "a"), str(Path(tmp) / "a.cpp")], check=True)
    assert subprocess.run([str(Path(tmp) / "a")], capture_output=True, text=True).stdout.strip() == "ok"
print(f"smoke test passed: {len(ids)} datasets; PC, FCI, DirectLiNGAM and GAM ran on dataset_001 "
      f"({X.shape[0]} rows, {X.shape[1]} variables)")
