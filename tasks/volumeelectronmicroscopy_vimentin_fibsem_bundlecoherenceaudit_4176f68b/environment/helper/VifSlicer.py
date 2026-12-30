"""Optional export of a solver's own fiber masks; no reference data or inference."""
import os,sys
from pathlib import Path
import numpy as np
import slicer,vtk
from vtk.util.numpy_support import numpy_to_vtk,numpy_to_vtkIdTypeArray
from vif_core import *
def tag(node):
 for k,v in IDENTITY.items():node.SetAttribute(k,v)
def cache(path):
 path=Path(path);path.mkdir(parents=True,exist_ok=True)
 for k in ("TEMP","TMP","TMPDIR"):os.environ[k]=str(path)
 slicer.app.temporaryPath=str(path)
 slicer.app.applicationLogic().SetTemporaryPath(str(path))
 slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(path))
def grid(node):
 mat=vtk.vtkMatrix4x4();node.GetIJKToRASMatrix(mat)
 if node.GetTransformNodeID() or tuple(node.GetImageData().GetDimensions())!=SHAPE[::-1] or not np.allclose(
    slicer.util.arrayFromVTKMatrix(mat),AFFINE,rtol=0,atol=TOL_MM):raise ValueError("Wrong native grid or transform")
def table(name,header,rows):
 node=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLTableNode",name)
 for j,key in enumerate(header):
  arr=vtk.vtkStringArray();arr.SetName(key)
  for row in rows:arr.InsertNextValue(str(row[j]))
  node.AddColumn(arr)
 tag(node);return node
def polydata(fibers):
 xyz,offsets,point,cell=model_arrays(fibers)
 result=vtk.vtkPolyData();points=vtk.vtkPoints();points.SetData(numpy_to_vtk(xyz,deep=True));result.SetPoints(points)
 lines=vtk.vtkCellArray()
 lines.SetData(numpy_to_vtkIdTypeArray(offsets,deep=True),numpy_to_vtkIdTypeArray(np.arange(len(xyz),dtype=np.int64),deep=True))
 result.SetLines(lines)
 for dest,values in ((result.GetPointData(),point),(result.GetCellData(),cell)):
  for key,data in values.items():
   arr=numpy_to_vtk(np.ascontiguousarray(data),deep=True);arr.SetName(key);dest.AddArray(arr)
 for key,val in FIELD_VALUES.items():
  arr=vtk.vtkStringArray();arr.SetName(key);arr.InsertNextValue(val);result.GetFieldData().AddArray(arr)
 return result
def embed_empty_model(scene,vtp,work):
 import xml.etree.ElementTree as ET
 from pathlib import PurePosixPath
 import zipfile
 replacement=Path(work)/"empty_model_scene.mrb"
 with zipfile.ZipFile(scene) as prior:
  member,=[n for n in prior.namelist() if n.endswith(".mrml")]
  doc=ET.fromstring(prior.read(member));node,=[n for n in doc.iter("Model") if n.get("name")==MODEL_NAME]
  storage_id,=[ref.partition(":")[2] for ref in node.get("references","").split(";") if ref.startswith("storage:")]
  storage,=[n for n in doc.iter("ModelStorage") if n.get("id")==storage_id]
  root=PurePosixPath(member).parent
  if str(root/storage.get("fileName")) in prior.namelist():return
  relative="Data/BundlePaths.vtp";storage.set("fileName",relative);storage.set("coordinateSystem","RAS")
  storage.set("defaultWriteFileExtension","vtp")
  with zipfile.ZipFile(replacement,"x",compression=zipfile.ZIP_DEFLATED) as updated:
   for entry in prior.infolist():
    data=ET.tostring(doc,encoding="utf-8",xml_declaration=True) if entry.filename==member else prior.read(entry)
    updated.writestr(entry,data)
   updated.write(vtp,str(root/relative))
 replacement.replace(scene)
def export_from_array(workspace,labels,methods):
 w=Path(workspace);out=w/"output"
 if not out.is_dir() or any(out.iterdir()):raise ValueError("Dedicated output directory must exist and be empty")
 if not isinstance(methods,list) or not methods or any(not isinstance(m,str) or not m.strip() for m in methods):
  raise ValueError("Provide a nonempty list of truthful method statements")
 labels=np.asarray(labels);n=check_labels(labels);cache(w/"work/native_save")
 slicer.mrmlScene.Clear(0)
 if not slicer.util.loadScene(str(w/"input/starter_scene.mrb")):raise OSError("Cannot reopen the legal starter")
 raw=slicer.util.getNode(RAW_NAME);grid(raw);gray=slicer.util.arrayFromVolume(raw)
 fibers,pairs,rows,pair_rows,qc=derive(labels,gray)
 segmentation=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode",FINAL_NAME)
 segmentation.CreateDefaultDisplayNodes();segmentation.SetReferenceImageGeometryParameterFromVolumeNode(raw);tag(segmentation)
 for fid in range(1,n+1):
  name=segment_name(fid);hue=(fid*.61803398875)%1
  import colorsys
  sid=segmentation.GetSegmentation().AddEmptySegment(name,name,colorsys.hsv_to_rgb(hue,.75,1.))
  slicer.util.updateSegmentBinaryLabelmapFromArray((labels==fid).astype(np.uint8),segmentation,sid,raw)
 mesh=polydata(fibers);model=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLModelNode",MODEL_NAME)
 model.SetAndObservePolyData(mesh);model.CreateDefaultDisplayNodes();model.GetDisplayNode().SetColor(.9,.75,.25);tag(model)
 model.AddDefaultStorageNode()
 storage=model.GetStorageNode()
 if hasattr(storage,"SetCoordinateSystemToRAS"):storage.SetCoordinateSystemToRAS()
 table(TABLES[0],MEASUREMENTS,rows);table(TABLES[1],RELATIONS,pair_rows)
 slicer.util.setSliceViewerLayers(background=raw)
 writer=vtk.vtkXMLPolyDataWriter();writer.SetFileName(str(out/"bundle_paths.vtp"));writer.SetInputData(mesh)
 writer.SetDataModeToAppended()
 if writer.Write()!=1 or writer.GetErrorCode():raise OSError("VTP export failed")
 if not slicer.util.saveNode(segmentation,str(out/"final.seg.nrrd")):raise OSError("Segmentation export failed")
 write_labels_nii(out/"final_labels.nii.gz",labels)
 write_csv(out/"measurements.csv",MEASUREMENTS,rows);write_csv(out/"fiber_relations.csv",RELATIONS,pair_rows)
 write_json(out/"qc_report.json",qc)
 write_json(out/"provenance.json",{"schema_version":1,"task_id":TASK_ID,"revision":REVISION,"case":CASE,
  "software":{"name":"3D Slicer","version":str(slicer.app.applicationVersion),"revision":str(slicer.app.repositoryRevision),
  "python":".".join(map(str,sys.version_info[:3])),"os":__import__("platform").system(),"architecture":__import__("platform").machine(),
  "numpy":np.__version__,"scipy":__import__("scipy").__version__,"scikit_image":__import__("skimage").__version__},
  "input_sha256":{name:sha256(w/"input"/name) for name in INPUT_FILES},
  "methods":methods,"coordinate_convention":CONVENTION,"resampling":"none"})
 if not slicer.util.saveScene(str(out/"scene.mrb")):raise OSError("Scene export failed")
 if not any(f["evaluable_path"] for f in fibers):embed_empty_model(out/"scene.mrb",out/"bundle_paths.vtp",w/"work")
 if not all((out/name).is_file() and (out/name).stat().st_size for name in FINAL_FILES):raise OSError("Incomplete export")
 return qc
