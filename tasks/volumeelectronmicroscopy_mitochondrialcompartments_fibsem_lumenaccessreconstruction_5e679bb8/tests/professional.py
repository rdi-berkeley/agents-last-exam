"""Frozen professional semantics; all output-format points remain separate."""
import numpy as np
from scipy import ndimage
from scipy.optimize import linear_sum_assignment
from access_geometry import get_foci
def ramp(x,zero,full):
 return 0. if x is None or not np.isfinite(x) else float(np.clip((x-zero)/(full-zero),0.,1.))
def dice(a,b):
 den=int(a.sum())+int(b.sum())
 return float(2*np.count_nonzero(a&b)/den) if den else None
def focus_f1(candidate,reference):
 ca,cf=get_foci(candidate==3,candidate==2);ra,rf=get_foci(reference==3,reference==2)
 c=[v for v in cf if v["eligible"]];r=[v for v in rf if v["eligible"]]
 if not r:return None,0,len(c),len(r)
 if not c:return 0.,0,0,len(r)
 weights=np.zeros((len(r),len(c)),float)
 cmap={v["focus_id"]:j for j,v in enumerate(c)}
 for i,a in enumerate(r):
  found,counts=np.unique(ca[ra==a["focus_id"]],return_counts=True)
  for fid,inter in zip(found,counts):
   if int(fid) not in cmap:continue
   j=cmap[int(fid)];b=c[j];union=a["voxel_count"]+b["voxel_count"]-int(inter)
   iou=float(inter/union)
   center=2*np.linalg.norm(np.array(a["centroid_zyx"])-b["centroid_zyx"])
   if iou>=.5 and center<=8:weights[i,j]=iou+1.
 ii,jj=linear_sum_assignment(-weights)
 matched=int(np.count_nonzero(weights[ii,jj]>0))
 return 2*matched/(len(c)+len(r)),matched,len(c),len(r)
def score_professional(labels,reference,ca,cd,ra,rd):
 ds=[dice(labels==i,reference==i) for i in (1,2,3)]
 f1,matched,nc,nr=focus_f1(labels,reference)
 ref_lumen=reference==2;rr=ra>=0;cr=ca>=0;unreachable=ref_lumen&~rr
 tpr=float(cr[rr].mean()) if rr.any() else None
 tnr=float((~cr[unreachable]).mean()) if unreachable.any() else None
 ba=(tpr+tnr)/2 if tpr is not None and tnr is not None else None
 good=cr&rr&(np.abs(ca-ra)<=4)
 distance_fraction=float(good[rr].mean()) if rr.any() else None
 valid=np.isfinite(rd)
 detour_good=np.isfinite(cd)&valid&(np.abs(cd-rd)<=.10*np.maximum(rd,1.))
 detour_fraction=float(detour_good[valid].mean()) if valid.any() else None
 metrics={"membrane_dice":ds[0],"lumen_dice":ds[1],"foci_dice":ds[2],"focus_instance_f1":f1,
 "matched_eligible_foci":matched,"candidate_eligible_foci":nc,"reference_eligible_foci":nr,
 "reachable_sensitivity":tpr,"unreachable_specificity":tnr,"access_balanced_accuracy":ba,
 "distance_within_4nm_fraction":distance_fraction,"detour_within_10percent_fraction":detour_fraction}
 items={"membrane_reconstruction":15*ramp(ds[0],.75,.95),"lumen_reconstruction":10*ramp(ds[1],.85,.97),
 "source_class_foci_reconstruction":10*ramp(ds[2],.65,.90),"eligible_focus_identity":5*ramp(f1,.5,1.),
 "observed_accessibility":10*ramp(ba,.85,.995),"native_access_distance":15*ramp(distance_fraction,.60,.95),
 "lattice_detour_field":10*ramp(detour_fraction,.50,.95)}
 return items,metrics
