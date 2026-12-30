"""Stock Slicer writer for candidate-supplied instance labels."""
import os
import struct
import sys
import tempfile
from pathlib import Path
import numpy as np
import slicer
import vtk
from census_core import (TASK_ID,REVISION,DATASET,CROP,INPUT_FILES,AFFINE_MM,AFFINE_TOL_MM,SHAPE,CONVENTION,
    VOLUME_NAME,TEMPLATE_NAME,FINAL_NAME,TABLE_NAME,CENSUS_NAME,MEAS_HEADER,CENSUS_HEADER,COLORS,
    codes,segment_name,class_id,stats,write_csv,write_json,write_labels_nii,sha256)

def tag(node):
    for k,v in (("TaskID",TASK_ID),("TaskRevision",REVISION),("BenchmarkCase",CROP)):
        node.SetAttribute(k,v)

def grid(node):
    m=vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(m)
    if node.GetTransformNodeID() or node.GetImageData().GetDimensions()!=SHAPE[::-1] or not np.allclose(
            slicer.util.arrayFromVTKMatrix(m),AFFINE_MM,rtol=0,atol=AFFINE_TOL_MM):
        raise ValueError("Volume is outside the native crop lattice")

def segmentation(name,volume):
    node=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode",name)
    node.CreateDefaultDisplayNodes()
    node.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    tag(node)
    return node

def put_segment(seg,volume,code,mask):
    name=segment_name(code)
    sid=seg.GetSegmentation().AddEmptySegment(name,name,COLORS[class_id(code)])
    slicer.util.updateSegmentBinaryLabelmapFromArray(mask,seg,sid,volume)
    return sid

def table(name,header,rows):
    node=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLTableNode",name)
    for i,k in enumerate(header):
        col=vtk.vtkStringArray()
        col.SetName(k)
        for row in rows: col.InsertNextValue(str(row[i]))
        node.AddColumn(col)
    tag(node)
    return node

def export_from_array(workspace,labels,methods):
    """Create the seven files from the solver's own native-grid integer labels."""
    w=Path(workspace)
    source=w/"input"
    output=w/"output"
    if not output.is_dir(): raise ValueError("Missing workspace/output")
    if not isinstance(methods,list) or not methods or any(not isinstance(x,str) or not x.strip() for x in methods):
        raise ValueError("Describe the actual methods as a nonempty list of strings")
    ids,_=codes(labels)
    temporary=w/"work"/"t"
    temporary.mkdir(exist_ok=True,parents=True)
    for key in ("TEMP","TMP","TMPDIR"): os.environ[key]=str(temporary)
    tempfile.tempdir=str(temporary)
    slicer.app.temporaryPath=str(temporary)
    slicer.app.applicationLogic().SetTemporaryPath(str(temporary))
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
    slicer.mrmlScene.Clear(0)
    if not slicer.util.loadScene(str(source/"starter_scene.mrb")):
        raise OSError("The legal starter could not be reopened")
    vol=slicer.util.getNode(VOLUME_NAME)
    grid(vol)
    raw=slicer.util.arrayFromVolume(vol)
    rows,objects,qc=stats(labels,raw)
    seg=segmentation(FINAL_NAME,vol)
    for code in ids: put_segment(seg,vol,int(code),(labels==code).astype(np.uint8))
    slicer.util.setSliceViewerLayers(background=vol,label=None)
    table(TABLE_NAME,MEAS_HEADER,rows)
    table(CENSUS_NAME,CENSUS_HEADER,objects)
    if not slicer.util.saveNode(seg,str(output/"final.seg.nrrd")):
        raise OSError("The editable segmentation could not be saved")
    write_labels_nii(output/"final_labels.nii.gz",labels)
    write_csv(output/"measurements.csv",MEAS_HEADER,rows)
    write_csv(output/"instance_census.csv",CENSUS_HEADER,objects)
    write_json(output/"qc_report.json",qc)
    write_json(output/"provenance.json",{"schema_version":1,"task_id":TASK_ID,"revision":REVISION,
        "dataset":DATASET,"crop":CROP,"software":{"name":"3D Slicer","version":str(slicer.app.applicationVersion),
        "revision":str(slicer.app.repositoryRevision),"python":".".join(map(str,sys.version_info[:3])),
        "os":"Linux","architecture":"x86_64"},
        "input_sha256":{f:sha256(source/f) for f in INPUT_FILES},"methods":methods,
        "resampling":"none","coordinate_convention":CONVENTION})
    if not slicer.util.saveScene(str(output/"scene.mrb")):
        raise OSError("Could not save the self-contained scene")
    return qc
