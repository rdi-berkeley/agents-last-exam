"""Deterministic observed-fiber geometry. Generic arrays only; no reference masks or statistics."""
from __future__ import annotations
from itertools import product
from pathlib import Path
import sys
import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components,dijkstra
from scipy.spatial import cKDTree
sys.path.insert(0,str(Path(__file__).resolve().parent/"offline_python"))
from skimage.morphology import skeletonize
PITCH_NM=2.0
STEP_NM=8.0
TANGENT_WINDOW_NM=24.0
NEAR_NM=36.0
PARALLEL_DEG=20.0
CROSSING_DEG=60.0
EDGE_PARALLEL_NM=48.0
EDGE_CROSSING_NM=16.0

def principal_path(mask,offset):
    """Lee thinning, 26-neighbour physical graph, longest endpoint-to-endpoint geodesic."""
    thin=skeletonize(np.pad(mask,1),method="lee")
    points=np.argwhere(thin)-1+np.asarray(offset)
    if len(points)<2:
        return None,{"status":"no_nontrivial_skeleton","skeleton_points":len(points)}
    lookup={tuple(p):i for i,p in enumerate(points)}
    rows=[];cols=[];values=[]
    for i,p in enumerate(points):
        for delta in product((-1,0,1),repeat=3):
            if delta==(0,0,0):continue
            j=lookup.get(tuple(p+delta))
            if j is not None:
                rows.append(i);cols.append(j);values.append(float(np.linalg.norm(delta)*PITCH_NM))
    g=coo_matrix((values,(rows,cols)),shape=(len(points),len(points))).tocsr()
    degree=np.diff(g.indptr)
    comps,which=connected_components(g,directed=False)
    endpoints=np.flatnonzero(degree==1)
    if len(endpoints)>=2:
        dist,pred=dijkstra(g,directed=False,indices=endpoints,return_predecessors=True)
        pairs=dist[:,endpoints]
        pairs[~np.isfinite(pairs)]=-1
        a,b=np.unravel_index(int(np.argmax(pairs)),pairs.shape)
        start=int(endpoints[a]);finish=int(endpoints[b]);previous=pred[a]
    else:
        # A closed skeleton has no distinguished biological endpoints.
        # Report the exact algorithmic branch in QC; do not infer biological polarity.
        dist=dijkstra(g,directed=False,indices=0)
        start=int(np.argmax(np.where(np.isfinite(dist),dist,-1)))
        dist,previous=dijkstra(g,directed=False,indices=start,return_predecessors=True)
        finish=int(np.argmax(np.where(np.isfinite(dist),dist,-1)))
    ids=[finish]
    while ids[-1]!=start:
        v=int(previous[ids[-1]])
        if v<0 or v in ids:return None,{"status":"no_reachable_principal_path"}
        ids.append(v)
    ids.reverse()
    path=points[ids].astype(float)*PITCH_NM
    if tuple(path[0])>tuple(path[-1]):path=path[::-1]
    return path,{"status":"path","skeleton_points":len(points),"skeleton_components":int(comps),
                 "endpoint_count":int(len(endpoints)),"degree_above_two":int((degree>2).sum()),
                 "closed_skeleton_branch":len(endpoints)<2}

def interpolate(path,s,t):
    return np.column_stack([np.interp(t,s,path[:,a]) for a in range(3)])

def fiber_paths(labels):
    labels=np.asarray(labels)
    boxes=ndimage.find_objects(labels)
    records=[]
    for fid,box in enumerate(boxes,1):
        if box is None:continue
        mask=labels[box]==fid
        offset=np.array([b.start for b in box],int)
        path,qc=principal_path(mask,offset)
        voxel_count=int(mask.sum())
        record={"fiber_id":fid,"voxel_count":voxel_count,"qc":qc}
        if path is None:
            record["evaluable_path"]=False;records.append(record);continue
        s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(path,axis=0),axis=1))]
        length=float(s[-1])
        sample_s=np.arange(0,length,STEP_NM,dtype=float)
        if not len(sample_s) or length-sample_s[-1]>1e-9:sample_s=np.r_[sample_s,length]
        xyz=interpolate(path,s,sample_s)
        before=interpolate(path,s,np.maximum(0,sample_s-TANGENT_WINDOW_NM))
        after=interpolate(path,s,np.minimum(length,sample_s+TANGENT_WINDOW_NM))
        tangent=after-before
        norm=np.linalg.norm(tangent,axis=1)
        tangent=np.divide(tangent,norm[:,None],out=np.zeros_like(tangent),where=norm[:,None]>0)
        # All computation above uses native Z,Y,X in nm; norms and acute angles are invariant.
        margin=np.minimum(xyz,np.asarray(labels.shape)*PITCH_NM-PITCH_NM-xyz).min(axis=1)
        valid=(sample_s>=TANGENT_WINDOW_NM)&(length-sample_s>=TANGENT_WINDOW_NM)&(margin>=NEAR_NM)&(norm>0)
        mids=(sample_s[:-1]+sample_s[1:])/2
        weights=np.diff(np.r_[0,mids,length])
        record.update(evaluable_path=True,path_nm_zyx=xyz,arc_nm=sample_s,tangent_zyx=tangent,
                      sample_weight_nm=weights,valid_neighborhood=valid,margin_nm=margin,length_nm=length,
                      censored=any(b.start==0 or b.stop==labels.shape[a] for a,b in enumerate(box)),
                      nearest_other_id=np.zeros(len(xyz),np.uint16),nearest_distance_nm=np.full(len(xyz),np.nan),
                      nearest_acute_angle_deg=np.full(len(xyz),np.nan),neighbor_count=np.zeros(len(xyz),int),
                      parallel_neighbor_count=np.zeros(len(xyz),int),nematic_order=np.full(len(xyz),np.nan))
        records.append(record)
    return records

def angle_deg(a,b):
    return np.degrees(np.arccos(np.clip(np.abs(np.einsum("ij,ij->i",a,b)),0,1)))

def analyze(labels):
    fibers=fiber_paths(labels)
    usable=[f for f in fibers if f["evaluable_path"]]
    pair_rows=[]
    for i,a in enumerate(fibers):
        for b in fibers[i+1:]:
            totals={"near":0.0,"parallel":0.0,"crossing":0.0}
            directional=[]
            for left,right in ((a,b),(b,a)):
                if not left["evaluable_path"] or not right["evaluable_path"]:
                    directional.append(None);continue
                li=np.flatnonzero(left["valid_neighborhood"]);ri=np.flatnonzero(right["valid_neighborhood"])
                if not len(li) or not len(ri):
                    directional.append(None);continue
                distance,near=cKDTree(right["path_nm_zyx"][ri]).query(left["path_nm_zyx"][li])
                rj=ri[near]
                angles=angle_deg(left["tangent_zyx"][li],right["tangent_zyx"][rj])
                near_mask=distance<=NEAR_NM
                parallel=near_mask&(angles<=PARALLEL_DEG)
                crossing=near_mask&(angles>=CROSSING_DEG)
                w=left["sample_weight_nm"][li]
                for key,flags in (("near",near_mask),("parallel",parallel),("crossing",crossing)):
                    totals[key]+=float(w[flags].sum())/2
                directional.append({"left":left["fiber_id"],"sample_ids":li,"right_sample_ids":rj,
                                    "distance":distance,"angles":angles,"near":near_mask,"parallel":parallel})
            relationship=("coaligned" if totals["parallel"]>=EDGE_PARALLEL_NM else
                          "crossing" if totals["crossing"]>=EDGE_CROSSING_NM else
                          "near_oblique" if totals["near"]>=EDGE_CROSSING_NM else "separated")
            pair_rows.append({"fiber_a":a["fiber_id"],"fiber_b":b["fiber_id"],
                              "near_support_nm":totals["near"],"parallel_support_nm":totals["parallel"],
                              "crossing_support_nm":totals["crossing"],"relation":relationship,
                              "directional":directional})
    # Aggregate one nearest representative per other fiber, never multiple samples of one fiber.
    for f in usable:
        numer=np.zeros(len(f["path_nm_zyx"]))
        best=np.full(len(f["path_nm_zyx"]),np.inf)
        for pair in pair_rows:
            for d in pair["directional"]:
                if d is None or d["left"]!=f["fiber_id"]:continue
                other=pair["fiber_b"] if pair["fiber_a"]==f["fiber_id"] else pair["fiber_a"]
                ids=d["sample_ids"]
                better=(d["distance"]<best[ids])|((d["distance"]==best[ids])&(other<f["nearest_other_id"][ids]))
                keep=ids[better];best[keep]=d["distance"][better]
                f["nearest_other_id"][keep]=other
                f["nearest_distance_nm"][keep]=d["distance"][better]
                f["nearest_acute_angle_deg"][keep]=d["angles"][better]
                close_ids=ids[d["near"]]
                f["neighbor_count"][close_ids]+=1
                f["parallel_neighbor_count"][ids[d["parallel"]]]+=1
                numer[close_ids]+=1.5*np.cos(np.radians(d["angles"][d["near"]]))**2-.5
        np.divide(numer,f["neighbor_count"],out=f["nematic_order"],where=f["neighbor_count"]>0)
    # Global observed bundle groups derive only from persistent co-oriented pair support.
    parents={f["fiber_id"]:f["fiber_id"] for f in fibers}
    def find(k):
        while parents[k]!=k:k=parents[k]
        return k
    for pair in pair_rows:
        if pair["relation"]=="coaligned":
            a,b=find(pair["fiber_a"]),find(pair["fiber_b"])
            parents[max(a,b)]=min(a,b)
    sizes={}
    for fid in parents:
        key=find(fid);sizes[key]=sizes.get(key,0)+1
    for f in fibers:
        f["bundle_id"]=find(f["fiber_id"]);f["bundle_size"]=sizes[f["bundle_id"]]
    return fibers,pair_rows
