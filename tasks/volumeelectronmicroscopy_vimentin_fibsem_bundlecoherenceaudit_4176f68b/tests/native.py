"""Fresh pinned Slicer readback of each exchange and a cleared self-contained scene."""
from pathlib import Path,PurePosixPath
import os,sys,traceback,zipfile,xml.etree.ElementTree as ET
import numpy as np
import slicer,vtk
from vtk.util.numpy_support import vtk_to_numpy
sys.path.insert(0,"/home/user/workspace/helper")
from vif_core import *
from VifSlicer import grid,cache
O=None
N=0
def named(kind,name):
 nodes=[n for n in slicer.util.getNodesByClass(kind) if n.GetName()==name]
 if len(nodes)!=1:raise ValueError("Expected exactly one "+kind+" named "+name)
 return nodes[0]
def identity(*nodes):return all(n.GetAttribute(k)==v for n in nodes for k,v in IDENTITY.items())
def label_support(node,blank=False):
 if node.GetTransformNodeID():raise ValueError("Transformed segmentation")
 out=np.zeros(SHAPE,np.uint16);seg=node.GetSegmentation();n=seg.GetNumberOfSegments()
 if n!=(1 if blank else N):raise ValueError("Wrong segment count")
 for index in range(n):
  name=START_SEGMENT if blank else segment_name(index+1)
  sid=seg.GetNthSegmentID(index);s=seg.GetSegment(sid)
  if sid!=name or s.GetName()!=name:raise ValueError("Wrong segment ID/name/order")
  image=slicer.vtkOrientedImageData()
  if not node.GetBinaryLabelmapRepresentation(sid,image):
   if blank and s.GetRepresentation("Binary labelmap") is None:continue
   raise ValueError("Missing editable binary segment")
  data=image.GetPointData().GetScalars()
  if data is None or not image.GetNumberOfPoints():
   if blank:continue
   raise ValueError("Empty final segment")
  mask=vtk_to_numpy(data).reshape(image.GetDimensions()[::-1])>0
  if not mask.any():
   if blank:continue
   raise ValueError("Empty final segment")
  mat=vtk.vtkMatrix4x4();image.GetImageToWorldMatrix(mat);found=slicer.util.arrayFromVTKMatrix(mat)
  if not np.allclose(found[:3,:3],AFFINE[:3,:3],atol=TOL_MM,rtol=0):raise ValueError("Wrong segmentation lattice")
  delta=np.rint((found[:3,3]-ORIGIN_MM)/PITCH_MM).astype(np.int64)
  if not np.allclose(ORIGIN_MM+delta*PITCH_MM,found[:3,3],atol=TOL_MM,rtol=0):raise ValueError("Off-grid segment origin")
  extent=np.asarray(image.GetExtent()).reshape(3,2)
  coords=np.argwhere(mask)+(extent[:,0]+delta)[::-1]
  if np.any((coords<0)|(coords>=np.array(SHAPE))):raise ValueError("Segment outside original grid")
  pos=tuple(coords.T)
  if np.any(out[pos]):raise ValueError("Overlapping final segments")
  out[pos]=index+1
 return out
def table_ok(name,file,header):
 expected=read_csv(O/file,header);n=named("vtkMRMLTableNode",name)
 actual=[[n.GetCellText(i,j) for j in range(n.GetNumberOfColumns())] for i in range(n.GetNumberOfRows())]
 return identity(n) and tuple(n.GetColumnName(i) for i in range(n.GetNumberOfColumns()))==header and actual==expected
from model_checks import model_equal

def scene_equal(candidate,gray):
 raw=named("vtkMRMLScalarVolumeNode",RAW_NAME);grid(raw)
 initial=named("vtkMRMLSegmentationNode",START_NAME);final=named("vtkMRMLSegmentationNode",FINAL_NAME)
 return (identity(raw,initial,final) and len(slicer.util.getNodesByClass("vtkMRMLScalarVolumeNode"))==1
  and len(slicer.util.getNodesByClass("vtkMRMLSegmentationNode"))==2
  and len(slicer.util.getNodesByClass("vtkMRMLTableNode"))==2
  and len([node for node in slicer.util.getNodesByClass("vtkMRMLModelNode") if not node.GetHideFromEditors()])==1
  and not slicer.util.getNodesByClass("vtkMRMLTransformNode")
  and slicer.util.arrayFromVolume(raw).dtype==np.uint8
  and np.array_equal(slicer.util.arrayFromVolume(raw),gray)
  and not label_support(initial,True).any() and np.array_equal(label_support(final),candidate))

def embedded_model_equal(expected):
 node=named("vtkMRMLModelNode",MODEL_NAME)
 return identity(node) and not node.GetTransformNodeID() and model_equal(node.GetPolyData(),expected,standalone=False)

def empty_model_embedded():
 with zipfile.ZipFile(O/"scene.mrb") as archive:
  member,=[m for m in archive.namelist() if m.endswith(".mrml")]
  doc=ET.fromstring(archive.read(member));node,=[n for n in doc.iter("Model") if n.get("name")==MODEL_NAME]
  storage_id,=[r.partition(":")[2] for r in node.get("references","").split(";") if r.startswith("storage:")]
  storage,=[n for n in doc.iter("ModelStorage") if n.get("id")==storage_id]
  return storage.get("coordinateSystem")=="RAS" and archive.read(str(PurePosixPath(member).parent/storage.get("fileName")))==(O/"bundle_paths.vtp").read_bytes()
