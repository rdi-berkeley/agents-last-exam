"""Public geometry and reproducible census for VEM-SEG-027 v4."""
import csv
import gzip
import hashlib
import io
import json
import struct
from itertools import combinations
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

TASK_ID="VEM-SEG-027"
REVISION="v4"
TITLE="VolumeElectronMicroscopy_EndolysosomalSystem_FIBSEM_CompartmentIdentityAudit"
DATASET="jrc_cos7-1a"
CROP="crop234"
VOXEL_NM=2
SHAPE=(400,400,400)
AFFINE_MM=np.diag([2e-6,2e-6,2e-6,1.])
AFFINE_TOL_MM=2e-10
VOXEL_UM3=.002**3
CLASSES={1:"Endosome",2:"Lysosome",3:"Vesicle"}
COLORS={1:(.96,.24,.37),2:(1.,.68,.10),3:(.16,.84,.98)}
VOLUME_NAME="Cell FIB-SEM"
TEMPLATE_NAME="StartingTemplate"
FINAL_NAME="EndolysosomalInstances"
TABLE_NAME="Measurements"
CENSUS_NAME="InstanceCensus"
FINAL_FILES=("scene.mrb","final.seg.nrrd","final_labels.nii.gz","measurements.csv","instance_census.csv","qc_report.json","provenance.json")
INPUT_FILES=("em_crop.nrrd","starter_scene.mrb")
MEAS_HEADER=("class_id","class_name","voxel_count","volume_um3","volume_ml","mean_stored_intensity","complete_instances","censored_instances")
CENSUS_HEADER=("label_value","segment_name","class_id","class_name","voxel_count","volume_um3","centroid_x_nm","centroid_y_nm","centroid_z_nm","components_26","boundary_faces","status")
QC_FIELDS=("schema_version","task_id","revision","dataset","crop","shape_xyz","spacing_nm_xyz","class_counts","closest_other_class")
FACE=ndimage.generate_binary_structure(3,1)
CONNECTED26=np.ones((3,3,3),dtype=bool)
CONVENTION="local RAS mm; source XYZ axes; first voxel center at origin"

def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()

def write_json(path,data):
    path.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n",encoding="utf-8")

def load_json(path):
    def pairs(fields):
        result={}
        for k,v in fields:
            if k in result: raise ValueError(f"Duplicate key: {k}")
            result[k]=v
        return result
    def reject(token): raise ValueError(f"Invalid number: {token}")
    return json.loads(path.read_text(encoding="utf-8"),object_pairs_hook=pairs,parse_constant=reject)

def write_csv(path,header,rows):
    with path.open("w",encoding="utf-8",newline="") as out:
        writer=csv.writer(out,lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)

def class_id(code):
    return int(code)//1000

def segment_name(code):
    return f"{CLASSES[class_id(code)]}_{int(code)%1000:03d}"

def codes(labels):
    if labels.shape!=SHAPE or not np.issubdtype(labels.dtype,np.integer) or labels.min()<0 or labels.max()>3999:
        raise ValueError("Expected native shape and integer codes 0, 1001–1999, 2001–2999 or 3001–3999")
    counts=np.bincount(labels.ravel().astype(np.int32,copy=False),minlength=4000)
    if counts[1:1001].sum() or counts[2000] or counts[3000] or not counts[1001:].sum():
        raise ValueError("Illegal label(s) or no submitted objects")
    ids=np.flatnonzero(counts[1001:])+1001
    return ids,counts[ids]

def mask_objects(labels, ids):
    bounds=ndimage.find_objects(labels)
    for code in ids:
        box=bounds[code-1]
        yield int(code),box,labels[box]==code

def face_names(box):
    return tuple(name+sign for i,name in [(2,"X"),(1,"Y"),(0,"Z")]
                 for flag,sign in [(box[i].start==0,"-"),(box[i].stop==SHAPE[i],"+")] if flag)

def group_surfaces(labels):
    ids,_=codes(labels)
    groups={}
    for code,box,mask in mask_objects(labels,ids):
        start=np.array([s.start for s in box])
        surface=np.argwhere(mask & ~ndimage.binary_erosion(mask,structure=FACE))+start
        groups[code]=surface
    return groups

def close_pairs(surfaces):
    """Only distances within 40 nm are needed by the census and comparison."""
    pairs={}
    bounds={n:(p.min(0),p.max(0)) for n,p in surfaces.items()}
    trees={}
    for a,b in combinations(surfaces,2):
        if class_id(a)==class_id(b): continue
        low,high=bounds[a]
        lob,hib=bounds[b]
        if np.linalg.norm(np.maximum(np.maximum(low-hib,lob-high),0))>20: continue
        if b not in trees: trees[b]=cKDTree(surfaces[b])
        dst,_=trees[b].query(surfaces[a],distance_upper_bound=20.00001)
        distance=float(dst.min())*VOXEL_NM
        if distance<=40: pairs[(a,b)]=distance
    return pairs

def stats(labels,raw):
    ids,counts=codes(labels)
    groups={c:{"complete":0,"censored":0,"voxels":0,"sum":0} for c in CLASSES}
    objects=[]
    for (code,box,mask),count in zip(mask_objects(labels,ids),counts):
        count=int(count)
        c=class_id(code)
        group=groups[c]
        faces=face_names(box)
        status="censored" if faces else "complete"
        group[status]+=1
        group["voxels"]+=count
        group["sum"]+=int(raw[box][mask].sum(dtype=np.uint64))
        xyz=[(float(v)+part.start)*VOXEL_NM for v,part in zip(ndimage.center_of_mass(mask),box)][::-1]
        objects.append([code,segment_name(code),c,CLASSES[c],count,f"{count*VOXEL_UM3:.12f}",
            *(f"{v:.6f}" for v in xyz), ndimage.label(mask,structure=CONNECTED26)[1],"|".join(faces),status])
    measurements=[]
    for c,g in groups.items():
        n=g["voxels"]
        measurements.append([c,CLASSES[c],n,f"{n*VOXEL_UM3:.12f}",f"{n*(2e-6)**3/1000:.16e}",
            f"{g['sum']/n:.6f}" if n else "",g["complete"],g["censored"]])
    near=close_pairs(group_surfaces(labels))
    pair=min(near,key=lambda key:(near[key],*key)) if near else None
    qc={"schema_version":1,"task_id":TASK_ID,"revision":REVISION,"dataset":DATASET,"crop":CROP,
        "shape_xyz":list(SHAPE[::-1]),"spacing_nm_xyz":[VOXEL_NM]*3,
        "class_counts":[{"class_id":c,"complete":g["complete"],"censored":g["censored"]} for c,g in groups.items()],
        "closest_other_class":{"label_a":pair[0],"label_b":pair[1],"distance_nm":round(near[pair],6)} if pair else None}
    return measurements,objects,qc

def write_scalar_nrrd(path, array):
    shape = " ".join(map(str, array.shape[::-1]))
    header = f"""NRRD0005
type: unsigned char
dimension: 3
space: right-anterior-superior
sizes: {shape}
space directions: (0.000002,0,0) (0,0.000002,0) (0,0,0.000002)
kinds: domain domain domain
encoding: gzip
space units: "mm" "mm" "mm"
space origin: (0,0,0)

"""
    path.write_bytes(header.encode("ascii") + gzip.compress(array.tobytes(), compresslevel=4, mtime=0))


def write_labels_nii(path, labels):
    header = bytearray(352)
    struct.pack_into("<i", header, 0, 348)
    struct.pack_into("<8h", header, 40, 3, *labels.shape[::-1], 1, 1, 1, 1)
    struct.pack_into("<2h", header, 70, 512, 16)
    spacing = VOXEL_NM / 1e6
    struct.pack_into("<8f", header, 76, 1, spacing, spacing, spacing, 0, 0, 0, 0)
    struct.pack_into("<3f", header, 108, 352, 1, 0)
    header[123] = 2
    struct.pack_into("<2h", header, 252, 1, 1)
    struct.pack_into("<12f", header, 280, *AFFINE_MM[:3].ravel())
    header[344:348] = b"n+1\0"
    path.write_bytes(gzip.compress(bytes(header) + labels.astype("<u2", copy=False).tobytes(), compresslevel=4, mtime=0))


def read_labels_nii(path, shape):
    max_bytes = 1048576 + 2 * int(np.prod(shape))
    with gzip.open(path, "rb") as stream:
        data = stream.read(max_bytes + 1)
    assert len(data) <= max_bytes, "Uncompressed volume exceeds legal bounds"
    assert struct.unpack_from("<i", data)[0] == 348 and data[344:348] == b"n+1\0", "Expected little-endian NIfTI-1"
    ndim, x, y, z, *_ = struct.unpack_from("<8h", data, 40)
    assert ndim == 3 and (z, y, x) == tuple(shape), "Wrong native shape"
    assert struct.unpack_from("<2h", data, 70) == (512, 16), "Expected uint16"
    assert data[123] & 7 == 2, "Expected millimeters"
    offset, slope, intercept = struct.unpack_from("<3f", data, 108)
    assert offset >= 352 and offset == int(offset) and slope in (0, 1) and intercept == 0, "Invalid scaling or offset"
    assert len(data) == int(offset) + 2 * int(np.prod(shape)), "Incorrect payload length"
    assert all(v > 0 for v in struct.unpack_from("<2h", data, 252)), "Enable both qform and sform"
    sform = np.array(struct.unpack_from("<12f", data, 280)).reshape(3, 4)
    assert np.allclose(sform, AFFINE_MM[:3], atol=AFFINE_TOL_MM, rtol=0), "Wrong sform"
    assert np.allclose(struct.unpack_from("<4f", data, 76), [1, *([2e-6] * 3)],
                       atol=AFFINE_TOL_MM, rtol=0), "Wrong qform spacing"
    assert np.allclose(struct.unpack_from("<6f", data, 256), np.zeros(6),
                       atol=AFFINE_TOL_MM, rtol=0), "Wrong qform rotation/offset"
    return np.frombuffer(data, dtype="<u2", offset=int(offset)).reshape(tuple(shape))
