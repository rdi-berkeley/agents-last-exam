"""Public native grid, file schemas and recomputable observed-fiber quantities."""
import csv,gzip,hashlib,json,struct,zlib
from pathlib import Path
import numpy as np
from scipy import ndimage
from vif_geometry import analyze
TASK_ID="VEM-SEG-031"
REVISION="v1"
CASE="jrc_cos7-1a/crop247/window03"
TITLE="VolumeElectronMicroscopy_Vimentin_FIBSEM_BundleCoherenceAudit"
SHAPE=(320,320,320)
PITCH_NM=2.
PITCH_MM=2e-6
ORIGIN_MM=np.array([.010684,.005584,.002128])
AFFINE=np.diag([PITCH_MM,PITCH_MM,PITCH_MM,1.])
AFFINE[:3,3]=ORIGIN_MM
VOXEL_ML=float(abs(np.linalg.det(AFFINE[:3,:3])))/1000.
TOL_MM=1e-8
PATH_TOL_MM=1e-10
CONVENTION="Microscope X/Y/Z to positive R/A/S, original coordinates in mm; no clinical anatomical orientation claim."
RAW_NAME="crop247 Native FIBSEM"
START_NAME="StartingTemplate"
START_SEGMENT="VimentinCandidates"
FINAL_NAME="ObservedVIFs"
MODEL_NAME="BundlePaths"
TABLES=("Measurements","FiberRelations")
IDENTITY={"TaskID":TASK_ID,"TaskRevision":REVISION,"BenchmarkCase":CASE}
INPUT_FILES=("em_crop.nrrd","starter_scene.mrb","source_provenance.json")
FINAL_FILES=("scene.mrb","final.seg.nrrd","final_labels.nii.gz","measurements.csv","fiber_relations.csv",
             "bundle_paths.vtp","qc_report.json","provenance.json")
MEASUREMENTS=("fiber_id","segment_name","voxel_count","volume_ml","mean_source_uint8","path_length_nm","censored",
 "valid_samples","mean_nearest_observed_nm","mean_nearest_acute_angle_deg","mean_local_nematic_order",
 "cooriented_length_fraction","bundle_id","bundle_size")
RELATIONS=("fiber_a","fiber_b","near_support_nm","parallel_support_nm","crossing_support_nm","relation")
POINT_FIELDS=("fiber_id","arc_length_nm","support_weight_nm","tangent_ras","margin_nm","valid_neighborhood",
 "nearest_other_id","nearest_distance_nm","nearest_acute_angle_deg","neighbor_count","parallel_neighbor_count",
 "local_nematic_order","bundle_id","bundle_size")
CELL_FIELDS=("fiber_id","observed_length_nm","censored","bundle_id","bundle_size")
FIELD_VALUES={"coordinate_system":"RAS mm","task_id":TASK_ID,"revision":REVISION,"case":CASE,"SPACE":"RAS"}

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
def segment_name(fid):return f"Fiber{fid:04d}"
def check_labels(labels,allow_empty=False):
 if labels.shape!=SHAPE or labels.dtype.kind not in "iu" or int(labels.min())<0:raise ValueError("Wrong native integer grid")
 ids=np.unique(labels);ids=ids[ids>0]
 if not len(ids):
  if allow_empty:return 0
  raise ValueError("Entire target is empty")
 if len(ids)>256 or not np.array_equal(ids,np.arange(1,len(ids)+1)):raise ValueError("Expected consecutive IDs 1..N, N<=256")
 boxes=ndimage.find_objects(labels)
 for fid,box in enumerate(boxes,1):
  m=labels[box]==fid
  if int(m.sum())<125 or max(v.stop-v.start-1 for v in box)*PITCH_NM<80:raise ValueError("Ineligible observed portion")
  if ndimage.label(m,structure=np.ones((3,3,3),bool))[1]!=1:raise ValueError("A fiber ID has disjoint observed portions")
 return len(ids)
def finite(value):
 return float(value) if value is not None and np.isfinite(value) else None
def number(value):
 value=finite(value)
 return "" if value is None else format(value,".17g")
def weighted(values,weights,use):
 values=np.asarray(values);weights=np.asarray(weights)
 chosen=np.asarray(use)&np.isfinite(values)
 denominator=float(weights[chosen].sum())
 return float(np.dot(values[chosen],weights[chosen])/denominator) if denominator else None

def derive(labels,gray):
 n=check_labels(labels)
 if gray.shape!=SHAPE or gray.dtype!=np.uint8:raise ValueError("Wrong native original channel")
 fibers,pairs=analyze(labels)
 rows=[]
 for f in fibers:
  fid=f["fiber_id"]
  length=f.get("length_nm")
  if f["evaluable_path"]:
   valid=f["valid_neighborhood"];w=f["sample_weight_nm"]
   has_neighbor=valid&(f["nearest_other_id"]>0)
   mean_gap=weighted(f["nearest_distance_nm"],w,has_neighbor)
   mean_angle=weighted(f["nearest_acute_angle_deg"],w,has_neighbor)
   mean_order=weighted(f["nematic_order"],w,valid)
   denominator=float(w[valid].sum())
   fraction=float(w[valid&(f["parallel_neighbor_count"]>0)].sum()/denominator) if denominator else None
   valid_count=int(valid.sum())
  else:
   mean_gap=mean_angle=mean_order=fraction=None;valid_count=0
  mask=labels==fid
  voxels=int(mask.sum())
  # A path failure does not remove the editable mask or invent a neighborhood value.
  censored=bool(f.get("censored",any(np.any(np.take(mask,i,axis=a)) for a in range(3) for i in (0,SHAPE[a]-1))))
  rows.append([fid,segment_name(fid),voxels,number(voxels*VOXEL_ML),number(float(gray[mask].mean())),
               number(length),int(censored),valid_count,number(mean_gap),number(mean_angle),number(mean_order),
               number(fraction),f["bundle_id"],f["bundle_size"]])
 pairs_rows=[[p[k] if k in ("fiber_a","fiber_b","relation") else number(p[k]) for k in RELATIONS] for p in pairs]
 groups={}
 for f in fibers:groups.setdefault(f["bundle_id"],[]).append(f["fiber_id"])
 qc={"schema_version":1,"task_id":TASK_ID,"revision":REVISION,"case":CASE,"shape_xyz":list(SHAPE[::-1]),
     "ras_from_ijk_mm":AFFINE.tolist(),"pitch_nm":PITCH_NM,"fiber_ids":list(range(1,n+1)),
     "foreground_voxels":int(np.count_nonzero(labels)),
     "path_diagnostics":[{"fiber_id":f["fiber_id"],**f["qc"],"evaluable_path":f["evaluable_path"]} for f in fibers],
     "failed_path_fiber_ids":[f["fiber_id"] for f in fibers if not f["evaluable_path"]],
     "valid_neighborhood_samples":sum(int(f["valid_neighborhood"].sum()) for f in fibers if f["evaluable_path"]),
     "undefined_nearest_samples":sum(int(np.count_nonzero(f["nearest_other_id"]==0)) for f in fibers if f["evaluable_path"]),
     "relation_counts":{k:sum(p["relation"]==k for p in pairs) for k in ("coaligned","crossing","near_oblique","separated")},
     "bundle_groups":[{"bundle_id":int(k),"fiber_ids":v,"multi_fiber":len(v)>1} for k,v in sorted(groups.items())],
     "cooriented_length_fraction":None}
 valid_total=sum(float(f["sample_weight_nm"][f["valid_neighborhood"]].sum()) for f in fibers if f["evaluable_path"])
 aligned_total=sum(float(f["sample_weight_nm"][f["valid_neighborhood"]&(f["parallel_neighbor_count"]>0)].sum())
                   for f in fibers if f["evaluable_path"])
 qc["cooriented_length_fraction"]=aligned_total/valid_total if valid_total else None
 return fibers,pairs,rows,pairs_rows,qc

def model_arrays(fibers):
 points=[];offsets=[0];cell={k:[] for k in CELL_FIELDS};point={k:[] for k in POINT_FIELDS}
 for f in fibers:
  if not f["evaluable_path"]:continue
  n=len(f["arc_nm"]);fid=f["fiber_id"]
  points.append(ORIGIN_MM+f["path_nm_zyx"][:,::-1]*1e-6)
  offsets.append(offsets[-1]+n)
  fields={"fiber_id":np.full(n,fid,np.int32),"arc_length_nm":f["arc_nm"],"support_weight_nm":f["sample_weight_nm"],
    "tangent_ras":f["tangent_zyx"][:,::-1],"margin_nm":f["margin_nm"],"valid_neighborhood":f["valid_neighborhood"].astype(np.uint8),
    "nearest_other_id":f["nearest_other_id"].astype(np.int32),"nearest_distance_nm":f["nearest_distance_nm"],
    "nearest_acute_angle_deg":f["nearest_acute_angle_deg"],"neighbor_count":f["neighbor_count"].astype(np.int32),
    "parallel_neighbor_count":f["parallel_neighbor_count"].astype(np.int32),"local_nematic_order":f["nematic_order"],
    "bundle_id":np.full(n,f["bundle_id"],np.int32),"bundle_size":np.full(n,f["bundle_size"],np.int32)}
  for k in point:point[k].append(np.ascontiguousarray(fields[k]))
  for k,val in (("fiber_id",fid),("observed_length_nm",f["length_nm"]),("censored",int(f["censored"])),
                ("bundle_id",f["bundle_id"]),("bundle_size",f["bundle_size"])):cell[k].append(val)
 merged={}
 for k,v in point.items():
  shape=(0,3) if k=="tangent_ras" else (0,)
  integer=k in ("fiber_id","nearest_other_id","neighbor_count","parallel_neighbor_count","bundle_id","bundle_size","valid_neighborhood")
  dtype=np.uint8 if k=="valid_neighborhood" else np.int32 if integer else np.float64
  merged[k]=np.concatenate(v).astype(dtype,copy=False) if v else np.empty(shape,dtype=dtype)
 cells={k:np.asarray(v,dtype=np.float64 if k=="observed_length_nm" else np.uint8 if k=="censored" else np.int32) for k,v in cell.items()}
 return (np.concatenate(points).astype(np.float64) if points else np.empty((0,3),float),
         np.asarray(offsets,np.int64),merged,cells)

def write_labels_nii(path,labels):
 check_labels(labels)
 head=bytearray(352)
 struct.pack_into("<i",head,0,348)
 struct.pack_into("<8h",head,40,3,*SHAPE[::-1],1,1,1,1)
 struct.pack_into("<2h",head,70,512,16)
 struct.pack_into("<8f",head,76,1,PITCH_MM,PITCH_MM,PITCH_MM,0,0,0,0)
 struct.pack_into("<3f",head,108,352,1,0)
 head[123]=2
 struct.pack_into("<2h",head,252,1,1)
 struct.pack_into("<3f",head,268,*ORIGIN_MM)
 struct.pack_into("<12f",head,280,*AFFINE[:3].ravel())
 head[344:348]=b"n+1\0"
 with Path(path).open("wb") as stream:
  with gzip.GzipFile(fileobj=stream,mode="wb",mtime=0,filename="",compresslevel=4) as z:
   z.write(head);z.write(np.ascontiguousarray(labels,dtype="<u2"))
def read_labels_nii(path):
 length=352+2*int(np.prod(SHAPE))
 try:
  with gzip.open(path,"rb") as stream:data=stream.read(length+1)
 except (gzip.BadGzipFile,EOFError,zlib.error) as error:
  raise ValueError(f"Corrupt NIfTI gzip content ({type(error).__name__}): {error}") from error
 if len(data)!=length or struct.unpack_from("<i",data)[0]!=348 or data[344:348]!=b"n+1\0":raise ValueError("Wrong NIfTI-1 payload")
 if struct.unpack_from("<8h",data,40)!=(3,*SHAPE[::-1],1,1,1,1) or struct.unpack_from("<2h",data,70)!=(512,16) or data[123]!=2:
  raise ValueError("Wrong grid, datatype or mm units")
 if data[348:352]!=bytes(4) or struct.unpack_from("<4f",data,92)!=(0.,0.,0.,0.):raise ValueError("Extensions or unused pixel dimensions")
 if struct.unpack_from("<3f",data,108) not in ((352.,1.,0.),(352.,0.,0.)) or struct.unpack_from("<2h",data,252)!=(1,1):
  raise ValueError("Wrong scaling, offset or qform/sform codes")
 for stored,expected in ((struct.unpack_from("<4f",data,76),(1.,PITCH_MM,PITCH_MM,PITCH_MM)),
                        (struct.unpack_from("<6f",data,256),(0.,0.,0.,*ORIGIN_MM)),
                        (struct.unpack_from("<12f",data,280),AFFINE[:3].ravel())):
  if not np.allclose(stored,expected,rtol=0,atol=TOL_MM):raise ValueError("Wrong native affine or qform")
 labels=np.frombuffer(data,dtype="<u2",offset=352).reshape(SHAPE)
 check_labels(labels);return labels
