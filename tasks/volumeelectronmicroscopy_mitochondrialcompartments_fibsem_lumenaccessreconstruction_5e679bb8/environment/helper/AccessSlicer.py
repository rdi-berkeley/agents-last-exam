"""Optional export of the operator's own reconstruction. No inference or reference labels."""
import os,sys,platform
from pathlib import Path
import numpy as np
import slicer,vtk
from access_core import *
def tag(node):
 for k,v in IDENTITY.items():node.SetAttribute(k,v)
def cache(path):
 path=Path(path);path.mkdir(parents=True,exist_ok=True)
 for k in ("TEMP","TMP","TMPDIR"):os.environ[k]=str(path)
 slicer.app.temporaryPath=str(path);slicer.app.applicationLogic().SetTemporaryPath(str(path))
 slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(path))
def grid(node):
 mat=vtk.vtkMatrix4x4();node.GetIJKToRASMatrix(mat)
 if node.GetTransformNodeID() or tuple(node.GetImageData().GetDimensions())!=SHAPE[::-1] or not np.allclose(slicer.util.arrayFromVTKMatrix(mat),AFFINE,rtol=0,atol=TOL_MM):raise ValueError("Wrong native grid/transform")
def table(name,header,rows):
 node=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLTableNode",name)
 for j,key in enumerate(header):
  arr=vtk.vtkStringArray();arr.SetName(key)
  for row in rows:arr.InsertNextValue(str(row[j]))
  node.AddColumn(arr)
 tag(node);return node
def export_from_array(workspace,labels,methods):
 w=Path(workspace);out=w/"output"
 if not out.is_dir() or any(out.iterdir()):raise ValueError("The exact output folder must exist and be empty")
 if not isinstance(methods,list) or not methods or any(not isinstance(m,str) or not m.strip() for m in methods):raise ValueError("Truthful nonempty method descriptions required")
 labels=np.asarray(labels);check_labels(labels);cache(w/"work/native_save")
 slicer.mrmlScene.Clear(0)
 if not slicer.util.loadScene(str(w/"input/starter_scene.mrb")):raise OSError("Cannot reopen legal starter")
 raw=slicer.util.getNode(RAW_NAME);parent=slicer.util.getNode(PARENT_NAME);grid(raw);grid(parent)
 if not np.array_equal(labels>0,slicer.util.arrayFromVolume(parent)>0):raise ValueError("Three final classes must exactly partition the unchanged legal mitochondrial domain")
 gray=slicer.util.arrayFromVolume(raw)
 access,detour,foci,rows,component_rows,qc=derive(labels,gray)
 segmentation=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode",FINAL_NAME)
 segmentation.CreateDefaultDisplayNodes();segmentation.SetReferenceImageGeometryParameterFromVolumeNode(raw);tag(segmentation)
 for i,(name,color) in enumerate(zip(SEGMENTS,COLORS),1):
  sid=segmentation.GetSegmentation().AddEmptySegment(name,name,color)
  slicer.util.updateSegmentBinaryLabelmapFromArray((labels==i).astype(np.uint8),segmentation,sid,raw)
 # All three editable binary classes remain represented, including a legal empty class.
 segmentation.CreateClosedSurfaceRepresentation()
 volume=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode",ACCESS_NAME)
 volume.CreateDefaultDisplayNodes();slicer.util.updateVolumeFromArray(volume,access)
 matrix=vtk.vtkMatrix4x4();raw.GetIJKToRASMatrix(matrix);volume.SetIJKToRASMatrix(matrix)
 volume.SetAttribute("VoxelValueUnit","nm");tag(volume)
 table(TABLES[0],MEASUREMENTS,rows);table(TABLES[1],COMPONENTS,component_rows)
 slicer.util.setSliceViewerLayers(background=raw)
 if not slicer.util.saveNode(segmentation,str(out/"final.seg.nrrd")):raise OSError("Cannot save editable segmentation")
 write_nii(out/"final_labels.nii.gz",labels,"labels");write_nii(out/"lumen_access.nii.gz",access,"access")
 write_csv(out/"measurements.csv",MEASUREMENTS,rows);write_csv(out/"access_components.csv",COMPONENTS,component_rows)
 write_json(out/"qc_report.json",qc)
 write_json(out/"provenance.json",{"schema_version":1,"task_id":TASK_ID,"revision":REVISION,"case":CASE,
  "software":{"name":"3D Slicer","version":str(slicer.app.applicationVersion),"revision":str(slicer.app.repositoryRevision),
  "python":".".join(map(str,sys.version_info[:3])),"os":platform.system(),"architecture":platform.machine(),"numpy":np.__version__,
  "scipy":__import__("scipy").__version__,"scikit_image":__import__("skimage").__version__},
  "input_sha256":{name:sha256(w/"input"/name) for name in INPUT_FILES},"methods":methods,"coordinate_convention":CONVENTION,"resampling":"none"})
 if not slicer.util.saveScene(str(out/"scene.mrb")):raise OSError("Cannot save self-contained scene")
 if not all((out/name).is_file() and (out/name).stat().st_size for name in FINAL_FILES):raise OSError("Incomplete export")
 return qc
