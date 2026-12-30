import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sys

import Bio
from Bio.PDB import PDBParser
import matplotlib
import numpy


source = Path("/home/user/pore_assembly.pdb")
assert hashlib.sha256(source.read_bytes()).hexdigest() == "abaec134330210a2b201708a9d502552207c29daac1059429d5528ad76b8a9bb"
assert sys.version_info >= (3, 12)
assert numpy.__version__ == "2.2.6"
assert Bio.__version__ == "1.85"
assert matplotlib.__version__ == "3.10.3"
assert shutil.which("mkdssp")
assert os.access("/home/user/.config/matplotlib", os.W_OK)
matplotlib.use("Agg")
from matplotlib import pyplot

figure, axes = pyplot.subplots()
axes.plot([0, 1], [0, 1])
rendered = io.BytesIO()
figure.savefig(rendered, format="png")
pyplot.close(figure)
assert rendered.getvalue().startswith(b"\x89PNG\r\n\x1a\n")
structure = PDBParser(QUIET=True).get_structure("pore", source)
coordinates = numpy.array([atom.coord for atom in structure.get_atoms() if atom.name == "CA"])
assert coordinates.shape[1] == 3 and numpy.isfinite(coordinates).all()
print(json.dumps({
    "python": sys.version.split()[0],
    "numpy": numpy.__version__,
    "biopython": Bio.__version__,
    "matplotlib": matplotlib.__version__,
    "mkdssp": shutil.which("mkdssp"),
    "matplotlib_config": matplotlib.get_configdir(),
    "rendered_png_bytes": rendered.tell(),
    "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
    "alpha_carbons": len(coordinates),
}))
