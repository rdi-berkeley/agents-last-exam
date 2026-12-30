"""Public native exchange definitions and observed lumen-access geometry."""
import csv,gzip,hashlib,json,struct
from pathlib import Path
import numpy as np
from scipy import ndimage
from access_geometry import analyze
TASK_ID="VEM-SEG-032"
REVISION="v1"
CASE="jrc_cos7-1b/crop255/window03"
TITLE="VolumeElectronMicroscopy_MitochondrialCompartments_FIBSEM_LumenAccessReconstruction"
SHAPE=(400,400,400)
PITCH_NM=2.
PITCH_MM=2e-6
ORIGIN_MM=np.array([.03187,.006476,.000832])
AFFINE=np.diag([PITCH_MM,PITCH_MM,PITCH_MM,1.])
AFFINE[:3,3]=ORIGIN_MM
VOXEL_ML=float(abs(np.linalg.det(AFFINE[:3,:3])))/1000.
TOL_MM=1e-8
CONVENTION="Microscope X/Y/Z to positive R/A/S, original coordinates in mm; no clinical anatomical orientation claim."
RAW_NAME="crop255 Native FIBSEM"
PARENT_NAME="MitochondrialDomain"
START_NAME="StartingTemplate"
SEGMENTS=("MitoMembrane","MitoLumen","RibosomalFoci")
COLORS=((.25,.75,.95),(.85,.65,.25),(.9,.3,.65))
FINAL_NAME="MitochondrialCompartments"
ACCESS_NAME="ObservedLumenAccessNm"
TABLES=("Measurements","AccessComponents")
IDENTITY={"TaskID":TASK_ID,"TaskRevision":REVISION,"BenchmarkCase":CASE}
INPUT_FILES=("em_crop.nrrd","mitochondria_domain.nrrd","starter_scene.mrb","source_provenance.json")
FINAL_FILES=("scene.mrb","final.seg.nrrd","final_labels.nii.gz","measurements.csv","qc_report.json","provenance.json",
             "lumen_access.nii.gz","access_components.csv")
MEASUREMENTS=("label_id","segment_name","voxel_count","volume_ml","mean_source_uint8","components_6")
COMPONENTS=("lumen_component_id","voxel_count","touches_crop_face","seed_voxels","focus_ids","observed_reachable",
 "mean_access_nm","p50_access_nm","p95_access_nm","max_access_nm","mean_lattice_detour","p95_lattice_detour")

def sha256(path):
 with Path(path).open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()
def load_json(path):
 def pairs(items):
  result={}
  for k,v in items:
   if k in result:raise ValueError("Duplicate JSON key "+k)
   result[k]=v
  return result
 def invalid(v):raise ValueError("Nonfinite JSON token "+v)
 return json.loads(Path(path).read_text(encoding="utf-8"),object_pairs_hook=pairs,parse_constant=invalid)
def write_json(path,obj):
 Path(path).write_text(json.dumps(obj,indent=2,allow_nan=False)+"\n",encoding="utf-8")
def write_csv(path,header,rows):
 with Path(path).open("w",encoding="utf-8",newline="") as stream:
  writer=csv.writer(stream,lineterminator="\n");writer.writerow(header);writer.writerows(rows)
def read_csv(path,header):
 with Path(path).open(encoding="utf-8",newline="") as stream:rows=list(csv.reader(stream))
 if not rows or tuple(rows[0])!=header or any(len(row)!=len(header) for row in rows[1:]):raise ValueError("Invalid CSV schema")
 return rows[1:]

def check_labels(labels,allow_empty=True):
 if labels.shape!=SHAPE or labels.dtype.kind not in "iu" or int(labels.min())<0 or int(labels.max())>3:
  raise ValueError("Expected native integer codes0..3")
 if not allow_empty and not np.any(labels):raise ValueError("Entire target is empty")
 return [int((labels==i).sum()) for i in (1,2,3)]

def finite(value):return float(value) if value is not None and np.isfinite(value) else None
def number(value):
 value=finite(value)
 return "" if value is None else format(value,".17g")

def derive(labels,gray):
 check_labels(labels)
 if gray.shape!=SHAPE or gray.dtype!=np.uint8:raise ValueError("Wrong original stored channel")
 access,detour,foci,components,stats=analyze(labels)
 rows=[]
 for i,name in enumerate(SEGMENTS,1):
  m=labels==i;n=int(m.sum());cc=int(ndimage.label(m,structure=ndimage.generate_binary_structure(3,1))[1])
  rows.append([i,name,n,number(n*VOXEL_ML),number(float(gray[m].mean()) if n else None),cc])
 audit=[]
 for comp in components:
  audit.append([comp[k] if k in ("lumen_component_id","voxel_count","touches_crop_face","seed_voxels","observed_reachable")
   else ";".join(map(str,comp[k])) if k=="focus_ids" else number(comp[k]) for k in COMPONENTS])
 qc={"schema_version":1,"task_id":TASK_ID,"revision":REVISION,"case":CASE,"shape_xyz":list(SHAPE[::-1]),
  "ras_from_ijk_mm":AFFINE.tolist(),"pitch_nm":PITCH_NM,"label_counts":{name:row[2] for name,row in zip(SEGMENTS,rows)},
  "focus_diagnostics":foci,"access_statistics":stats,"audited_lumen_components":len(components),
  "subthreshold_lumen_components":stats["lumen_components"]-len(components),"distance_sentinels":{"outside_lumen":-2,"unreachable_lumen":-1},
  "geometry_scope":"Six-neighbor observed image window only; not biological transport or outside-window disconnection."}
 return access,detour,foci,rows,audit,qc

def write_nii(path,array,kind="labels"):
 if kind=="labels":check_labels(array);dtype="<u2";code=512;bits=16
 elif kind=="access":
  if array.shape!=SHAPE or not np.all(np.isfinite(array)):raise ValueError("Invalid access field")
  dtype="<f4";code=16;bits=32
 else:raise ValueError(kind)
 head=bytearray(352)
 struct.pack_into("<i",head,0,348)
 struct.pack_into("<8h",head,40,3,*SHAPE[::-1],1,1,1,1)
 struct.pack_into("<2h",head,70,code,bits)
 struct.pack_into("<8f",head,76,1,PITCH_MM,PITCH_MM,PITCH_MM,0,0,0,0)
 struct.pack_into("<3f",head,108,352,1,0)
 head[123]=2;struct.pack_into("<2h",head,252,1,1)
 struct.pack_into("<3f",head,268,*ORIGIN_MM);struct.pack_into("<12f",head,280,*AFFINE[:3].ravel())
 head[344:348]=b"n+1\0"
 with Path(path).open("wb") as stream:
  with gzip.GzipFile(fileobj=stream,mode="wb",mtime=0,filename="",compresslevel=4) as z:
   z.write(head);z.write(np.ascontiguousarray(array,dtype=dtype))

def read_nii(path,kind="labels"):
 dtype=np.dtype("<u2" if kind=="labels" else "<f4");code,bits=(512,16) if kind=="labels" else (16,32)
 length=352+dtype.itemsize*int(np.prod(SHAPE))
 with gzip.open(path,"rb") as z:data=z.read(length+1)
 if len(data)!=length or struct.unpack_from("<i",data)[0]!=348 or data[344:348]!=b"n+1\0":raise ValueError("Wrong NIfTI payload")
 if struct.unpack_from("<8h",data,40)!=(3,*SHAPE[::-1],1,1,1,1) or struct.unpack_from("<2h",data,70)!=(code,bits) or data[123]!=2:raise ValueError("Wrong native grid/datatype/mm units")
 if data[348:352]!=bytes(4) or struct.unpack_from("<4f",data,92)!=(0.,0.,0.,0.):raise ValueError("No extensions or unused-pixdim values")
 if struct.unpack_from("<3f",data,108) not in ((352.,1.,0.),(352.,0.,0.)) or struct.unpack_from("<2h",data,252)!=(1,1):raise ValueError("Wrong scaling or forms")
 for stored,expected in ((struct.unpack_from("<4f",data,76),(1.,PITCH_MM,PITCH_MM,PITCH_MM)),
  (struct.unpack_from("<6f",data,256),(0.,0.,0.,*ORIGIN_MM)),(struct.unpack_from("<12f",data,280),AFFINE[:3].ravel())):
  if not np.allclose(stored,expected,atol=TOL_MM,rtol=0):raise ValueError("Wrong native affine")
 array=np.frombuffer(data,dtype=dtype,offset=352).reshape(SHAPE)
 if kind=="labels":check_labels(array)
 elif not np.all(np.isfinite(array)):raise ValueError("Access field must contain finite float32 values")
 return array
