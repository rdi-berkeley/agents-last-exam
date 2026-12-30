import numpy as np
import vtk
from vtk.util.numpy_support import vtk_to_numpy
from vif_core import PATH_TOL_MM, FIELD_VALUES

def model_equal(poly,expected,standalone=True):
 xyz,offsets,point,cell=expected
 if poly is None:return False
 if (poly.GetNumberOfPoints()!=len(xyz) or poly.GetNumberOfCells()!=len(offsets)-1 or
     poly.GetNumberOfLines()!=len(offsets)-1):return False
 if len(xyz):
  points=poly.GetPoints().GetData()
  if points.GetDataType()!=vtk.VTK_DOUBLE or not np.allclose(vtk_to_numpy(points),xyz,rtol=0,atol=PATH_TOL_MM):return False
  lines=poly.GetLines()
  if not np.array_equal(vtk_to_numpy(lines.GetOffsetsArray()),offsets):return False
  if not np.array_equal(vtk_to_numpy(lines.GetConnectivityArray()),np.arange(len(xyz))):return False
 for data,arrays in ((poly.GetPointData(),point),(poly.GetCellData(),cell)):
  if [data.GetArrayName(i) for i in range(data.GetNumberOfArrays())]!=list(arrays):return False
  for name,value in arrays.items():
   arr=data.GetArray(name)
   if arr is None:return False
   actual=vtk_to_numpy(arr)
   if actual.shape!=value.shape or actual.dtype!=value.dtype:return False
   tol=1e-7 if name in ("tangent_ras","local_nematic_order") else 1e-5
   if value.dtype.kind in "iu":
    if not np.array_equal(actual,value):return False
   elif not np.allclose(actual,value,atol=tol,rtol=0,equal_nan=True):return False
 if standalone:
  fields=poly.GetFieldData()
  if [fields.GetArrayName(i) for i in range(fields.GetNumberOfArrays())]!=list(FIELD_VALUES):return False
  for name,val in FIELD_VALUES.items():
   array=fields.GetAbstractArray(name)
   if array is None or array.GetNumberOfValues()!=1 or array.GetValue(0)!=val:return False
 return True
