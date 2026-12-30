"""Frozen professional geometry scoring; private reference comparisons."""
import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial import cKDTree
def high(v,zero,full):return float(np.clip((v-zero)/(full-zero),0,1))
def low(v,full,zero):return float(np.clip((zero-v)/(zero-full),0,1))
def f1(a,b):
 return 2*len(a&b)/(len(a)+len(b)) if len(a)+len(b) else 0.
def score_professional(labels,reference,cf,cp,rf,rp):
 nr,nc=int(reference.max()),int(labels.max())
 counts_r=np.bincount(reference.ravel(),minlength=nr+1).astype(np.float64)
 counts_c=np.bincount(labels.ravel(),minlength=nc+1).astype(np.float64)
 # Chunk the histogram: do not allocate a native-volume uint32 cross-product.
 overlaps=np.zeros((nr+1)*(nc+1),np.int64)
 flat_r,flat_c=reference.ravel(),labels.ravel()
 for start in range(0,flat_r.size,1_000_000):
  values=flat_r[start:start+1_000_000].astype(np.int64)*(nc+1)+flat_c[start:start+1_000_000]
  overlaps+=np.bincount(values,minlength=len(overlaps))
 overlaps=overlaps.reshape(nr+1,nc+1)
 dice=2*overlaps[1:,1:]/(counts_r[1:,None]+counts_c[None,1:])
 rr,cc=linear_sum_assignment(-dice)
 matches=[{"reference_id":int(r+1),"candidate_id":int(c+1),"dice":float(dice[r,c])} for r,c in zip(rr,cc)]
 mapped={m["candidate_id"]:m["reference_id"] for m in matches if m["dice"]>=.20}
 inverse={r:c for c,r in mapped.items()}
 foreground=2*int(overlaps[1:,1:].sum())/(float(counts_r[1:].sum()+counts_c[1:].sum()))
 instance=float(dice[rr,cc].sum()/max(nr,nc))
 rfs={f["fiber_id"]:f for f in rf};cfs={f["fiber_id"]:f for f in cf}
 path_scores=[];path_total=0.
 for m in matches:
  a,b=rfs[m["reference_id"]],cfs[m["candidate_id"]]
  cov=0.
  if m["dice"]>=.20 and a["evaluable_path"] and b["evaluable_path"]:
   def covered(x,y):
    dist,_=cKDTree(y["path_nm_zyx"]).query(x["path_nm_zyx"])
    return float(x["sample_weight_nm"][dist<=4.+1e-6].sum()/x["length_nm"])
   precision,recall=covered(b,a),covered(a,b)
   cov=2*precision*recall/(precision+recall) if precision+recall else 0.
  path_scores.append({"reference_id":m["reference_id"],"candidate_id":m["candidate_id"],"coverage_f1":cov})
  path_total+=cov
 path=path_total/max(nr,nc)
 def ckey(fid):return ("r",mapped[fid]) if fid in mapped else ("unmatched_candidate",fid)
 def rkey(fid):return ("r",fid)
 def pairs_index(rows,key):
  return {tuple(sorted((key(p["fiber_a"]),key(p["fiber_b"])))):p for p in rows}
 reference_pairs=pairs_index(rp,rkey);candidate_pairs=pairs_index(cp,ckey)
 re={k for k,v in reference_pairs.items() if v["relation"]=="coaligned"}
 ce={k for k,v in candidate_pairs.items() if v["relation"]=="coaligned"}
 edge=f1(re,ce)
 def similarity(field):
  numerator=denominator=0.
  for k in reference_pairs.keys()|candidate_pairs.keys():
   a=reference_pairs.get(k,{}).get(field,0.);b=candidate_pairs.get(k,{}).get(field,0.)
   numerator+=2*min(a,b);denominator+=a+b
  return numerator/denominator if denominator else 0.
 near=similarity("near_support_nm");parallel=similarity("parallel_support_nm")
 angle_sum=gap_sum=weight_total=correct_partner_weight=0.
 for a in rf:
  if not a["evaluable_path"]:continue
  ids=np.flatnonzero(a["valid_neighborhood"]&(a["nearest_other_id"]>0)&(a["nearest_distance_nm"]<=36.))
  weights=a["sample_weight_nm"][ids];weight_total+=float(weights.sum())
  b=cfs.get(inverse.get(a["fiber_id"],0))
  if b is None or not b["evaluable_path"] or not len(ids):continue
  eligible=np.flatnonzero(b["valid_neighborhood"])
  if not len(eligible):continue
  distance,index=cKDTree(b["path_nm_zyx"][eligible]).query(a["path_nm_zyx"][ids])
  for ri,ci,dist,w in zip(ids,eligible[index],distance,weights):
   partner=int(b["nearest_other_id"][ci])
   if dist>4.+1e-6 or mapped.get(partner,0)!=int(a["nearest_other_id"][ri]):continue
   correct_partner_weight+=float(w)
   angle=abs(float(a["nearest_acute_angle_deg"][ri])-float(b["nearest_acute_angle_deg"][ci]))
   gap=abs(float(a["nearest_distance_nm"][ri])-float(b["nearest_distance_nm"][ci]))
   if np.isfinite(angle):angle_sum+=float(w)*low(angle,5.,25.)
   if np.isfinite(gap):gap_sum+=float(w)*low(gap,2.,12.)
 local_angle=angle_sum/weight_total if weight_total else 0.
 local_gap=gap_sum/weight_total if weight_total else 0.
 points={"foreground":15*high(foreground,.35,.85),"instance_identity":20*high(instance,.35,.85),
         "principal_path":15*high(path,.35,.90),"coaligned_edges":5*edge,
         "near_pair_support":5*near,"parallel_pair_support":5*parallel,
         "local_neighbor_angle":6*local_angle,"local_neighbor_gap":4*local_gap}
 metrics={"foreground_dice":foreground,"instance_dice":instance,"path_coverage_f1":path,
          "coaligned_edge_f1":edge,"near_support_similarity":near,"parallel_support_similarity":parallel,
          "local_angle_quality":local_angle,"local_gap_quality":local_gap,
          "reference_near_sample_weight_nm":weight_total,"correct_partner_sample_weight_nm":correct_partner_weight,
          "reference_fibers":nr,"candidate_fibers":nc,"instance_matches":matches,"path_matches":path_scores,
          "reference_coaligned_edges":len(re),"candidate_coaligned_edges":len(ce)}
 return points,metrics
