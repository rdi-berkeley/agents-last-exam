"""Observed image-window geometry only. Not a molecular transport/diffusion model."""
from pathlib import Path
import sys
import numpy as np
from scipy import ndimage
from skimage.graph import MCP
FACE=ndimage.generate_binary_structure(3,1)
FULL=ndimage.generate_binary_structure(3,3)
def get_foci(ribo,lumen=None):
 lab,n=ndimage.label(ribo,structure=FULL);rows=[]
 for fid,box in enumerate(ndimage.find_objects(lab),1):
  if box is None:continue
  local=lab[box]==fid;count=int(local.sum())
  coords=np.argwhere(local)+np.array([s.start for s in box])
  censored=any(s.start<4 or s.stop>ribo.shape[a]-4 for a,s in enumerate(box))
  ext=tuple(slice(max(0,b.start-1),min(ribo.shape[a],b.stop+1)) for a,b in enumerate(box))
  contact=int(np.count_nonzero(ndimage.binary_dilation(lab[ext]==fid,structure=FACE)&lumen[ext])) if lumen is not None else 0
  rows.append({"seed_contacts":contact,"focus_id":fid,"voxel_count":count,"censored":bool(censored),"eligible":bool(count>=8 and not censored and contact>0),"centroid_zyx":coords.mean(axis=0).tolist()})
 return lab,rows
def analyze(labels):
 lumen=labels==2;ribo=labels==3
 foci,focus_rows=get_foci(ribo,lumen)
 eligible=[r["focus_id"] for r in focus_rows if r["eligible"]]
 use=np.isin(foci,eligible)
 seeds=lumen&ndimage.binary_dilation(use,structure=FACE)
 seed_coords=np.argwhere(seeds)
 access=np.full(labels.shape,-2,np.float32);access[lumen]=-1
 if len(seed_coords):
  costs=np.where(lumen,2.,np.inf)
  solver=MCP(costs,fully_connected=False)
  cumulative,_=solver.find_costs(seed_coords)
  reachable=lumen&np.isfinite(cumulative)
  access[reachable]=(cumulative[reachable]-2).astype(np.float32)
  lower=ndimage.distance_transform_cdt(~seeds,metric="taxicab")
  detour=np.full(labels.shape,np.nan,np.float32)
  valid=reachable&(lower>0)
  detour[valid]=access[valid]/(2*lower[valid])
 else:
  reachable=np.zeros(labels.shape,bool);detour=np.full(labels.shape,np.nan,np.float32);valid=reachable
 cc,n=ndimage.label(lumen,structure=FACE);components=[]
 # Component IDs follow first positive voxel in lexicographic Z,Y,X scan order.
 for cid,box in enumerate(ndimage.find_objects(cc),1):
  if box is None:continue
  mask=cc[box]==cid
  if mask.sum()<125:continue
  v=access[box][mask];d=detour[box][mask]
  s=seeds[box]&mask;source_ids=[]
  # For each eligible focus, capture all face-adjacent seed contacts, never a guessed centroid gateway.
  if s.any():
   ext=tuple(slice(max(0,b.start-1),min(labels.shape[a],b.stop+1)) for a,b in enumerate(box))
   component=cc[ext]==cid
   adjacent=ndimage.binary_dilation(component,structure=FACE)&use[ext]
   source_ids=[int(x) for x in np.unique(foci[ext][adjacent]) if x>0]
  reached=v>=0;finite=d[np.isfinite(d)]
  touch=any(b.start==0 or b.stop==labels.shape[a] for a,b in enumerate(box))
  components.append({"lumen_component_id":cid,"voxel_count":int(mask.sum()),"touches_crop_face":int(touch),
   "seed_voxels":int(s.sum()),"focus_ids":source_ids,"observed_reachable":int(reached.any()),
   "mean_access_nm":float(v[reached].mean(dtype=np.float64)) if reached.any() else None,
   "p50_access_nm":float(np.percentile(v[reached],50,method="linear")) if reached.any() else None,
   "p95_access_nm":float(np.percentile(v[reached],95,method="linear")) if reached.any() else None,
   "max_access_nm":float(v[reached].max()) if reached.any() else None,
   "mean_lattice_detour":float(finite.mean(dtype=np.float64)) if len(finite) else None,
   "p95_lattice_detour":float(np.percentile(finite,95,method="linear")) if len(finite) else None})
 positive=access[reachable];ratios=detour[valid]
 stats={"focus_count":len(focus_rows),"eligible_focus_count":len(eligible),"seed_voxels":int(seeds.sum()),
 "lumen_components":int(n),"reachable_voxels":int(reachable.sum()),"unreachable_voxels":int((lumen&~reachable).sum()),
 "reachable_fraction":float(reachable.sum()/lumen.sum()) if lumen.any() else None,
 "mean_access_nm":float(positive.mean(dtype=np.float64)) if len(positive) else None,
 "p95_access_nm":float(np.percentile(positive,95,method="linear")) if len(positive) else None,
 "max_access_nm":float(positive.max()) if len(positive) else None,
 "detour_sample_voxels":int(valid.sum()),"mean_lattice_detour":float(ratios.mean(dtype=np.float64)) if len(ratios) else None,
 "p95_lattice_detour":float(np.percentile(ratios,95,method="linear")) if len(ratios) else None,
 "detour_over_1p20_voxels":int((ratios>1.2).sum())}
 return access,detour,focus_rows,components,stats
