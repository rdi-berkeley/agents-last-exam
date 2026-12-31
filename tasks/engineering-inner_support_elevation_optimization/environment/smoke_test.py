"""Build-time check of the runtime and the public scripts, run as the agent (Dockerfile)."""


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
